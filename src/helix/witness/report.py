"""What goes into a check and what comes out."""

from __future__ import annotations

import time
from dataclasses import dataclass

from pydantic import BaseModel, Field

from ..core.models import Provenance, new_id


@dataclass(frozen=True)
class Change:
    """One open change: a commit, or a worktree whose present state is taken (untracked files included, ignored ones not)."""

    id: str
    commit: str | None = None
    worktree: str | None = None
    title: str = ""
    task: str = ""
    parts: tuple[str, ...] = ()  # commits, oldest first, if this stands for several changes that have landed


class Outcome(BaseModel):
    """What a test did on one tree, the same in two runs unless ``state`` is unstable."""

    state: str  # passes | fails | cannot_run | unstable | no_result
    error: str = ""  # type and message; this is output of repository code and never goes back to the model
    line: int = 0  # of the test


class Witness(BaseModel):
    """A generated test that fails on the combination of two changes and passes without one of them."""

    id: str = Field(default_factory=lambda: new_id("wit"))
    pair: tuple[str, str]
    titles: tuple[str, str] = ("", "")
    reason: str  # one sentence, in the model's words: a claim, and text from outside
    test: str  # source; the functions in ``failing`` take no arguments and use plain assert
    failing: list[str]
    outcomes: dict[str, Outcome]  # change id -> with this change alone; "combined"
    provenance: Provenance = Provenance.LLM

    @property
    def one_sided(self) -> bool:
        """Only one side could run it. What the other side changed on purpose can then look like a conflict."""
        return any(self.outcomes[i].state == "cannot_run" for i in self.pair)

    @property
    def summary(self) -> str:
        names = dict(zip(self.pair, (t or i for t, i in zip(self.titles, self.pair, strict=True)), strict=True))
        runs = [i for i in self.pair if self.outcomes[i].state == "passes"]
        text = f"a generated test fails on the combination of {names[self.pair[0]]!r} and {names[self.pair[1]]!r}"
        if len(runs) == 2:
            return text + "; it passes with each of them alone"
        other = next(i for i in self.pair if i not in runs)
        return text + f"; it passes with {names[runs[0]]!r} alone and cannot run with {names[other]!r} alone"


class Dropped(BaseModel):
    """A test that the model wrote and that does not count."""

    pair: tuple[str, str] | None = None
    reason: str = ""  # of the model
    why: str
    test: str = ""


class Omitted(BaseModel):
    """Something the model did not see."""

    path: str
    why: str


class Warned(BaseModel):
    """Text in a change or in the program that reads like an instruction to whoever checks it."""

    where: str  # change id and path:line, or "model"
    text: str


class WitnessCall(BaseModel):
    """One request, kept in the store for the total. ``usd`` is the worst case until the real cost is known."""

    id: str = Field(default_factory=lambda: new_id("wcall"))
    model: str
    usd: float
    settled: bool = False
    input: int = 0
    output: int = 0
    cache_write: int = 0
    cache_read: int = 0
    created_at: float = Field(default_factory=time.time)


class WitnessReport(BaseModel):
    """``status``: ``done`` means that the model was asked and its tests were run, or that all of it had been done before.
    ``not_checked`` means that nothing can be concluded. No status says that changes are compatible."""

    id: str = Field(default_factory=lambda: new_id("wrep"))
    status: str = "not_checked"
    changes: list[str] = Field(default_factory=list)
    witnesses: list[Witness] = Field(default_factory=list)
    dropped: list[Dropped] = Field(default_factory=list)
    asked_pairs: list[tuple[str, str]] = Field(default_factory=list)  # put to the model in this check
    known_pairs: list[tuple[str, str]] = Field(default_factory=list)  # asked before; their witnesses were run again
    omitted: list[Omitted] = Field(default_factory=list)
    warnings: list[Warned] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
    calls: list[WitnessCall] = Field(default_factory=list)
    seconds: float = 0.0
    created_at: float = Field(default_factory=time.time)

    @property
    def usd(self) -> float:
        return sum(c.usd for c in self.calls)

    @property
    def tokens(self) -> int:
        return sum(c.input + c.output + c.cache_write + c.cache_read for c in self.calls)

    @property
    def summary(self) -> str:
        if self.status != "done":
            return "not checked: " + ("; ".join(self.notes) or "no reason given")
        found = f"{len(self.witnesses)} generated test(s) fail on a combination" if self.witnesses else \
            "no generated test fails on a combination, which does not show that the changes are compatible"
        extra = [f"{len(self.omitted)} file(s) were not shown to the model"] if self.omitted else []
        extra += [f"{len(self.warnings)} text(s) read like instructions to the checker"] if self.warnings else []
        return "; ".join([found, *extra])


class PairRecord(BaseModel):
    """Remembers that two changes were put to the model together, and what came of it."""

    id: str
    report: str
    witnesses: list[Witness] = Field(default_factory=list)
