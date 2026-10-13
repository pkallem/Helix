"""Who called whom in a traced run, as reported from inside the sandbox.

The coverage run already visits every function that starts; the probe notes the caller as well. The file it
leaves is untrusted: code under test runs in the same process and can write anything into it. What gets
through here is limited in size and names only Python files of the tree that ran. A forged line can
therefore add a wrong link, always labelled as observed, and nothing else.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

MAX_PAIRS = 100_000
MAX_TESTS = 50_000
MAX_LINKS = 5_000_000  # (pair, test) combinations
MAX_ID = 400
MAX_TYPES = 50_000
_QUAL = re.compile(r"[^\W\d]\w*(\.[^\W\d]\w*)*")


@dataclass
class Calls:
    pairs: dict[tuple[str, str], set[str]] = field(default_factory=dict)  # (caller, callee) -> tests
    refused: int = 0  # lines or names that were not acceptable
    types: set[tuple[str, str, str, str, str]] = field(default_factory=set)  # as in genome/runtime.py
    cut: bool = False  # a limit was reached

    @classmethod
    def read(cls, data: bytes | None, files) -> Calls:
        out = cls()
        ids: dict[int, tuple[str, str]] = {}
        tests: set[str] = set()
        links = 0

        def known(x) -> bool:
            if not isinstance(x, str) or len(x) > MAX_ID:
                return False
            path, sep, qual = x.partition("::")
            return path.endswith(".py") and path in files and (not sep or _QUAL.fullmatch(qual) is not None)

        for line in (data or b"").splitlines():
            try:
                rec = json.loads(line)
                if "types" in rec:
                    for x in rec["types"]:
                        ok = isinstance(x, list) and len(x) == 5 and all(known(x[i]) and "::" in x[i] for i in (0, 2, 4)) and x[3] in ("inst", "cls")
                        if not ok or not (x[1] == "" or isinstance(x[1], str) and len(x[1]) <= MAX_ID and x[1].isidentifier()):
                            out.refused += 1
                        elif len(out.types) < MAX_TYPES:
                            out.types.add(tuple(x))
                        else:
                            out.cut = True
                    continue
                test, new, calls = rec["test"], rec["new"], rec["calls"]
                if not (isinstance(test, str) and len(test) <= 4 * MAX_ID and isinstance(new, list) and isinstance(calls, list)):
                    raise ValueError
            except (ValueError, KeyError, TypeError, RecursionError):
                out.refused += 1
                continue
            for x in new:
                if isinstance(x, list) and len(x) == 3 and type(x[0]) is int and known(x[1]) and known(x[2]) and "::" in x[2]:
                    if len(ids) < MAX_PAIRS:
                        ids.setdefault(x[0], (x[1], x[2]))
                    else:
                        out.cut = True
                else:
                    out.refused += 1
            test = test.split("[")[0]
            if test and (test.split("::")[0] not in files or not test.isprintable()):
                test = ""
                out.refused += 1
            if test and test not in tests:
                if len(tests) >= MAX_TESTS:
                    test, out.cut = "", True
                else:
                    tests.add(test)
            for i in calls:
                pair = ids.get(i) if type(i) is int else None
                if pair is None:
                    continue
                links += 1
                if links > MAX_LINKS:
                    out.cut = True
                    return out
                seen = out.pairs.setdefault(pair, set())
                if test:
                    seen.add(test)
        return out

    def record(self, commit: str) -> dict:
        """The format of ``genome/runtime.py``."""
        tests = sorted(set().union(*self.pairs.values()))
        at = {t: i for i, t in enumerate(tests)}
        return {"format": 1, "commit": commit, "tests": tests, "types": [list(x) for x in sorted(self.types)],
                "calls": [[a, b, sorted(at[t] for t in seen)] for (a, b), seen in sorted(self.pairs.items())]}  # fmt: skip
