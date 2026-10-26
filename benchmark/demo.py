#!/usr/bin/env python
"""The headline demonstration, end to end, on a synthetic shop library.

Two agents get two ordinary tasks. Their changes merge cleanly in Git and each passes its own tests,
but together they fail. First that is shown with plain worktrees; then Helix detects it, tells the
agent concerned, gets a revision and commits a combination that was tested.

    python benchmark/demo.py                     scripted agents: no key, no network, no cost
    HELIX_KEY_FILE=... python benchmark/demo.py --live      real agents, about 0.01 USD, under the same cap

A live run may turn out differently each time; whatever happens is printed as it is.
"""

import argparse
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from helix.bench.agent import Agent  # noqa: E402
from helix.bench.budget import Ledger, load_key  # noqa: E402
from helix.bench.cases import build_branches, load_cases, merge  # noqa: E402
from helix.bench.conditions import CONDITIONS, head_of  # noqa: E402
from helix.bench.live import judge  # noqa: E402
from helix.bench.runner import commit_box, pytest_in  # noqa: E402
from helix.bench.scripted import scripted  # noqa: E402


def heading(text: str) -> None:
    print(f"\n== {text}")


def result(name: str, ok: bool, failed: list[str]) -> None:
    print(f"   {name:34} {'pass' if ok else 'FAIL'}" + (f"  {failed[0].split('::')[-1]}" if failed else ""))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--live", action="store_true", help="real agents (needs a key, costs money)")
    ap.add_argument("--case", default="shop-customer-lookup", help="a development case")
    args = ap.parse_args()
    case = load_cases("dev", [args.case])[0]
    ledger = Ledger() if args.live else None
    if args.live:
        load_key()

    heading("Two tasks, given to two agents at the same time")
    print(f"   A: {case.title_a}\n   B: {case.title_b}")

    with tempfile.TemporaryDirectory(prefix="helix-demo-") as t:
        root = Path(t).resolve()
        if not args.live:
            heading("Without coordination: separate worktrees and git merge")
            repo = root / "plain"
            shas = build_branches(case, repo)
            merged, conflicted = merge(repo, shas["a"], shas["b"])
            for name, sha in (("A alone, all tests", shas["a"]), ("B alone, all tests", shas["b"])):
                with commit_box(repo, sha) as box:
                    r = pytest_in(box)
                result(name, r.ok, r.failed)
            print(f"   {'git merge':34} {'conflict in ' + ', '.join(conflicted) if conflicted else 'clean, no textual conflict'}")
            with commit_box(repo, merged) as box:
                r = pytest_in(box)
            result("A and B merged, all tests", r.ok, r.failed)

        heading("With Helix" + (", live agents" if args.live else ", scripted agents"))
        (root / "rg").mkdir()
        cond = CONDITIONS["helix"](case, root / "rg", ledger, make_agent=Agent if args.live else scripted(case))
        try:
            seconds = cond.run()
            names = {"needs_revision": "sent back for revision", "deferred": "has to wait", "notice": "notified"}
            for r in cond.reports:
                text = r.get("reason") or r.get("text") or ""
                print(f"   {r['at']:5.1f}s  agent {r['side'].upper()} {names.get(r['how'], r['how'])}: {text[:300]}")
            for w in cond.workers.values():
                print(f"   agent {w.side.upper()}: {w.state} after {w.rounds} revision(s) {w.reason[:200]}")
            final = judge(case, cond.repo, head_of(cond.repo), case.graders)
        finally:
            cond.close()

        heading("The final main branch, judged by tests the agents did not write")
        for name, r in final.items():
            result({"suite": "existing tests", "a": "task A", "b": "task B", "hidden": "integration"}[name], r["ok"], r["failed"])
        good = all(r["ok"] for r in final.values())
        cost = sum(w.agent.usage.usd for w in cond.workers.values())
        print(f"\n   {'Both changes are in and work together.' if good else 'The combination does not work.'} "
              f"{seconds:.0f} s" + (f", {cost:.4f} USD" if args.live else ""))
        print("   Passing tests are evidence for these tests, not a proof of compatibility.")
        return 0 if good else 1


if __name__ == "__main__":
    sys.exit(main())
