"""The wording of a notice: what changed, the new contract, and one step its reader can take now.

A notice goes to one party, the one that lands second, because only that party has to adapt. The other
one can do nothing useful about the conflict and is not told. The step depends on how far the first change is:

- *landed*: rebase, then make the fix (*current*: the rebase is done, only the fix is left)
- *approved*: it is about to land; wait for it, then rebase and fix
- *working*: the form may still change; go on with everything that does not use the symbol
- *planned*: no code exists; today's form is valid until the change lands, so do the other parts first
- *scheduled*: a plan already puts it first; start on the shared symbol only after it landed
"""

from __future__ import annotations

import difflib
from dataclasses import dataclass

from ..conflict.compat import render
from ..core.models import Conflict, ConflictKind, Node

MAX_LINES, MAX_CODE = 14, 700
EXPLAINED = 2  # conflicts with one landed change that ``landed`` explains; the others are named


@dataclass
class Subject:
    """The symbol a conflict is about, before and after the other side's change."""

    symbol: str
    before: Node | None = None
    after: Node | None = None
    old_source: str = ""
    new_source: str = ""


def contract(s: Subject) -> str:
    """What the symbol promises after the change; empty when we do not know it."""
    if s.after is None:
        return f"New contract: `{s.symbol}` no longer exists." if s.before is not None else ""
    n = s.after
    if not (n.signature or n.fields or n.value is not None):
        return ""
    text = f"New contract: `{render(n)}`"
    if s.before is not None and n.id != s.before.id:
        text += f", now at `{n.id}`"
    if n.signature and n.signature.raises:
        text += f", raises {', '.join(n.signature.raises)}"
    if s.before is not None and render(s.before) == render(n) and (
            not n.signature or not s.before.signature or n.signature.raises == s.before.signature.raises):
        text += " (the interface is unchanged, the behaviour is not)"
    return text + "."


def changed_lines(s: Subject) -> str:
    if not s.new_source or s.old_source == s.new_source:
        return ""
    lines = [x for x in difflib.unified_diff(s.old_source.splitlines(), s.new_source.splitlines(), lineterm="", n=0)
             if not x.startswith(("---", "+++", "@@"))]
    text = "\n".join(lines[:MAX_LINES])[:MAX_CODE]
    return f"Changed code:\n{text}" + ("\n..." if len(lines) > MAX_LINES or len(text) == MAX_CODE else "")


def _lower(text: str) -> str:
    return text[:1].lower() + text[1:] if text[1:2].islower() else text


def step(c: Conflict, stage: str, other: str, symbol: str, reader: bool) -> str:
    """One thing to do now. ``reader`` is False if the addressee made the change and the other side uses it."""
    if c.kind == ConflictKind.TEXTUAL:
        fix = "resolve the overlapping edits"
    elif reader or c.kind == ConflictKind.WRITE_WRITE:
        fix = _lower(c.suggested_action.rstrip(".")) or f"check your use of `{symbol}`"
    else:
        users = ", ".join(f"`{i.symbol_id}`" for i in c.affected[:3]) or "its callers"
        fix = f"update {users} to your new `{symbol}`, or keep the old form working"
    if stage == "current":  # already rebased onto it
        return f"{fix[:1].upper()}{fix[1:]}."
    if stage == "landed":
        return f"Rebase, then {fix}."
    if stage == "approved":
        return f"Wait until {other} lands, then rebase and {fix}."
    if stage == "scheduled":
        return f"Leave `{symbol}` until {other} has landed; the schedule puts it first. Then rebase and make your edit."
    if stage == "planned":
        return f"Do the parts of your plan that do not touch `{symbol}` first; its current form is valid until {other} lands."
    return f"Go on with the parts that do not depend on `{symbol}`. When {other} lands, rebase and {fix}."


def message(c: Conflict, stage: str, other: str, commit: str, subject: Subject | None, reader: bool) -> str:
    status = {"landed": f"{other} was committed" + (f" as {commit[:12]}" if commit else ""),
              "approved": f"{other} is approved and about to land",
              "scheduled": f"{other} is scheduled before you",
              "planned": f"{other} is planned; there is no code yet",
              "working": f"{other} is still being written and may change again"}[stage]
    parts = [f"{status}. {c.explanation[:1].upper()}{c.explanation[1:]}"]
    # The addressee knows its own change; only the other side's version is news.
    if subject is not None and (reader or c.kind == ConflictKind.WRITE_WRITE):
        parts += [contract(subject), changed_lines(subject)]
    return "\n".join(p for p in parts if p)


