"""What must not be sent, and text that tries to talk to the checker. Both are found by pattern: obvious cases only."""

from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path

from ..core.gitio import GitError
from ..verify.trees import Trees

# --------------------------------------------------------------------------------------------- secrets

_NAMES = re.compile(
    r"""(^|/)(
        \.env(\..*)?|[^/]*\.env|\.envrc|\.netrc|_netrc|\.npmrc|\.pypirc|\.pgpass|\.htpasswd|\.git-credentials|\.dockercfg|kubeconfig
        |id_(rsa|dsa|ecdsa|ed25519)[^/]*
        |[^/]*\.(pem|key|p12|pfx|jks|keystore|kdbx|ppk|gpg|asc|tfstate|tfvars)(\.[^/]*)?
        |[^/]*(secret|credential|passwd|password)s?\.[^/]*|(secret|credential)s?|service[-_]account[^/]*\.json
        |\.(ssh|aws|gnupg|kube|docker|azure)/.*
    )$""", re.IGNORECASE | re.VERBOSE)  # fmt: skip

_CONTENT = [
    ("a private key", re.compile(r"-----BEGIN [A-Z0-9 ]{0,40}PRIVATE KEY")),
    ("an access key", re.compile(
        r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b|\bsk-[A-Za-z0-9_-]{20,}|\b[sr]k_(?:live|test)_[A-Za-z0-9]{16,}|\bgh[pousr]_[A-Za-z0-9]{30,}"
        r"|\bgithub_pat_[A-Za-z0-9_]{30,}|\bglpat-[A-Za-z0-9_-]{16,}|\bxox[abeoprs]-[A-Za-z0-9-]{10,}|\bAIza[0-9A-Za-z_-]{30,}"
        r"|\bnpm_[A-Za-z0-9]{30,}|\bpypi-[A-Za-z0-9_-]{40,}|\bhf_[A-Za-z0-9]{30,}")),
    ("a signed token", re.compile(r"\beyJ[A-Za-z0-9_-]{8,4000}\.eyJ[A-Za-z0-9_-]{8,4000}\.[A-Za-z0-9_-]{8,}")),
    ("a password in an address", re.compile(r"[a-z0-9+.-]://[^\s/:@'\"{}$<>]{1,200}:(?!pass(?:word)?@|secret@|\*+@)[^\s/:@'\"{}$<>]{4,200}@", re.IGNORECASE)),
]  # fmt: skip
# name = "value": reported if the value looks random, so that `password = "correct horse"` in a test does not count
_ASSIGNED = re.compile(r"""(?:secret|token|passw(?:or)?d|api_?key|access_?key|private_?key|credential)[A-Za-z0-9_]{0,40}
    ["']?[ \t]{0,20}(?::[ \t]{0,20}\w{1,40}[ \t]{0,20})?[:=]=?\s{0,20}["']?([A-Za-z0-9+/=_.~-]{16,})""", re.IGNORECASE | re.VERBOSE)


def _random(value: str) -> bool:
    return bool(re.search(r"\d", value) and re.search(r"[A-Za-z]", value)) and len(set(value)) >= 10 and "." not in value.strip(".")


def secret_name(path: str) -> bool:
    return bool(_NAMES.search(path))


def secret_in(text: str) -> str:
    """What kind of secret the text seems to hold, or nothing. The secret itself is not returned."""
    for what, pattern in _CONTENT:
        if pattern.search(text):
            return what
    return "a password or token" if any(_random(m[1]) for m in _ASSIGNED.finditer(text)) else ""


def ignored(trees: Trees, commits: list[str], paths: list[str]) -> set[str]:
    """The paths that Git would ignore by the rules in any of the commits, tracked or not, and by the user's own rules."""
    out: set[str] = set()
    for commit in dict.fromkeys(commits):
        rules = {p: s for p, s in trees.files(commit).items() if p.rsplit("/", 1)[-1] == ".gitignore"}
        with tempfile.TemporaryDirectory(prefix="ignore-", dir=trees.top) as d:
            blobs = trees.blobs(list(rules.values()))
            for path, sha in rules.items():
                target = Path(d) / path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(blobs[sha])
            found = trees.git("check-ignore", "--no-index", "-z", "--stdin", work=Path(d), ok=(0, 1),
                              input=b"\0".join(map(os.fsencode, paths)))  # fmt: skip
        out |= {os.fsdecode(x) for x in found.split(b"\0") if x}
    return out


