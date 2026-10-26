"""Validates the cases of this directory with the project's validator, which stays as it is.

    PYTHONPATH=src python benchmark/cases-dev2/validate_dev2.py [ids] [--repeat N]

The roots are set before validate.py is imported because it copies ROOT at import time. BLIND is
redirected too: `cases.repos()` would otherwise read a file of the blind set. DEV2 is redirected so that
these repositories are not registered a second time under a prefix.
"""

import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent

from helix.bench import cases  # noqa: E402

cases.ROOT = HERE
cases.BLIND = cases.DEV2 = HERE / "not-used"

from helix.bench.validate import validate  # noqa: E402


def main(argv):
    repeat = 1
    if "--repeat" in argv:
        i = argv.index("--repeat")
        repeat = int(argv[i + 1])
        argv = argv[:i] + argv[i + 2:]
    bad = 0
    chosen = cases.load_cases(None, argv)
    for _ in range(repeat):
        with ThreadPoolExecutor(2) as pool:  # never more than two at a time
            for r in pool.map(validate, chosen):
                bad += not r["accepted"]
                print(f"{'ok  ' if r['accepted'] else 'FAIL'} {r['id']:26} {r['category']:20} {r['label']:8} "
                      f"interference={json.dumps(r.get('interference', []))} "
                      f"joint={len(r.get('unmet_joint_requirements', []))}", flush=True)
                for p in r["problems"]:
                    print("      ", p)
    print(f"{len(chosen) * repeat - bad} accepted, {bad} rejected")
    return bad != 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
