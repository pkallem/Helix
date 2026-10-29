# What we measured

Every number we have, including the unfavourable ones.

Small, mostly synthetic cases. "Unseen" means that the code was frozen before anyone looked; all else was measured on cases
also used during development. A failed criterion is reported as failed; each was written before the result was seen.

| Question | Result |
|---|---|
| Do agents finish more with it than with a merge queue that tests the merge? | **No.** 10 of 48 task pairs failed, against 6 of 48. One model, claude-haiku-5-5 |
| Is it cheaper? | Per attempt 7% less, per finished pair 3% more |
| Does it save test time with 16 changes and slow suites? | **Not shown.** 8.7% (95% interval -2.5 to 19.7); we required 25% |
| Does it find conflicts without running tests? | **Not reliably.** On unseen cases it reported 9 of 13 conflicts and 8 of 11 compatible pairs, no better than chance (AUROC 0.45). On the cases it was developed on: 20 of 22, and 8 of 22 |
| Does testing the combination find them? | Yes, if both authors wrote tests: 13 of 13 unseen conflicts, no false alarm. A merge queue does the same. With the older tests only: 1 of 13 |
| Does it see every changed function? | Yes, except in files it skips. 0 of 13,697 changes missed in two packages it had never seen; in a third, sympy, 104 of 82,718. All 104 fit files with very long lines that look generated: there it reports only that the file changed, and marks its choice of tests as incomplete |
| Does it know who calls whom? | Links it is sure of are 97 to 99% right, but it **misses many direct calls**: 49% and 54% in the first two packages when first seen, 39% in sympy with the improved version. Its guesses in sympy are right one time in five |
| Can a model find conflicts nobody wrote a test for? | **Yes, in small unseen repositories.** 14 of 15 conflicting pairs, no false alarm, about 0.003 USD per check of 16 changes; in a second set 18 of 21 with 2 false alarms. The older tests found 2 of 36. The cases are easy and constructed |
| Can a model find conflicts that arose by themselves? | **Open.** It found none in 100 real merges when its tests had to confirm them, and missed all 12 known natural ones (11 share one cause, and in none did all changed files fit into the prompt). We searched 143,997 clean merges for more and confirmed only 2 new causes outside one project, too few to test it |
| Can a merge skip tests whose results are already known? | **Not enough to matter.** 42% less test time over 283 real merges (about 35% after a flaw found later); we required 50%. The typical merge got no faster, so it is not in the tool. No result was wrong |
| Does it help to run the generated test? | **Not shown.** Asking the model for the pairs, without any test, found 35 of 36 with 3 false alarms |

Details and every rejected idea: [docs/RESEARCH_AGENDA.md](RESEARCH_AGENDA.md), [benchmark/README.md](../benchmark/README.md),
[research/](../research). What is built, tested and missing: [docs/STATUS.md](STATUS.md).

## `clash` on two real projects

Run once each on 2026-12-27, on the parents of the two merges that our search had confirmed (`../research/realmerges.md`, 6.5). The cases were known
beforehand and chosen because a test shows them, so this is a demonstration and no rate. The model may know the public code.

| | Parents | Own tests | `--ai --no-tests` |
|---|---|---|---|
| python-json-patch, merge `30311c16` | `504f40ef`, `e1d055d4` | 4 tests fail only together | found, right cause, 0.0041 USD; 23 files not shown to the model |
| parsedatetime, merge `968646f1` | `5f79b54a`, `53b7d7ce` | 3 tests fail only together | nothing found, 0.0047 USD; 93 files not shown, among them the changed module as a whole (only its patch fits) |

To repeat: make a branch at each parent and one at their merge base, install the project's dependencies in `.venv`, then
`helix clash side-a side-b --base fork`.

## How a result is worded

| It says | It means |
|---|---|
| checks passed | Tests ran on the combination, and at least one is known to run the changed code |
| approved, not exercised | Tests passed, but none is known to run the changed code |
| cleared, not exercised | A suspected conflict was dropped because tests passed, though none ran the suspected use |
| unverified | Not enough was run to say anything |

None of these is a proof that two changes are compatible.
