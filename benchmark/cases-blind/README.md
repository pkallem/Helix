# Blind test set

24 pairs of changes: 13 conflicts and 11 controls. They were written by an author (a language model working
as a separate agent) who had not seen the detector, its results, the documentation or the other cases, so that
the set can show whether results on `benchmark/cases` carry over.

## What the author saw

Opened: `src/helix/bench/cases.py` and `src/helix/bench/validate.py` (case format and validator),
`benchmark/repos.json` (format of a repository entry), every file of `benchmark/cases/shop-two-settings`
(format example), and the names, not the contents, of the other directories in `benchmark/cases`. The project's
top-level file names and installed packages were listed. The validator imports `bench/runner.py`, which was
executed but not read. No detector was run on any case, before or after it was written, and no case was
changed or dropped with a detector in mind.

## How the pairs were made

Each pair starts from a way in which teams break each other: units, time zones, order of evaluation, None
against exceptions, aliasing of a cached object, stale caches, idempotency against retries, number formats,
wrapped exceptions, patched methods, numbered migrations, one-shot iterators, rules that contradict. The
coupling then got a place, often one with little trace in the static structure: a value in a log file, a number
in a file name, a string key in a registry, a method replaced at run time. In a control the two
changes touch the same function, file or data, or one uses what the other changes, but they are compatible. The mechanism of
every case is in `mechanisms.json` and `MANIFEST.json`.

No task occurs in more than one case. Task texts say what is wanted and do not mention the other change.

| category | conflicts | controls |
|---|---|---|
| api_change | 3 | 2 |
| db_schema | 1 | 1 |
| concurrent_features | 2 | 2 |
| refactor_feature | 1 | 1 |
| configuration | 2 | 1 |
| shared_utility | 3 | 2 |
| contradictory_rules | 1 | 2 |

## Base repositories

Five small projects were written for this set (in `repos/`, under the project's Apache-2.0 licence): a tide gauge
log, a payroll, a medical practice on SQLite, a build tool and a message bus. Three open-source projects are
fetched at a pinned commit: inflection (MIT), blinker (MIT) and itsdangerous (BSD-3-Clause). Their licence files
were read at these commits. `repos.json` records commits and which of their tests cannot run here.

## Validation

`validate_blind.py` points the project's loader at this directory and calls the unchanged validator:

    .venv/bin/python -B benchmark/cases-blind/validate_blind.py --repeat 3 --manifest

A case is accepted if the base suite passes, neither side's tests pass on the base, A alone and B alone pass
their tests and the whole suite, Git merges them cleanly, the merge fails (conflict) or passes (control) as
labelled, and the reference reconciliation satisfies everything. Three runs had to give the same result.
Hidden tests of controls exercise both changes together; they are therefore expected to fail on one side
alone. `sha256` in the manifest is computed by `digest` in `validate_blind.py`.

## Dropped

No case was dropped. In the first run two cases failed because of their base repository, not the pair:
blinker has one async test that needs pytest-asyncio (now deselected), and a test module of itsdangerous imports
another one that needs freezegun (both now removed). The cases themselves were not changed.

## Limits

All cases are in Python, small, and by one author, who is a language model. The reference changes are one way
to solve each task; for `clinic-third-migration`, for example, the conflict depends on both sides numbering
their script 003, as the convention of the repository suggests. In most conflicts one side's own tests
fail on the merge; only `relay-retry-duplicates` has a hidden test as well.
