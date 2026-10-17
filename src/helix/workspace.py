"""Everything Helix knows about one repository, wired together. Interfaces import only this."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from functools import cached_property
from pathlib import Path

from .conflict.detector import DetectorConfig
from .core.gitio import Git, GitError
from .core.store import Store
from .scheduler.planner import SchedulerConfig
from .transactions.manager import ManagerConfig
from .verify.engine import VerifyConfig
from .witness.config import WitnessConfig

STATE_DIR = ".helix-state"
CLIENT_STYLES = ("full", "lean")


@dataclass(frozen=True)
class ClientConfig:
    """What an agent is told, how often and at what length. The other fields only apply to the style "lean"."""

    # full: context packages and one notice per conflict
    # lean: short answers on request, and one notice per landed change
    style: str = "full"
    lookup_chars: int = 700  # longest answer to a lookup
    notice_chars: int = 900  # longest notice
    early_line: bool = True  # one line about a conflicting change that cannot be merged yet
    sync_on_notice: bool = True  # bring the landed change into the agent's tree before the notice about it

    def __post_init__(self) -> None:
        if self.style not in CLIENT_STYLES:
            raise ValueError(f"unknown client style {self.style!r}; choose from {', '.join(CLIENT_STYLES)}")
        for name in ("lookup_chars", "notice_chars"):
            value = getattr(self, name)
            if type(value) is not int or value < 100:  # less leaves no room for a line and the mark of a cut
                raise ValueError(f"{name} must be a whole number of at least 100, not {value!r}")
        for name in ("early_line", "sync_on_notice"):
            if type(getattr(self, name)) is not bool:  # the text "false" would count as true
                raise ValueError(f"{name} must be True or False, not {getattr(self, name)!r}")


@dataclass
class WorkspaceConfig:
    """Everything that can be tuned or switched off, in one place."""

    detector: DetectorConfig = field(default_factory=DetectorConfig)
    manager: ManagerConfig = field(default_factory=ManagerConfig)
    verify: VerifyConfig = field(default_factory=VerifyConfig)
    scheduler: SchedulerConfig = field(default_factory=SchedulerConfig)
    client: ClientConfig = field(default_factory=ClientConfig)
    # Off by default: it sends source code to a model provider. Never filled from a file in the repository.
    witness: WitnessConfig = field(default_factory=WitnessConfig)

    @classmethod
    def ablate(cls, *names: str) -> WorkspaceConfig:
        """The default system without some of its parts.

        - ``semantic_graph``: detection sees only that both sides touch the same file
        - ``contracts``: no contract publication, no interface or assumption checks
        - ``context_invalidation``: nobody is told what somebody else's commit means for them; validation
          before a commit stays on, so the trunk is as safe as before
        - ``selective_verification``: verification policy "full", every run executes the whole test suite. The
          default policy "auto" already does that where one run of the suite is short; set
          ``verify.policy = "selective"`` for a comparison that depends on selection
        - ``interaction_coverage``: any compatible run clears a suspicion (``manager.clearing_rule = "always"``),
          and no test is requested (``manager.test_requests = False``)
        - ``rebinding``: uses that a new or removed override, or a name that hides an import, sends to other code
          are not reported. A removed override then counts as a removed symbol again

        Any other switch of DetectorConfig is accepted as well. Scheduling is ablated through ``plan(policy=...)``.
        """
        c = cls()
        for name in names:
            if name == "contracts":
                c.manager = replace(c.manager, contracts=False)
                c.detector = replace(c.detector, contracts=False, assumptions=False)
            elif name == "context_invalidation":
                c.manager = replace(c.manager, forward_validation=False)
            elif name == "selective_verification":
                c.verify = replace(c.verify, policy="full")
            elif name == "interaction_coverage":
                c.manager = replace(c.manager, clearing_rule="always", test_requests=False)
            else:
                DetectorConfig.without(name)  # rejects unknown names
                c.detector = replace(c.detector, **{name: False})
        return c


class Workspace:
    """Parts are built on first use, so that a cheap command does not pay for the expensive ones."""

    def __init__(self, root: str | Path, config: WorkspaceConfig | None = None):
        self.config = config or WorkspaceConfig()
        git = Git(root)
        top = git.run("rev-parse", "--show-toplevel", check=False).strip()
        if not top:
            raise GitError(f"not inside a Git work tree: {root}")
        self.git = Git(top)
        self.root = self.git.root
        from .transactions.gitops import exclude_state_dir

        exclude_state_dir(self.git)  # before the directory exists, so it never shows up in git status
        self.store = Store(self.root / STATE_DIR / "genome.db")

    @cached_property
    def engine(self):
        from .genome.engine import GenomeEngine

        return GenomeEngine(self.root, self.store)

    @cached_property
    def machine(self):
        from .history.machine import TimeMachine

        return TimeMachine(self.root, self.store, self.engine)

    @cached_property
    def memory(self):
        from .memory.store import MemoryBank

        return MemoryBank(self.store, self.engine)

    @cached_property
    def context(self):
        from .context.engine import ContextEngine

        return ContextEngine(self.store, self.engine, self.memory, self.machine, client=self.config.client)

    @cached_property
    def detector(self):
        from .conflict.detector import ConflictDetector
        from .history.architecture import ArchitectureRules

        # Rules are read each time: they are a file in the repository and may change under a running server.
        return ConflictDetector(self.engine, self.store, self.machine, self.config.detector,
                                rules=lambda: ArchitectureRules.load(self.root))

    @cached_property
    def verifier(self):
        from .verify.engine import Verifier

        return Verifier(self.root, self.store, self.engine, self.config.verify)

    @cached_property
    def contracts(self):
        from .transactions.contracts import ContractRegistry

        return ContractRegistry(self.store, self.engine)

    @cached_property
    def witness(self):
        """The check that lets a model write tests for pairs of open changes, or None while it is switched off."""
        if not self.config.witness.enabled:
            return None
        from .witness import WitnessChecker

        return WitnessChecker(self.root, self.store, self.config.witness)

    @cached_property
    def manager(self):
        from .transactions.manager import TransactionManager

        return TransactionManager(self.root, self.store, self.engine, self.detector, self.verifier, self.memory,
                                  self.contracts, self.config.manager, client=self.config.client, witness=self.witness)

    @cached_property
    def scheduler(self):
        from .scheduler.planner import Scheduler

        return Scheduler(self.detector, self.engine, self.config.scheduler, self.store)

    def close(self) -> None:
        if "manager" in self.__dict__:
            self.manager.close(timeout=0)  # its background work uses the verifier's sandbox and the store
        if "verifier" in self.__dict__:
            self.verifier.close()
        self.store.close()

    def __enter__(self) -> Workspace:
        return self

    def __exit__(self, *exc) -> None:
        self.close()
