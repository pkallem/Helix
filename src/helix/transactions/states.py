"""The transaction lifecycle: every legal transition, and the bookkeeping kept beside a transaction."""

from __future__ import annotations

import time
from dataclasses import dataclass

from pydantic import BaseModel, Field

from ..core.models import TxState as S

TRANSITIONS: dict[S, frozenset[S]] = {
    # created, no code seen yet
    S.REGISTERED: frozenset({S.ACTIVE, S.PROPOSED, S.ABORTED}),
    # being worked on; forward validation can send it back before it proposes
    S.ACTIVE: frozenset({S.PROPOSED, S.NEEDS_REVISION, S.ABORTED}),
    # content frozen in a commit; prerequisites are checked here (ACTIVE: nothing to propose, or a crash)
    S.PROPOSED: frozenset({S.VALIDATING, S.DEFERRED, S.ESCALATED, S.NEEDS_REVISION, S.ACTIVE, S.ABORTED}),
    # detection and test runs in progress (ACTIVE: they could not finish)
    S.VALIDATING: frozenset({S.APPROVED, S.NEEDS_REVISION, S.DEFERRED, S.ESCALATED, S.ACTIVE, S.ABORTED}),
    # this transaction must adapt
    S.NEEDS_REVISION: frozenset({S.ACTIVE, S.PROPOSED, S.ABORTED}),
    # waits for another transaction to commit or abort
    S.DEFERRED: frozenset({S.ACTIVE, S.PROPOSED, S.NEEDS_REVISION, S.ABORTED}),
    # needs a decision by a person (reopen), or by events when it was only stuck on a peer
    S.ESCALATED: frozenset({S.ACTIVE, S.NEEDS_REVISION, S.ABORTED}),
    # passed against one exact trunk head (VALIDATING: the trunk moved; ACTIVE: its content changed)
    S.APPROVED: frozenset({S.COMMITTED, S.VALIDATING, S.NEEDS_REVISION, S.ACTIVE, S.ABORTED}),
    S.COMMITTED: frozenset(),
    S.ABORTED: frozenset(),
}
TERMINAL = frozenset(s for s, to in TRANSITIONS.items() if not to)


class IllegalTransition(ValueError):
    def __init__(self, tx_id: str, now: S, wanted: S | str):
        name = wanted.value if isinstance(wanted, S) else wanted
        super().__init__(f"{tx_id} is {now.value}; it cannot become or do '{name}' from there")


class DirtyWorktree(ValueError):
    """The target branch is checked out somewhere with uncommitted changes."""


@dataclass
class Tell:
    """A notice about the state of a transaction. It is withdrawn as soon as a decision does not repeat it."""

    key: str
    message: str
    action: str
    severity: str = "critical"
    conflict: str | None = None


class Validation(BaseModel):
    """Beside a transaction: what its last validation covered, and what it waits for."""

    id: str  # tx id
    tx_head: str = ""
    trunk_head: str = ""
    tree: str = ""  # the tree this approval is about; a commit publishes this one or validates again
    verified: bool = False  # tests were asked for, as opposed to static checks only
    outcome: str = ""
    report_id: str | None = None
    branch: str = ""  # the branch the trunk head belongs to
    failures: int = 0  # consecutive failed revisions; an unchanged proposal is not a revision
    repeats: int = 0  # how often the same rejected content was proposed again
    unexercised: list[str] = Field(default_factory=list)  # changed code that no passing test runs; the approval says so
    no_code: bool = False  # nothing but documents changed, so there is nothing to test
    conflicts: dict[str, str] = Field(default_factory=dict)  # files the last rebase left in conflict, see gitops.conflict_entries
    landed: str = ""  # the branch it was committed to
    waiting_on: list[str] = Field(default_factory=list)  # needs_revision: the approved peer it has to adapt to
    anchor: str = ""  # the commit the work was first based on; survives rebases
    digest: str = ""  # content and trunk as of the last detection
    carried: str = ""  # the content right after the last rebase: while it is that, the agent has adapted nothing
    at: float = Field(default_factory=time.time)


class ConflictMark(BaseModel):
    """Beside a conflict: which content its verified status belongs to, and how often it came back."""

    id: str  # conflict id
    digest: str = ""
    occurrence: int = 1
    unexercised: bool = False  # a passing run cleared it, but no passing test is known to have run the suspected code
    carried: bool = False  # open only because a rebase does not settle it; analysis does not see it any more


class NoticeMark(BaseModel):
    """Beside a notice about the state of a transaction: does it still hold, and how often did that come back?"""

    id: str  # tx id, ":", key
    tx_id: str
    notice: str = ""
    holds: bool = True
    occurrence: int = 1


class Digest(BaseModel):
    """What an agent was told by ``TransactionManager.digest``, so that nothing is said twice."""

    id: str  # tx id
    explained: list[str] = Field(default_factory=list)  # conflict ids
    peers: list[str] = Field(default_factory=list)
    failed: str = ""  # the last failure to rebase


class Pending(BaseModel):
    """What is left to do after a transaction ended. Written together with its last state, so a process that dies
    leaves the work to the next one."""

    id: str  # tx id
    worktree: str | None = None
    branch: str | None = None
    known: str = ""  # the tree that is safe elsewhere; anything else in the worktree gets a backup
    committed: bool = False
    target: str = ""
    before: str = ""
    new: str = ""


class Trash(BaseModel):
    """A retired worktree that still exists, see gitops.retire."""

    id: str  # tx id
    head: str
    tree: str
    until: float


class RuntimeTrace(BaseModel):
    """Calls observed while running tests on one exact content of a transaction."""

    id: str  # tx id
    content: str
    calls: list[tuple[str, str]] = Field(default_factory=list)


class ScheduleOrder(BaseModel):
    """From an adopted plan: the transactions this one waits for."""

    id: str  # tx id
    after: list[str] = Field(default_factory=list)
    adopted_at: float | None = None  # None: stored before this was recorded


class Trunk(BaseModel):
    id: str = "trunk"
    branch: str | None = None


class Finding(BaseModel):
    """A generated test that failed on the combination of two changes, see ``witnesses``. Kept when it stops failing, so
    that the next revision is tried against it without asking a model."""

    id: str
    sides: tuple[str, str]  # tx ids, also after one has landed; "main" if nobody can be named
    heads: dict[str, str] = Field(default_factory=dict)  # tx id -> the commit it was last run with
    landed: str = ""  # for the side "main": the trunk then
    versions: list[str] = Field(default_factory=list)  # the trunk and the open heads of the last run
    test: str = ""
    reason: str = ""  # in the words of the model
    outcomes: dict[str, str] = Field(default_factory=dict)  # side -> passes | cannot_run, with this side alone
    holds: bool = False
    told: dict[str, str] = Field(default_factory=dict)  # tx id -> the head it was told about
    created_at: float = Field(default_factory=time.time)

    @property
    def one_sided(self) -> bool:
        return "cannot_run" in self.outcomes.values()


class Examined(BaseModel):
    """The witness check has dealt with these two versions."""

    id: str  # made of the two commits
    changes: list[str] = Field(default_factory=list)