# ---------------------------------------------------------------------- digests: short texts between two steps of an agent


def _names(items: list[str], n: int) -> str:
    return ", ".join(f"`{x}`" for x in items[:n]) + (f" and {len(items) - n} more" if len(items) > n else "")


def clip(text: str, limit: int) -> str:
    """Cut at the end of a line and say that something is missing."""
    if len(text) <= limit:
        return text
    kept = text[:limit - 25]
    kept = kept.rpartition("\n")[0] or kept
    return f"{kept}\n[{len(text) - len(kept)} characters cut]"


def early(title: str, symbols: list[str], limit: int) -> str:
    """The one line about work that has not landed. It asks for nothing."""
    text = (f"Note: another transaction, \"{' '.join(title.split())[:80]}\", is changing {_names(symbols, 2) or 'code that you use'}. "
            "Go on with your task; you will be told when it lands.")
    return text[:limit]


def landed(head: str, parts: list[tuple[Conflict, Subject | None, bool]], limit: int) -> str:
    """What one landed change means for work that has just been rebased onto it. ``parts``: conflict, its subject, and whether
    the addressee uses it; the strongest first. The strongest one about a symbol speaks for the others."""
    best: dict[str, tuple[Conflict, Subject | None, bool]] = {}
    for c, subject, reader in parts:
        best.setdefault(c.symbols[0] if c.symbols else c.id, (c, subject, reader))
    told = list(best.items())[:EXPLAINED]
    codes = [(changed_lines(subject) or contract(subject)) if subject and (reader or c.kind == ConflictKind.WRITE_WRITE) else ""
             for _, (c, subject, reader) in told]
    rest = f"It also concerns {_names(list(best)[EXPLAINED:], 4)}." if len(best) > EXPLAINED else ""

    def text(codes: list[str]) -> str:
        out = [head]
        for (symbol, (c, _, reader)), code in zip(told, codes, strict=True):
            out += [c.explanation[:400], code, step(c, "current", "", symbol, reader)]
        return "\n".join(dict.fromkeys(x for x in (*out, rest) if x))

    # What has to give way is the code, not the step at the end: the code is in the worktree anyway.
    room = (limit - len(text([""] * len(codes)))) // max(1, sum(map(bool, codes))) - 1
    return clip(text([clip(x, room) if room >= 80 else "" for x in codes]), limit)


# ---------------------------------------------------------------------- generated tests: text from a model, always as a quotation

WITNESS_STEP = "Check whether your change, the other one or the test is wrong. This is advice and blocks nothing."


def _quoted(text: str, limit: int) -> str:
    """One line in quotation marks that it cannot close."""
    clean = " ".join("".join(c if c.isprintable() else " " for c in text).split()).replace('"', "'")
    return f'"{clean if len(clean) <= limit else clean[:limit - 6] + " [cut]"}"'


def witness(other: str, landed: bool, mine: str, theirs: str, reason: str, test: str, more: int, still: bool = False) -> str:
    """``mine`` and ``theirs``: what the test did with this change alone and with the other one alone."""
    name = f"{_quoted(other, 80)}, which {'has landed' if landed else 'is still open'}" if other else "what has landed since you began"
    text = f"Advice: {'after your revision ' if still else ''}a generated test {'still ' if still else ''}fails on the combination of your change and {name}."
    if mine == theirs == "passes":
        text += " It passes with each of them alone."
    else:
        runs, not_ = ("the other change", "yours") if mine == "cannot_run" else ("your change", "the other")
        text += (f" One-sided: it passes with {runs} alone and cannot run with {not_} alone, so it may object to something that was "
                 "changed on purpose.")
    text += f" The model that wrote it says: {_quoted(reason, 200)}"
    if still:
        return text
    if more:
        text += f" {more} more generated test(s) fail on this pair."
    code = ["| " + "".join(c if c.isprintable() or c == "\t" else " " for c in x) for x in test.strip().splitlines()]
    return "\n".join([text, "The test, quoted:", *code])


def witness_fact(a: str, b: str, with_a: str, with_b: str) -> str:
    """The same for somebody who looks at the conflict from outside."""
    a, b = (_quoted(x, 80) if x else "what has landed" for x in (a, b))
    text = f"a generated test, written by a language model, fails on the combination of {a} and {b}"
    if with_a == with_b == "passes":
        return text + "; it passes with each of them alone"
    runs, not_ = (b, a) if with_a == "cannot_run" else (a, b)
    return text + f"; one-sided: it passes with {runs} alone and cannot run with {not_} alone"
