"""Test results for a model: only what failed, without progress and decoration."""

from __future__ import annotations

import re

from ..core.models import VerificationReport

BAD = ("failed", "error", "timeout")


def clip(text: str, limit: int) -> str:
    """Cut at the end of a line and say that something is missing."""
    if len(text) <= limit:
        return text
    kept = text[: limit - 20]
    kept = kept.rpartition("\n")[0] or kept
    return f"{kept}\n[{len(text) - len(kept)} chars cut]"


_HEAD = re.compile(r"^_{3,} (.+?) _{3,}$")
_RULE = re.compile(r"^(=+ .* =+|=+|-+ generated xml file.*|[.FEsxX]+ +\[ *\d+%\])$")


def brief(output: str, limit: int) -> str:
    """The output of pytest without progress and decoration. Failures with the same error are listed under the first one."""
    lines = [x.rstrip() for x in output.strip().splitlines()]
    if not any(_HEAD.match(x) for x in lines):  # all passed, or it stopped before any test
        kept = [x for x in lines if x and not _RULE.match(x)]
        if re.search(r"\b\d+ passed\b", output) and not re.search(r"\b\d+ (failed|errors?)\b", output):
            return kept[-1] if kept else output.strip()[-limit:]
        return "\n".join(kept)[-limit:]
    blocks: list[tuple[str, list[str]]] = []
    tail: list[str] = []
    ended = False
    for x in lines:
        if re.match(r"^=*\s*\d+ (failed|passed|errors?)\b.* in [\d.]+s", x):
            tail = [x.strip("= ")]
        elif m := _HEAD.match(x):
            blocks.append((m[1], []))
            ended = False
        elif re.match(r"^=+ (short test summary|warnings summary)", x) or x.startswith("- generated xml"):
            ended = True
        elif blocks and not ended and x and not _RULE.match(x):
            blocks[-1][1].append(x)
    same: dict[str, list[int]] = {}
    for i, (_, body) in enumerate(blocks):
        same.setdefault("\n".join(x for x in body if x.startswith("E ")) or str(i), []).append(i)
    texts = [f"{', '.join(blocks[i][0] for i in ids[:5])}{f' and {len(ids) - 5} more' if len(ids) > 5 else ''}"
             f"{' (same error)' if len(ids) > 1 else ''}:\n" + "\n".join(blocks[ids[0]][1]) for ids in same.values()]
    out, used = [], sum(map(len, tail)) + 40
    for k, t in enumerate(texts):
        if out and used + len(t) > limit:
            out.append(f"{len(texts) - k} more different error(s)")
            break
        out.append(clip(t, max(200, limit - used)))
        used += len(out[-1]) + 1
    return "\n".join([*out, *tail])


def failing(r: VerificationReport | None, limit: int) -> str:
    """The failing tests of a run in at most ``limit`` characters; empty if no test failed."""
    bad = [x for x in r.runs if any(o.outcome in BAD for o in x.outcomes)] if r else []
    if not bad or r.verdict not in ("verified_regression", "individual_failure"):
        return ""
    run = next((x for x in bad if x.label == "combined"), bad[-1])
    names = [o.node_id for o in run.outcomes if o.outcome in BAD]
    head = clip(("Failing tests, with the main branch merged in: " if run.label == "combined" else "Failing tests: ")
                + ", ".join(names[:5]) + (f" and {len(names) - 5} more" if len(names) > 5 else ""), limit)
    room = limit - len(head) - 1
    return f"{head}\n{brief(run.log_tail, room)}"[:limit] if run.log_tail and room > 100 else head