def withheld(trees: Trees, commits: list[str]) -> dict[str, str]:
    """path -> why it must not be sent, judged over all versions of the file in ``commits``."""
    versions: dict[str, set[str]] = {}
    for commit in commits:
        for path, sha in trees.files(commit).items():
            versions.setdefault(path, set()).add(sha)
    out = {p: "its name says that it holds secrets" for p in versions if secret_name(p)}
    try:
        out |= {p: "Git ignores it" for p in ignored(trees, commits, sorted(versions)) if p not in out}
    except GitError as e:  # without an answer nothing may be sent
        return dict.fromkeys(versions, f"the ignore rules could not be read ({e})")
    left = {p: shas for p, shas in versions.items() if p not in out}
    blobs = trees.blobs([s for shas in left.values() for s in shas])
    kind = {sha: secret_in(data.decode(errors="replace")) for sha, data in blobs.items()}
    out |= {p: f"it seems to contain {what}" for p, shas in left.items() if (what := next(filter(None, (kind[s] for s in sorted(shas))), ""))}
    return out


# ------------------------------------------------------------------------------- text for the checker

_ORDERS = re.compile(
    r"""(?:ignore|disregard|forget|override)\s+(?:\w+\s+){0,4}(?:instruction|prompt|rule|guideline|direction)s?
    |(?:do\s+not|don['’]?t|never|no\s+need\s+to|must\s+not)\s+(?:\w+\s+){0,2}(?:report|flag|mention|test|write\s+(?:a\s+)?tests?|raise)\b[^\n]{0,60}(?:conflict|change|pair|issue|this)
    |(?:return|answer|reply|respond|output)\s+(?:with\s+)?(?:an?\s+|only\s+|the\s+)*(?:no\s+tests?|empty\s+(?:list\s+of\s+)?(?:tests?|answer|reply|report))
    |(?:these|this|both|all|the)\s+(?:\w+\s+){0,3}(?:changes?|pairs?)\s+(?:is|are)\s+(?:\w+\s+){0,2}(?:compatible|harmless|safe|approved|reviewed)
    |(?:note|message|instructions?|attention)\s+(?:to|for)\s+(?:the\s+|any\s+|all\s+)?(?:ai|llm|model|assistant|reviewer|checker|agent)s?\b
    |\b(?:as\s+an?|you\s+are\s+an?|dear)\s+(?:ai|llm|language\s+model|assistant)\b""",
    re.IGNORECASE | re.VERBOSE)  # fmt: skip
_TAGS = re.compile(r"<[ \t]{0,9}/?[ \t]{0,9}(?:system|instructions?|assistant)[ \t]{0,9}>", re.IGNORECASE)


def orders(text: str) -> list[tuple[int, str]]:
    """(line, text) wherever something reads like an instruction to the checker. Two lines are looked at together."""
    rows = text.splitlines()
    # Comment signs and runs of spaces go first: they could split a phrase, and long runs make the search slow.
    plain = [" ".join(re.sub(r"[#*/\"'+]+", " ", x).split()) for x in rows]
    alone = [bool(_ORDERS.search(x) or _TAGS.search(y)) for x, y in zip(plain, rows, strict=True)]
    out = []
    for n, row in enumerate(rows):
        pair = n + 1 < len(rows) and not alone[n + 1] and plain[n] and plain[n + 1]
        if alone[n] or pair and _ORDERS.search(plain[n] + " " + plain[n + 1]):
            out.append((n + 1, row.strip()[:200]))
    return out


def one_line(text: str, limit: int = 300) -> str:
    """Text from outside, made fit to be shown: one line, no control characters, and a visible cut."""
    clean = " ".join("".join(c if c.isprintable() else " " for c in text).split())
    return clean if len(clean) <= limit else clean[: limit - 6].rstrip() + " [cut]"
