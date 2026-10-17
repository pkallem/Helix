"""What ``helix clash`` prints."""

from __future__ import annotations

import re
import textwrap
from pathlib import Path

from rich.syntax import Syntax
from rich.text import Text

from ..clash import Clash, ClashReport
from .ci import _md
from .output import clean, out, say

HOW = {"merge": "Git", "tests": "your tests", "ai": "a test written by AI"}


def _line(*parts: tuple[str, str]) -> None:
    text = Text()
    for words, style in parts:
        text.append(clean(words), style=style)
    out.print(text)


def _count(n: int, one: str, many: str | None = None) -> str:
    return f"{n} {one if n == 1 else many or one + 's'}"


def _error(text: str) -> str:
    """The first line; the name alone says nothing that "fails" does not."""
    first = (text.splitlines() or [""])[0][:110]
    return "" if first == "AssertionError" else first


def _clash(c: Clash) -> None:
    out.print()
    _line(("✗ ", "bold red"), (c.pair[0], "bold"), (" and ", ""), (c.pair[1], "bold"), (" clash", "bold red"), (f"  found by {HOW[c.found_by]}", "dim"))
    if c.why:
        for line in textwrap.wrap(clean(c.why), min(out.width, 110) - 2):
            say(f"  {line}")
    if c.files:
        _line(("  both edit the same lines in ", ""), (", ".join(c.files[:5]), "bold"))
        return
    out.print()
    width = max(len(n) for n in (*c.pair, "both together"))
    for name, other in (c.pair, c.pair[::-1]):
        words, style = ("✓ passes", "green") if c.alone.get(name) == "passes" else (f"– cannot run without {other}", "dim")
        _line((f"    {name:<{width}}  ", ""), (words, style))
    _line((f"    {'both together':<{width}}  ", "bold"), ("✗ fails", "bold red"), (f"   {_error(c.error)}", "dim"))
    if c.test:
        out.print()
        out.print(Syntax(re.sub(r"\n{3,}", "\n\n", clean(c.test)).strip(), "python", theme="ansi_dark", background_color="default", padding=(0, 4)))
    else:
        for t in c.failing[:5]:
            _line((f"    {t}", "red"))
        if len(c.failing) > 5:
            say(f"    and {len(c.failing) - 5} more", "dim")


def show(r: ClashReport, ai: bool) -> None:
    out.print()
    for s in r.sides:
        extra = "  + uncommitted work" if s.worktree else ""
        _line((f"  {s.name}", "bold cyan"), (f"  {s.title}", ""), (f"  {_count(s.files, 'file')}{extra}", "dim"))
    if r.tests:
        out.print()
        for name, words in r.tests.items():
            good, bad = words.endswith("pass"), "fail" in words
            _line(("  your tests  ", "dim"), (f"{name}  ", ""), (("✓ " if good else "✗ " if bad else "– ") + words, "green" if good else "red" if bad else "dim"))
    for c in r.clashes:
        _clash(c)
    out.print()
    for n in r.unchecked:
        say(f"not checked: {n}", "yellow")
    if r.clashes:
        _line((_count(len(r.clashes), "clash", "clashes") + " found.", "bold red"))
    else:
        _line(("No clash found.", "bold yellow" if r.unchecked else "bold green"), (" That is a good sign, not a proof.", "dim"))
    if r.ai and r.ai.calls:
        say(f"AI: {r.ai.usd:.4f} USD, {r.ai.seconds:.0f} s", "dim")
    if not ai and not r.clashes:
        say("Your tests can only catch what they cover. Add --ai to have missing tests written; that sends code to Anthropic.", "dim")


def save(r: ClashReport, directory: Path) -> list[Path]:
    """Write each generated test to a new file, so that it can be kept. Existing files are left alone."""
    made = []
    directory.mkdir(parents=True, exist_ok=True)
    number = 1
    for c in (c for c in r.clashes if c.test):
        while (path := directory / f"test_clash_{number}.py").exists():
            number += 1
        note = "\n".join(f"# {x}" for x in clean(f"{c.pair[0]} + {c.pair[1]}: {c.why}").splitlines())
        with open(path, "x", encoding="utf-8") as f:
            f.write(f"# Written by a model for helix clash. Read it before you trust it.\n{note}\n{c.test.rstrip()}\n")
        made.append(path)
    return made


def _fence(text: str) -> list[str]:
    """A code block that its content cannot close."""
    marks = "`" * max(3, 1 + max((len(m) for m in re.findall("`+", text)), default=0))
    return ["", f"{marks}python", text, marks, ""]


def markdown(r: ClashReport) -> str:
    """Branch names, messages and code are other people's text: nothing in them may become markup, a link or a mention."""
    lines = ["## " + (f"✗ {_count(len(r.clashes), 'clash', 'clashes')} found" if r.clashes else "No clash found"), ""]
    for c in r.clashes:
        lines += [f"### {_md(c.pair[0])} and {_md(c.pair[1])}", "", f"Found by {HOW[c.found_by]}. {_md(c.why)}".rstrip(), ""]
        if c.files:
            lines += ["Both edit the same lines in " + ", ".join(_md(f) for f in c.files[:10]) + ".", ""]
            continue
        lines += ["| | |", "|---|---|"]
        lines += [f"| {_md(n)} | {'✓ passes' if c.alone.get(n) == 'passes' else '– cannot run without the other'} |" for n in c.pair]
        lines += [f"| **both together** | **✗ fails** {_md(_error(c.error))} |", ""]
        lines += _fence(clean(c.test).strip()) if c.test else [f"- {_md(t)}" for t in c.failing[:20]] + [""]
    lines += [f"- not checked: {_md(n)}" for n in r.unchecked]
    if not r.clashes:
        lines += ["", f"Compared: {', '.join(_md(s.name) for s in r.sides)}. A good sign, not a proof."]
    return "\n".join(lines).rstrip() + "\n"
