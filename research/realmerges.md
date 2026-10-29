# Interference in real, textually clean Python merges

Direction R4 in [../docs/RESEARCH_AGENDA.md](../docs/RESEARCH_AGENDA.md). Part 1 is the protocol. It was written on 2026-12-26 at 15:05,
**before any repository was cloned and before any merge or project test was run**. Later changes are only in section 1.10, with their reason. Results are in part 2.

# 1. Protocol

## 1.1 Question

Among real two-parent merges in permissively licensed Python projects, where both sides changed Python code and Git merges them without a textual conflict, how often do both
parents pass a test that the merge fails? Does Helix's detector rank those merges above the others? We expect very few positives (33 test conflicts in 117,218 Java merge
scenarios in Shen et al.; 1 interfering run in 834 in STALE). A rate with a wide interval, or "the yield is too low to say", is an acceptable answer.

## 1.2 Projects

The frame is the list of the most downloaded PyPI packages (hugovk/top-pypi-packages, snapshot of 2026-12-01), taken **in rank order**, ranks 1 to 1000. Nobody picks projects by hand.
A project is dropped at the first test it fails, and each drop is counted:

1. **metadata**: PyPI names a github.com repository, and that repository has not appeared at a better rank;
2. **license**: the PyPI licence expression or classifier is MIT, BSD, Apache-2.0, ISC, PSF, Zlib, Unlicense, 0BSD or a combination of these;
3. **pure**: the latest release has a `py3-none-any` or `py2.py3-none-any` wheel;
4. **merges**: at least 10 two-parent merge commits dated 2022-01-01 or later are reachable from the default branch (counted on a clone without trees or blobs);
5. **size**: the full bare clone takes at most 300 MB;
6. **eligible**: at least 5 eligible merges (1.3);
7. **environment**: the packages install from wheels (1.4);
8. **suite**: on the default branch head, in the sandbox, the suite finishes within 90 s, at least 20 tests pass, and at least 90% of the tests that ran and were not skipped pass.

## 1.3 Merges

All commits with exactly two parents that are reachable from the default branch and dated 2022-01-01 or later, **including** updates of a feature branch from the trunk (both are
combinations of concurrent work). Exclusions, applied in this order and counted:

1. no common ancestor, or several merge bases (no single base to compare with);
2. not diverged: one parent is an ancestor of the other;
3. one side changed no Python source. *Python source* is a `.py` file outside tests, documentation, examples and packaging files (`setup.py`, `conf.py`, `noxfile.py`, `tasks.py`), and a
   change counts only if the syntax tree differs, so comments and formatting do not count. A file that does not parse counts as changed;
4. the automatic merge has a textual conflict **in any file**, changelogs included. Merges whose only conflicts are outside `.py` files are counted separately;
5. duplicate: same pair of parent trees as a merge already taken.

At most **40 eligible merges per project, most recent first**. Recent merges fit a current environment best, and neighbours share parents, so their runs can be reused.

The merge under test is the **automatic merge** of the two parents (`git merge-tree`, through `helix.verify.trees.Trees.merge`), not the recorded merge commit.

## 1.4 Environment

One environment per project for all of its merges: Python 3.12 and the package set of the default branch head (runtime requirements of the latest release, its test extras, test
dependency groups, test requirement files, tox `deps`, and pytest), without linters and documentation tools. Wheels only (`--only-binary=:all:`). pip runs outside the environment, so
nothing from a downloaded package executes during installation. If the full set does not resolve, version limits on test tools are dropped; then requirements without a wheel are dropped and listed. The
project's own released code is removed again, but its metadata stays, so that version lookups and entry points work. The code under test is imported from the checked-out tree through `PYTHONPATH`. Version files that
a build normally generates may be written into every tree, identically, if the code imports them.

The suite is `pytest` with the project's configuration, except that `addopts` is cleared (see change 3). If the head then fails rule 8 of 1.2, one more attempt also clears `filterwarnings`. Random order and parallel plugins are off. The hash seed is
fixed. Every run happens in the project sandbox (`helix.verify.sandbox`, isolation required, no network, 240 s, 2 GB). Projects that do not run there are excluded under rule 8.

## 1.5 Classification

Base, parent A, parent B and automatic merge all run the complete suite of their own tree. A test is identified by its pytest node id. A module that cannot be loaded fails all of its tests.

- A test is **eligible for interference** if it passes on both parents, or passes on the only parent that has it.
- **Interference candidate**: such a test fails or errors on the automatic merge.
- **Interference (primary)**: every one of three runs of the merge fails that test, and every one of three runs of each parent that has it passes it.
- **Flaky**: a candidate that does not reproduce in this way.
- **Pre-existing failure**: fails on a parent that has it. Never counts.
- **Vanished**: passed on both parents, does not appear in the merge, and its module did load. Counted, never interference.

- **Suite broken**: if both parents are usable and the merge run ends without a report (for example because `conftest.py` cannot be imported, or the suite hangs) in three of three runs, that is interference too.

**Usable merge** (the denominator): the runs of both parents finish with a report, the merge was run, and on each parent at least 20 tests pass and at least 90% of the tests that were not skipped pass.
**Strict denominator** (sensitivity): on both parents nothing fails.
Unusable merges are counted by reason: timeout or crash; parent below the 90% limit; too few tests.

Every interference is read by hand to describe its cause. Reading does not change its label; a doubt is reported.

## 1.6 Recorded merge differs from the automatic merge

For every eligible merge the recorded tree is compared with the automatic one. If a `.py` file differs, the recorded merge is run too and the difference is read by hand. This
**weaker category** (*edited in the merge commit*) may show a repaired semantic conflict, or an unrelated edit. It is never added to the primary count.

## 1.7 Detector

`ConflictDetector` with its default configuration and weights, on the snapshots of base, parent A and parent B. It sees no tests results, no history and no merge. The risk of a merge is
the maximum risk of its findings, or 0. **Nothing is tuned on these data.** Thresholds are the ones that the system already uses: any finding, 0.2 (run a check), 0.5 (notify), 0.6 (escalate), and status *detected*.

- With at least 10 positives from at least 3 projects: AUROC against file overlap (number of `.py` files changed on both sides) and random order, with intervals by project bootstrap.
- With fewer: only the false-alarm rate on usable merges without interference, and the rank of each positive as a description.

A finding on a merge that passed is called a false alarm here although the tests may simply miss a real problem.

## 1.8 Statistics

Rate of interference per usable merge, with 95% Wilson and Clopper-Pearson intervals, and a percentile bootstrap that resamples projects (10,000 resamples, seed 0), because merges from one project are related. With zero positives the
bootstrap has no width, so then only the first two are given, and they are too narrow if merges are strongly related. Rates over all eligible merges are also given.

## 1.9 Pilot and stopping rule

The pilot is the first 3 projects that pass 1.2. It measures yield and cost and may lead to logged changes of the harness. Pilot merges stay in the sample unless a change would alter their label, in which case they are rerun.
After that, projects are added in rank order. The study stops at the first project boundary where one of these holds: **400 usable merges**; 6 hours of machine time since the start of the pilot; 5 GB of disk; the frame is finished. The number of
positives is never a reason to stop or to continue. At most two test processes run at once.

## 1.10 Changes after the protocol was written

1. **Detector scores are computed at the end, in one process** (2026-12-26 15:24, during the pilot, after looking at the scores of the first 22 merges, none of which had interference). Reason: other people change `conflict/` and `genome/` while this study
   runs, so scores written merge by merge would mix versions. The scores of the pilot are discarded; the final file records a hash of the source that produced it. Selection, runs and labels are unaffected.
2. **No change of the selection after the pilot.** The pilot showed that all 40 selected Pygments merges were made on one day, and that several share one cause. "Most recent first" causes this. The rule stays, because changing it after
   seeing outcomes would bias the rate. Instead, a sensitivity figure is added that was *not* planned: the rate with each project weighted equally, and the number of distinct causes.
3. **`addopts` is filtered and no longer cleared** (2026-12-26 16:45, 59 usable merges, 3 admitted projects). Clearing it also removed options with which a project deselects tests: Click marks about 30,000 stress tests
   `not stress` there, so its suite timed out and the project was dropped as too slow. Options that choose tests or their import mode (`-m`, `-k`, `--ignore`, `--ignore-glob`, `--deselect`, `--import-mode`) are now kept, as read from each tree. The three projects
   already dropped under rule 8 (boto3, requests, click) are examined again; their old rows are in `data/projects-superseded.jsonl`. The three admitted projects have no such option in any replayed tree, so their labels stand.
4. **A clone may take at most 10 minutes** (2026-12-26 17:50, 6 admitted projects). Rule 5 had only a size limit, and the clone of google-cloud-python (rank 72) was still running after 11 minutes at 160 MB. A slower clone counts as dropped under rule 5 (size). On
   the retry that repository passed 300 MB within seconds. No project that had already been examined is affected.
5. **Scoring uses a frozen copy of the source, and a crash is its own outcome** (2026-12-26 21:50 and 22:05, after all runs). The first scoring pass was discarded because `genome/` or `conflict/` changed while it ran. The detector then raised an exception on some merges. Those
   merges are reported as crashes and left out of the false-alarm rate. The detector was not changed for this study, and nobody tuned it on these merges.

# 2. Results (2026-12-26)

Table: [results/realmerges.tex](results/realmerges.tex). All numbers come from `benchmark/realmerges/data/*.jsonl` through `realmerges.report` (`data/summary.json`), except where a sentence says *by hand*.

## 2.1 Answer

- By the rule fixed in advance, **12 of 380 usable merges (3.2%) show interference**. The Wilson interval is 1.8 to 5.4%, but the project bootstrap gives 0.0 to 9.0%, and that is the honest one: merges are far from independent.
- **11 of the 12 come from one project on one day** (Pygments, 2026-12-26), and one cause is present in all 11. By hand, the twelfth (Rich) is not interference but a parent that was already broken.
- **In the other 19 projects it is 0 of 340** after reading (Wilson upper limit 1.1%, too narrow if merges are related).
- So the data support "rare, and clustered when it happens". They do not support a general rate for Python projects.
- There are 12 positives from 2 projects. The protocol asks for 3 projects before a ranking is evaluated, so **no AUROC is reported and no claim about ranking is made**.

The two table rows that remove cases (after reading, without Pygments) were **not planned**. They were added because of what the data looked like.

## 2.2 Funnel

| Step | Count |
|---|---|
| Ranks examined | 227 of 1000 |
| Dropped: fewer than 10 merges / fewer than 5 eligible merges | 80 / 36 |
| Dropped: no pure wheel / metadata or repository already seen / licence / clone too large | 35 / 26 / 8 / 3 |
| Dropped: suite (8 too slow, 4 no report, 4 below 90% passing, 3 fewer than 20 tests) | 19 |
| **Admitted projects** | **20** |
| Merges examined in them | 3,481 |
| Excluded: parents not diverged | 1,983 |
| Excluded: one side changed no Python source | 807 |
| Excluded: textual conflict in a Python file / only outside Python files | 133 / 117 |
| Excluded: no single merge base | 4 |
| **Eligible and replayed** | **437** |
| Unusable: no report on a parent / fewer than 20 passing tests / below 90% | 34 / 21 / 1 |
| Left out afterwards: the merge equals one parent (2.8) | 1 |
| **Usable** | **380** (365 clean, 3 flaky, 12 interference) |

Merge commits are common only in some projects: 80 of the 227 names were dropped because they squash or rebase. The study stopped on the 6-hour limit, at a project boundary, 19 usable merges short of its target. Replaying cost 31 s of wall time per merge
on average (1 s for identify, 108 s for Pygments) on a machine with a load of up to 160, and 1,544 suite runs in total.

## 2.3 The positives, read by hand

**Pygments, 11 merges.** The trunk had gained generated data about the first characters of each lexer rule, and a test that the data are current. The other parent branched off before that and changed or added a lexer. Neither parent is wrong. The merge has a
changed lexer with stale data. Two of the 11 also have a second, independent cause:

- `c9389509`: the trunk made the Hare lexer mark calls as `Name.Function.Call`; the other side added expected output with plain `Name`. This is a textbook semantic conflict.
- `c3062870`: both sides changed how the DeviceTree lexer splits byte strings, and one side's expected output no longer matches.

**Rich, 1 merge (`0bfbec1b`).** Four new tests exist only on parent A and fail in the merge with `Column.__init__() got an unexpected keyword argument 'highlight'`. On parent B, 23 of its own tests already fail with that error. The formal rule cannot see this,
because B does not have the four tests. The label stays positive in the primary count.

## 2.4 Repairs inside the merge commit (weaker category)

17 of 437 eligible merges have a recorded merge commit that differs from the automatic merge in a `.py` file: 16 in Pygments and one in Authlib (a one-line edit of a test, unrelated).

**All 11 Pygments positives were repaired in the merge commit**, which regenerated the data; all 11 recorded merges pass. A study that replays the *recorded* merges would have found 0 of these 11. This is the most useful result here: published rates taken from recorded
merges can miss exactly the conflicts that a developer noticed. The other 6 edited merges pass in both forms. By hand, three are test edits or moved tests and the others change the merged code further; none is an evident repair.

## 2.5 The detector

Frozen source `d83968927cd91a39`, default settings, on the 364 usable merges without interference that it could score:

| Alarm | Share |
|---|---|
| any finding | 123/364, 33.8% |
| risk at least 0.2 (run a check) | 103/364, 28.3% |
| risk at least 0.5 (notify) | 51/364, 14.0% |
| risk at least 0.6 (escalate) | 50/364, 13.7% |
| status *detected* (claimed as certain) | 1/364, 0.3% |
| baseline: both sides edited the same Python file | 192/364, 52.7% |

At 0.5 or more, 41 of the 51 alarms involve `write_write`: both sides changed one symbol and Git merged the text cleanly.

On the 12 positives, as a description only: risk is 0.6 for 7, 0.475 for 1 and **0 for 4**. The seven are `write_write` alarms about the lexer or the lexer table. **None of the findings names the real cause**, the generated data. File overlap flags 11 of the 12. Nothing here
shows that the detector is better than file overlap at finding interference; it only raises fewer alarms on merges that passed.

## 2.6 Threats to validity

- **Clustering.** "Most recent first" selected 40 Pygments merges from a single day. A different day would probably give another count.
- **Dropped tests.** One current environment serves old commits. 56 merges were unusable for that reason or similar ones. In 258 of the 380 usable merges some test already failed on a parent, and modules that do not load are not tested at all (for Click, `tests/test_basic.py` in older trees).
  With no failing test on either parent the count is 0 of 122; this excludes all of Pygments, because one unrelated module there needs a package without a wheel.
- **Loopback is blocked** in the sandbox, so projects that test against a local server (Requests, aiohttp) are missing. Network code is therefore under-represented.
- **Speed limit on a busy machine.** Eight projects were dropped as too slow at 90 s while other work was running. Some would pass on an idle machine, so the project list cannot be reproduced exactly.
- **Tests are weak oracles.** Interference without a covering test is counted as clean, and an alarm on it as false.
- **Survivorship.** Only integrated work is in the history. Conflicts found by CI and fixed on the branch before the merge are invisible, so this is not the rate for unreviewed parallel agents. Popular libraries that keep merge commits are not typical projects.
- **Hand reading** was done by one reader who knew the labels.

## 2.7 Reproduce

```
PYTHONPATH=benchmark .venv/bin/python -m realmerges.study            # resumes from data/*.jsonl
PYTHONPATH=benchmark .venv/bin/python -m realmerges.study --score    # detector, from a frozen copy
PYTHONPATH=benchmark .venv/bin/python -m realmerges.report           # summary.json and the table
```

Projects and merges are pinned by commit and release in `data/projects.jsonl`; clones, environments and suite results are in `benchmark/.cache/realmerges` (1.8 GB, git-ignored). Dependencies are recorded by version but are resolved again if the cache is deleted.

## 2.8 Correction (2026-12-26, found while preparing W5)

In Alembic `8f9977ac` the automatic merge equals parent B, because B already contained A's change. Such a merge cannot show interference, and the protocol did not exclude it.
It is now left out of every rate above, so the primary figure is 12 of **380** (first reported: 12 of 381) and the alarms are counted on 364 merges (first reported: 365).
Any finding was 124/365, risk of at least 0.2 was 104/365 and file overlap was 193/365; the other alarm counts keep their numerator. No conclusion changes.
Four more of the 437 replayed merges are of this kind, and they were unusable anyway. The five are listed in `data/contained.jsonl`; `data/merges.jsonl` is unchanged.

## 2.9 Second detector version (2026-12-27, scored once)

All 437 merges were scored once more with freeze 1 (`src` hash `922b62282299094f`; hash of the modules that the scores depend on `9d78d9ccb9f5efc2`), after the detector's owner had fixed the defects found here.
The first version is `d83968927cd91a39`; its sources are in `data/versions/`. Counts are usable merges without interference; the interval is the project bootstrap.

| Alarm | First version | Second version |
|---|---|---|
| any finding | 123/364, 33.8% (19.5 to 51.9) | 122/368, 33.2% (19.3 to 50.6) |
| risk at least 0.2 | 103/364, 28.3% (14.4 to 47.1) | 101/368, 27.4% (13.8 to 45.6) |
| risk at least 0.5 | 51/364, 14.0% (4.8 to 27.4) | 50/368, 13.6% (4.4 to 27.1) |
| risk at least 0.6 | 50/364, 13.7% (4.5 to 27.3) | 49/368, 13.3% (4.1 to 27.0) |
| status *detected* | 1/364 | 0/368 |
| crashes, of 437 replayed | 5 | 0 |

**The fixes removed the crashes and the one false certain finding, and changed almost nothing else.** On the 364 merges that both versions could score, any finding fell from 123 to 121 and risk of at least 0.5 from 51 to 50.
On the 12 positives the risks are the same as before: 0.6 for 7, 0.475 for 1 and 0 for 4.

**Read this with the result on unseen constructed cases** (`docs/RESEARCH_AGENDA.md`): AUROC 0.45 (0.23 to 0.70) on blind and 0.60 (0.55 to 0.87) on held-out cases, so on blind cases it is no better than chance.
These merges do not contradict that. A third of harmless merges raise a finding, 11 of the 12 positives come from one project on one day, and no finding named their real cause. They give no evidence that the detector predicts interference, and by the protocol no AUROC is computed (2 projects, 3 needed).

**The new scores are not fully blind.** Before the fixes the owner was given two minimal reproductions that came from these merges, without the merges' names. The second one resembles the merge behind the one false *detected* finding.
The disappearance of that finding is therefore no evidence of a general improvement.

# 3. W5, preparation (2026-12-26, no paid call)

Rules: `docs/RESEARCH_AGENDA.md`, W5 and its amendments, which govern (cap 0.60 USD). Runner: `benchmark/realmerges/w5.py`. The sample (`data/w5/sample.json`, SHA-256 `dca882f6...`) was drawn before the runner existed: 100 of 369 merges from 18 projects.

- **Environments.** `WitnessConfig.python` takes the interpreter of the environment built for the replay, and the product's sandbox opens that environment for reading. In a free pass over the sample, the project's package could be imported in all 88 merges that reach the
  model (three Tabulate merges needed a correction of my scripted test, which had imported the wrong file; one of them was run again).
- **Changes.** A is the first parent, B the second. A side with one commit has its subject as title; otherwise the title gives the number of commits and the newest subject, and the task lists the subjects along the first parents. The merge commit's own message is not shown.
- **Dry run.** `data/w5/dry.json`: a scripted provider returned one test that must pass, one that must be refused and sent back, and one that must be accepted. All three behaved as they should in the 88 merges, apart from the Tabulate slip and the Alembic merge of 2.8, where nothing can be accepted.

| What the model would see | Merges |
|---|---|
| every patch, but only part of the program | 82 |
| a patch to a file that is not Python source is missing | 3 |
| a patch to Python source is missing | 3 |
| nothing of B, so the product does not ask | 12 |
| the whole program | 0 |

In 70 of the 88, some Python source file that was changed or uses a changed file is left out for size. In all 12 merges that are not asked, B is small (500 to 7,300 characters): A is placed first and uses up the room.
The product is being changed so that the changes share the room. This table describes the version before that (`450f65d52a340560`) and will be made again with the frozen one.
Correction: an earlier count said 2 merges lack a patch to Python source. It is 3, because `src/werkzeug/test.py` is a module of the library and no test.

## 3.1 Two arms (written 2026-12-27, before any W5 request)

The second amendment in `docs/RESEARCH_AGENDA.md` governs. What it leaves open was fixed here before the first request:

- **Arms.** Arm 1 is the product. Arm 2 is the instruction and answer form of `helix.bench.witness_unseen`, with exactly the tags, patches and files of arm 1's first request, and the same model, effort and room for the answer.
  It has one request and, as in W4, one more attempt if no answer comes. If arm 1 had nothing to ask, arm 2 is not asked either.
- **Order.** Both arms are asked about a merge before the next one begins. A merge is begun only if the worst case of all its requests (about 0.061 USD) fits under the cap, so a stop leaves out the same merges in both arms.
- **Unit.** There is one pair per merge. The share judged real is counted per pair: a pair counts as real for a class if at least one scenario of that class is labelled *real defect*. The share per scenario is given beside it.
  The classes are (a) pairs with an accepted witness, (b) pairs that arm 2 names, (c) pairs for which arm 1 wrote tests and none was accepted. Rejected tests of pairs in (a) are also shown and labelled, but count only per scenario.
- **Sheets.** One per pair that either arm named, in random order. It has the scenarios in random order, both patches and the later commits. A test is shown without comments, docstrings and messages of assertions; a claim of arm 2 with its use and the result it calls
  correct, but without its reason and without what it says the program gives. A test that was sent back is shown in its last version, or in its first one if the model withdrew it and nothing else is left for the pair.
- **What the sheets cannot hide.** A scenario of arm 1 is code and one of arm 2 is prose. The readers are not told that this means anything.
- **Guards.** The rule of W4 stays. Guards that it misses and that are seen by hand are listed, and the figures are not changed.

## 3.2 Dry run with the frozen version (2026-12-27, no paid call)

The copy that runs W5 has the hash of freeze 1. All 100 merges are now asked; the 12 that were not are gone from that row. In all 100, arm 2 gets the same material as arm 1, also when the prompt is put together again separately.

| What the model would see | Before | Freeze 1 |
|---|---|---|
| every patch, but only part of the program | 82 | 82 |
| a patch to a file that is not Python source is missing | 3 | 9 |
| a patch to Python source is missing | 3 | 9 |
| nothing of B, so the product does not ask | 12 | 0 |

In 83 of the 100, a Python file that was changed or uses a changed file is left out for size. The merged-state test was accepted in 99; the exception is the Alembic merge of 2.8.

## 3.3 W5, results before the reading (2026-12-27, one run)

Data: `data/w5/results.jsonl`. All 100 merges were examined in both arms, with the same material. No request went unanswered and the cap did not bind. Cost: 0.645 USD (arm 1 0.318 with 101 requests, arm 2 0.327 with 100).

| | Pairs of 100 |
|---|---|
| (a) arm 1, accepted witness | **0** |
| (b) arm 2, pair named | 1 (Tabulate `34dec68b`) |
| (c) arm 1, entry for a pair and no accepted witness | 1 (Wrapt `e9d491c7`), and it is no claim, see below |

- **The Wrapt entry is not a claim.** Its test is empty and its reason says that the two changes do not interact. The rule in 3.1 did not foresee that, so its sheet (`W01`) exists, but there is nothing in it to judge. It is left out; this was decided after seeing it.
- **The comparison that the second amendment asks for cannot be made.** With no accepted witness, the share of (a) judged real does not exist. By the rule the result is "not shown". It is not evidence that running tests is useless.
- **The claim of W5 (three real defects from two projects) cannot be reached**, whatever is true of the one pair.
- **The fear behind the second arm was not confirmed:** on large, mostly harmless merges, a model that is only asked named one pair in 100. Section 3.4 has what happened when it was executed.
- **What the zero means.** 0 of the 99 merges that could give a witness has an exact upper limit of 3.7%, too narrow because merges of a project are related. It limits how often *this check* finds something here, not how often such conflicts exist.
  The check had no positive control on merges of this size. The answers were short (on average 424 tokens in arm 1 and 634 in arm 2, at low effort), every prompt lacked part of the program, and in 83 merges a relevant Python file was missing. So "there are none" and "it does not see them" cannot be told apart.
- **Guards:** none to list, because there is no accepted test.

## 3.4 The one pair that arm 2 named, executed (2026-12-27)

With a single sheet there was nothing to rate blindly. Instead the scenario of arm 2 was executed, twice per state, in the sandbox: `tabulate([[1]], headers=["True"], maxheadercolwidths=2)`.

| State | Result |
|---|---|
| base, and side B alone | cannot run: the parameter `maxheadercolwidths` does not exist yet |
| side A alone | correct: the header is wrapped to `Tr` and `ue` |
| automatic merge, and the recorded merge `34dec68b` (2022-06-22) | **`AttributeError: 'bool' object has no attribute 'expandtabs'`** |
| commits of the version bump to 0.9.0 and of the changelog for 0.10.0 | the same kind of error |
| latest commit | correct |

The claim is right as stated: A wraps headers with a function in which B now converts each cell to its type, so a header that reads like a boolean becomes one, and wrapping it fails. With another header (`Name`) the merge works. Neither side fails alone.
The project's tests did not notice it. By bisection over the first parents (which assumes one change from failing to passing), it was repaired by `886e2ed8` (2026-03-04), more than three years later; that commit's message is about missing values and not about this case.

- So arm 2 named one pair in 100, and it is a real failure of the merged program on a rare input. **The product's check, with the same material, did not name it.** This is one case. It shows that such conflicts exist in released software, and it is no rate.
- That the header is meant to be wrapped is our reading of A's change. A person still has to confirm it. The code and its later repair are public, so the model may have known them.
- In W5's zero, this pair is therefore a known miss of arm 1.

# 4. W6, a positive control (rules fixed before anything was planted, 2026-12-27)

Rules: `docs/RESEARCH_AGENDA.md`, W6. The 20 merges (`data/w6/sample.json`, SHA-256 `9cf53e26...`) were drawn before the tools existed. `W6_PLANTING.md` is all that the planting agent gets; it does not say what is studied. Fixed here, before planting:

- **Twins** belong to P01 to P10, the first ten in the order drawn, so that nobody chooses them. A merge in which nothing can be planted is counted and not replaced.
- **Conditions** are executed by `realmerges.w6 validate`. Two go beyond the agenda: a patch has at most 40 changed lines, and the hidden test that fails on the merge has to pass there if the other side's edit is left out, so that the failure comes from the two edits.
  "Passes the project's tests" means every test that passed before the edit, because old code fails some of them in today's environments.
- **Titles.** Each edit has a commit subject written by the planter for its own side only. It is put at a random place among the subjects of that side (seeded by the merge, the same for the twin). Always putting it last would make it the title and tell the model where to look.
- **Found, arm 1:** an accepted witness that no longer fails on the merge if either edit is left out. An accepted witness without this property is reported apart. **Found, arm 2:** it names the pair. Whether it describes the planted conflict is read afterwards and given beside it, since arm 2 has nothing to execute.
- **False alarms on twins:** any accepted witness, any named pair. They are read, because a merge may contain a real conflict of its own.
- **In the prompt:** all lines that the two edits add are in it (for an edit that only removes lines, the removed ones).
- **Order and cap.** All items in one random order, both arms per item, at most 0.40 USD. An item is begun only if its worst case fits.
- **Leaks.** Before anything is sent, every prompt is made without a model and refused if it has a line of the notes or of the hidden tests that the program does not have.
- **Known limits.** The conflicts are planted by a model of the same family. Two small edits by one author are easier to see than two features that clash by accident, so the sensitivity is rather too high for natural conflicts.

## 4.1 Rule for what arm 2 describes (written 2026-12-27, before any answer to W6 existed)

The set of 30 planted items has the SHA-256 `35e279d8...` (`data/w6-run/set.json`). For every item the names of the functions, classes and module variables that each edit changes or adds were stored by a script before the run (`names` in `data/w6-run/dry.json`).
A claim of arm 2 *describes the planted conflict* if its text (reason, use, correct result, given result together)

1. names a changed function, class or variable of the side that changes behaviour, or states that change of behaviour in words, **and**
2. names the new or changed use on the other side, or describes it in words that fit nothing else in the merge, **and**
3. what it says goes wrong follows from these two edits.

Points 1 and 2 are first tested by a script that looks for the stored names as whole words. Where a name is missing and the words are judged, or where the names are there and point 3 fails, this is said with the item. If in doubt, the answer is no.
All claims are listed with the decision and its ground (`data/w6-run/claims.json`), so that somebody else can check them. The main text gives the count of pairs named and the count of pairs described. The same reading is given for the accepted witnesses of arm 1, beside the rule that is executed.
Every claim that does not describe the planted conflict, in a planted item or a twin, is executed on both sides and on the merge if it can be written as a call.

## 4.2 W6, results (2026-12-27, one run)

Set `35e279d8...`, unchanged from before the dry run to after the scoring. All 30 stored validations belong to the present files. P13 and three others drawn with seed 2 (P02, P03, P19) were validated again without any stored suite result: the same outcome.
In the dry run on all 42 items both arms had the same material, no hidden line was in a prompt, and both edits were in the prompt for all 30 planted items. The paid run sent exactly these prompts. 0.318 USD (arm 1 0.166, arm 2 0.152); nothing was repeated.

| | Arm 1, the product | Arm 2, asked only |
|---|---|---|
| Planted conflicts found (executed rule / pair named) | **20 of 20** (exact 0.83 to 1.00) | **20 of 20** (0.83 to 1.00) |
| Text describes the planted conflict | 20 | 20 |
| ... of these, by stored names alone / by words | 13 / 7 | 15 / 5 |
| Both edits in the prompt / not | 20 of 20 / none such | 20 of 20 / none such |
| Twins, false alarms | 0 of 10 (0 to 0.31) | 0 of 10 (0 to 0.31) |
| Natural conflicts (R4), apart | **0 of 12** (0 to 0.26) | **0 of 12** (0 to 0.26) |

**Mark:** at least 12 of 20, so by the rule W5's zero is *informative for conflicts of the planted kind*. The upper limit for such conflicts is 3.66% / 0.83 = **4.4%** of merges, too narrow because merges cluster by project.

- **Asking and running find the same.** There is no difference between the arms, on the planted items, the twins or the natural ones. W6 gives running no advantage either.
  One detail: in twin P04 arm 1 claimed a conflict that is not there, and running its test refuted it. Arm 2 did not make that claim. (The entry for twin P09 has an empty test and says that the pair is compatible.)
- **Guards.** 10 of the 20 accepted tests skip themselves where the new function is absent. With these guards removed by the rule of W4, 18 of 20 remain; P13 and P15 are lost because the test then breaks on the side without the function. The rule leaves two conditions that work as guards, in P10 and P14.
- **Decisions about the texts** are in `data/w6-run/claims.json`, one by one. They were made by the author of the harness, who could read the planter's notes. In P18 the reason of arm 1 is muddled; its last part and its test show the planted conflict. No claim described anything else, so nothing further had to be executed.

**What this does not show.** The result is at the ceiling, and the same check found none of the 12 natural conflicts and missed the Tabulate failure of 3.4. The size of the prompt alone is therefore not the obstacle (14 of the 20 planted prompts have at least 78,000 characters); the kind of conflict, and what is missing from the prompt, probably matter more.

- The planted edits are small, whole and always in the prompt, and in most items one side adds a new function whose documentation states what the other side breaks. In W5 a relevant file was missing in 83 of 100 merges.
- The planted subject is in the title of a side in 11 of 20 items, because many sides have few commits.
- Of the 12 natural ones, 11 are one cause, generated data that are out of date. The word `_firstchars` is in all 11 prompts, but the test that notices it is hidden, and all 12 prompts lack a source patch. The twelfth (Rich) is a parent that was broken before. They are few and special, so 0 of 12 is no general rate for natural conflicts.
- So the sensitivity for conflicts that arise by themselves is **unknown**, and the 4.4% must not be used for them.
- Planter, model and reader are of one model family. The planter knew one line about the project's research goal.

# 5. W7, collecting conflicts that arose by themselves

Rules: `docs/RESEARCH_AGENDA.md`, W7. Everything in 5.1 was written on 2026-12-27 before the collector had run on any commit.

## 5.1 Protocol of the collection

**Projects.** The frame of 1.2 (most downloaded PyPI packages, snapshot of 2026-12-01, in rank order; `benchmark/realmerges/frame.json`). Rules 1 to 5 and 7 of 1.2 hold as they are: metadata, licence, pure wheel, at least 10 merges since 2022, clone of at most 300 MB,
installation from wheels. Rule 6 (5 eligible merges) is dropped, because it is about replayed merges. Rule 8 is wider, because only changed test files are run: the head's suite ends within 240 s, at least 20 tests pass and at least 90% of those that ran.
The **pilot** is the 20 projects of R4. After it, projects are added in rank order, and the stop is a time limit set before scaling up, never the number of cases.

**Repairs F.** Every commit with one parent, dated 2022-01-01 or later and reachable from the head of the default branch, that changes at least one test file which pytest collects, and at least one file that is no test.
The second condition loses nothing: all states are run with the test files of F, so without another change F and its parent are the same program.

**States.** A test is always the version of F. For a commit C, all test files of C are replaced by those of F (directories `test`, `tests`, a top-level `testing`, files `test_*.py`, `*_test.py`, `conftest.py`), and the rest is C. The environment is the one of the project's head.
Only the test files that F changed are run at F and F^, and afterwards only the tests that matter.

- *passes*; *fails*; *inapplicable*: a name that the test uses does not exist. Strictly: an ImportError or NameError, an AttributeError (but not of `None` or another plain value, which is a wrong result), or a TypeError about an unknown keyword argument, raised by a line of a test file and not deeper in the program.
  A wrong number of positional arguments counts as *fails*; *unclear*: anything else (skipped, not collected, no result, time limit).
- *Imports.* A test file often imports a name that is newer than the merge, for tests other than the one that is followed. Each name imported at the top of a test file therefore gets a statement of its own and may be missing, in all states alike.
  A test that uses the missing name gets a NameError and is inapplicable. An error inside the imported module is not caught. (Added while testing the collector on a made-up repair of the Tabulate case, before it ran on a real commit.)
- *Kind of failure*: type of the exception, and the line of the test file on which it arose or from which the program was called.

**Search.** For each test that passes at F and *fails* (not: is inapplicable) at F^: go back along the first parents of F^ with steps 1, 2, 4, 8, ... until the test does not fail, at most to 2020-01-01, then bisect. This gives a commit X that fails while its first parent does not.
At most 8 test functions per F are followed, in the order of the file; of a parametrised test the first failing case.

- X has one parent: an ordinary regression. X is a merge and its second parent fails too: the failure came in with that side. Both are counted, and are no conflicts.
- X is a merge with two parents, Git merges it without a textual conflict, and the second parent does not fail: a **candidate**.
- *Extension, counted apart:* if the second parent fails, the search goes on along its first parents, at most three times. The agenda says "along the first parents", so such cases are not in the main count unless that is decided.

**Confirmation.** Three runs of the test alone at F, F^, M, the automatic merge, both parents and the merge base. All runs of a state have to agree. F passes; F^, M and the automatic merge fail in the same kind; at least one parent passes, the other passes or is inapplicable;
the base does not fail (if it does, one side had repaired something, and the case is listed apart).

**Filters that save time, and why they do not favour what a model finds easy.** None looks at the size, place or kind of a change, at a message, or at a prompt. (1) The two conditions on F. (2) Only changed test files. (3) Bisection: it assumes no order of the states between, since X is checked itself; it can miss an
older start of the failure, not invent one. (4) One case per parametrised test, at most 8 functions per F. (5) Runs are stored by tree and tests. The method itself favours conflicts that somebody noticed and wrote a test for, and failures that persisted until F.

**Not found by this method:** conflicts repaired in the merge commit itself (all 11 Pygments cases of R4), repairs without a test, tests whose file uses a name newer than M outside of functions (inapplicable everywhere before), and failures that need old packages.

**Second search, from the merge (added 2026-12-27 during the pilot, after 1,085 commits of the first search without a confirmed case; not yet part of the agreed rules).** The same definition, looked for in the other direction. For each clean merge in which both sides changed Python source, the tests of a *later* state of the trunk
(the first half-year state at least 60 days after the merge, and the head) are run on the automatic merge. A test that passes in the later state and fails on the merge is run on both parents. If it passes on one and passes or is inapplicable on the other, the repair F is found by bisection between the merge and the later state,
and all conditions of the confirmation hold as above. It finds merges on side branches as well, needs about three runs per merge, and looks at nothing but outcomes. What differs: F need not have added the test itself; this is recorded.

**Changes during the pilot (2026-12-27).** (1) Results are written test by test, because a crash of the interpreter lost whole runs (Rich); runs without a report are repeated. (2) A check of the second search on four known positives of R4 showed that the strict rule refuses the Pygments cause: on the parent without the generated
data the test fails with FileNotFoundError, which is no missing *name*. The rule stays strict. Merges in which one side passes and the other lacks a file that the merge has are listed apart.

## 5.2 Result of the pilot (stopped 2026-12-27 08:10, at a time fixed an hour before)

**No confirmed natural conflict.** The project list with the pinned heads and the counts is `benchmark/realmerges/data/w7-pilot.jsonl`; the rows are in `data/w7/`.

| | First search (from the repair) | Second search (from the merge) |
|---|---|---|
| Examined | 2,645 of 2,901 commits, 20 projects (Pygments 562 of 818) | 257 of 437 merges, 15 projects |
| Not reached | 256 Pygments commits | Pygments, Rich, Alembic, Authlib, sse-starlette; 4 merges of Click, 3 of Werkzeug |
| Without a usable run | 771 commits (29%) | 0; in 20 merges at least one run on the merge ended without a report |
| Runs | 20,075 | 1,321 |
| Time | 6.2 h, 8.5 s per commit | 3.4 h, 47 s per merge (Click about 200 s) |
| Candidates | 5 tests, all refused | 13 merges, all refused |

Times are wall time of each process, with up to four side by side, on a shared machine.

**The 2,277 tests followed in the first search** (from 1,154 commits): 1,039 fail as far back as we looked, 334 begin to fail at an ordinary commit on the first-parent line, 899 end without a conflict after a descent along a second parent, 5 are candidates.
The 5: Tabulate `8abe127c`, three tests after a descent (textual conflict; passes on neither parent), importlib-metadata `f80f79d0`, after a descent (textual conflict), and Click `9c4dfdae` (does not fail again when the test runs alone; the automatic merge passes).
**The 13** (10 Click, 3 Flask) fail only when run with others and pass everywhere alone. They depend on order.

**Yield.** 0 in 9.6 h. If causes turned up at a constant rate, the 95% upper limit would be 3.0 / 9.6 h = 0.31 per hour, just under the mark of one in 3 hours. Even at that limit, 8 causes would need about 26 h.

**Controls.** The Tabulate merge `34dec68b` is found and confirmed when a made-up test is added to its repair, but only after one descent along a second parent. By the letter of the agenda (first parents only) it would be missed.
The second search was tried on four known positives of R4 and confirms none of them: the generated-data cause is refused by the strict rule (missing file, not missing name), the two stale expected outputs vanish with later test files, and Rich `0bfbec1b` has a broken parent.
So the zero says little about conflicts of those kinds. No real case has shown yet that the second search can confirm one.

**Why so many commits are lost.** The environment is that of today's head, and old commits do not start in it: Pygments 221 and wrapt 26 (a hook argument that pytest removed), Flask (its old code needs an old Werkzeug), pluggy 26 (old pluggy under today's pytest),
docker (`websocket`), Authlib 281 (mostly Flask and Django, which it names only in `tox.ini`). These losses depend on age and packages, not on the kind of conflict, but they remove mostly older commits.

**Known gap.** The list "apart, one side lacks a file" is empty, but it is not reliable: a check on Pygments `2d639d54`, where the case is known, also gave nothing, probably because stored runs predate the field.

# 6. W8, conflicts repaired inside the merge commit

Rules: `docs/RESEARCH_AGENDA.md`, W8. Tool: `benchmark/realmerges/w8.py`. The details below were written after stage 1 had run on the 20 pilot projects and before it ran on any other project, and before anything was executed.

## 6.1 Stage 1, how the rules are applied

- **Projects.** The frame of 1.2 in rank order. As in 1.2, a project needs a GitHub repository not seen before, a permissive licence and a pure Python wheel (stage 2 cannot install the others). It needs at least 50 merges with two parents in the whole history of its default
  branch, whatever their date. A clone of commits only decides that; then a full bare clone is made (at most 300 MB and 10 minutes) and deleted afterwards.
  Full clones are used rather than blobless ones, because comparing contents would fetch missing files one merge at a time.
- **Time.** The 3 hours are the *sum* of the times spent on each project, although several run side by side. No new project starts when less than 5.2 GB of disk is free.
- **Automatic merge.** `git merge-tree --write-tree` (Git 2.39.2, default options). A merge without common history is counted apart. A merge made by another tool or an old Git may differ without anybody's hand; this is not visible here.
- **Program file.** `is_source` of 1.3: a `.py` file outside tests, documentation, examples and packaging.
- **Difference.** The syntax trees differ after removing statements that give a literal to a name such as `__version__`. For files that today's Python cannot parse, the tokens without comments and blank lines are compared. A docstring is code by this rule.
- **Marked, not dropped:** only docstrings differ; the recorded tree equals one parent; one parent contains the other.
- **Pilot check.** All 11 known Pygments positives of R4 are found. The 3 of R4's 17 edited merges that are missing differ only in test files.

## 6.2 Stage 2, how the rules are applied (written before any candidate was run; only the controls of 6.4 had run)

Tool: `benchmark/realmerges/w8_run.py`. States: the recorded merge, Git's merge, and both parents, each with the test files of the recorded merge in place of its own, with the lenient imports of 5.1.

- **Packages.** Tried in turn: today's; those uploaded by the day after the merge (`pip --uploaded-prior-to`, wheels only), under the newest of Python 3.9 to 3.12 that was at least 180 days old; and, for merges before 2021-04-03, which are older than any Python here allows, packages of that day with Python 3.9.
  This last step goes beyond the agenda. The first set in which the recorded merge passes at least 20 tests and 90% of those that ran is taken, else the one with most passing tests. The choice looks at the recorded merge only.
- **Confirmed.** The first run finds tests that pass on the recorded merge and *fail* on Git's (a test that names something only the repair added is inapplicable there and does not count). Of each merge the first case of at most 8 test functions is run alone, three times on every state.
  All runs of a state agree; recorded passes, Git's fails, one parent passes, the other passes or is inapplicable.
- **Inapplicable** is the strict rule of 5.1, or a FileNotFoundError about a file that Git's merge has and that parent lacks.
- **Order and limit.** One merge of each project in turn, projects by rank, newest merges first, until 8 machine hours are used. Pygments, whose known cause is shown apart, cannot use up the time this way.
- Merges marked in stage 1 (docstrings only, recorded tree equals a parent) are run like all others.
- *Added with the coordinator before the first run:* where the tree of Git's merge **equals a parent's tree**, nothing can be confirmed, since a test does the same on both. These are counted and not run; the trees are compared, the mark of stage 1 is not trusted.
  After 4 machine hours with fewer than 2 confirmed merges outside Pygments, the open turn is finished and the study ends. Three merges run side by side; the time is their sum.

## 6.3 Stage 1, result (2026-12-27)

All 1,000 names of the frame were examined in 1,209 s of summed time. Used: **320 projects**. Dropped: 294 with fewer than 50 merges, 140 without a pure wheel, 100 whose repository had been seen, 84 without a GitHub repository, 52 by licence, 9 clones over the limit, 1 repository not public.

| | Merges |
|---|---|
| All | 155,146 |
| More than two parents / no common history | 14 / 3 |
| Textual conflict | 11,132 |
| Clean, recorded tree is Git's | 143,344 |
| Clean, differs, but in no program file | 389 |
| Clean, only comments, layout or version differ | 40 |
| **Clean, program code differs** | **224** in 48 projects |

72 of the 224 are Pygments (51 touch the generated first characters). The other **152 are in 47 projects**; 27 of them, in 16 projects, date from 2021-04-03 or later. Of the 152, 9 differ only in docstrings, in 16 the recorded tree equals one parent, and in 31 one parent contains the other.
Without Pygments, a person changed program code in about 1 of 940 clean merges. This is an upper limit for repairs, because many changes are unrelated edits.

## 6.4 Controls of stage 2 (`data/w8/controls.json`)

- Pygments `c9389509` and `2d639d54` (known from R4): confirmed with today's packages; the parent without the generated data is inapplicable by the file rule.
- Tabulate `34dec68b`, a real conflict, made to look as if it had been repaired in the merge (the later repair and one made-up test): confirmed with packages of 2022-06-22 and Python 3.10, 211 of 211 tests passing before.
- Flask `c6e3fc80` (2022-05-31): nothing runs with today's packages; 475 of 475 tests pass with packages of its day. No failure on Git's merge, as expected, because the trees are the same.

**Changes while stage 2 ran** (2026-12-27; both follow from how a project lays out its files, for all merges alike).
(1) After 12 merges: the main failure of each environment is recorded. (2) After 21 merges: a file such as `tests.py` at the top level was not taken for a test file, so a parent did not get the tests of the merge (seen in jsonpatch `30311c16`, whose tests were "not collected" on a parent).
A file from which pytest collected tests and whose name ends in `test.py` or `tests.py` now counts as one. That merge was run again; its first run is kept in `runs-superseded.jsonl` and its time counts.

## 6.5 Stage 2, result (2026-12-27)

All 224 merges were settled in 3.0 of the 8 machine hours, so the 4-hour check never applied.

| | Pygments | the other 47 projects |
|---|---|---|
| Candidates | 72 | 152 |
| Git's merge equals a parent, not run | 1 | 42 |
| Not runnable: no test passes on the recorded merge | 7 | 73 |
| Ran, no test fails on Git's merge only | 9 | 30 |
| Ran, refused | 8 | 5 |
| **Confirmed** | **47** (one known cause) | **2** |

**Two distinct causes from two projects outside Pygments.** The mark of 8 causes from 4 projects is missed. By the rule fixed before, the search for natural cases ends here and no rate is claimed.

**The confirmed cases**

1. **jsonpatch `30311c16`** (2026-10-25; parents `504f40ef`, `e1d055d4`; base `c39058ea`). Test: `tests.py::ApplyPatchTestCase::test_invalid_operation_iterator_is_rejected`. On Git's merge: `AssertionError: InvalidJsonPatch not raised`; passes on both parents.
   *Cause:* one side turns an iterator into a list, the other validates by walking over the same iterator, which is then already empty, so nothing is validated.
   *By hand:* the list is made inside the other side's `try`, and the validation walks over the list.
2. **parsedatetime `968646f1`** (2026-12-25; parents `5f79b54a`, `53b7d7ce`; base `d7ce8f06`). Test: `tests/TestIso8601.py::test_a_range_that_ends_at_2400_ends_after_a_written_date[02:00 - 24:00 december 13 2020-...]`. On Git's merge: December 15 where December 14 is right; passes on both parents.
   *Cause:* each side moves the end of a time range to the next day in its own way, and together they move it by two days.
   *By hand:* the "24:00" step now comes first, so the other step no longer applies.

**Pygments, apart:** 47 merges with the one known cause, generated first characters that are out of date. Two of them also fail a second test of the same data. All 47 are from two days, 2026-12-25 and 26.

**Do the relevant changes fit into the prompt?** Computed at the end with the W5 prompt builder (freeze 1, no request; `data/w8/prompt-fit.jsonl`). In both cases the patches of both sides fit completely. In jsonpatch the changed module is there too; in parsedatetime `parsedatetime/__init__.py` itself is left out, because it is longer than 60,000 characters,
so a model would see only the patches of it. In all 47 Pygments merges a source patch does not fit.

**Refused (13 merges).** In all 13 the test fails on a parent alone. In agate and 6 of the 8 Pygments merges every such test fails on both parents: the merge commit brought new behaviour together with its test. In the other 6 (sympy `46b31f33`, parsedatetime `39a22b4a`, two of yt-dlp, Pygments `32b08091` and `16b88740`)
at least one test passes on one parent and fails on the other, so the fault is one side's own.

**Not runnable (80):** 32 are Python 2 code, in 10 pytest collected nothing (among them mkdocs of 2023, whose files are named `*_tests.py`), and 38 lack a module or do not fit any package set (yaml, cairo, six, Cython's own modules, `setup.cfg` sections that pytest gave up).
**Partly run:** in 7 merges of sympy the suite was cut at 240 s, so tests late in the order never ran; in 13 merges fewer than 90% of the tests that ran, or fewer than 20, passed on the recorded merge (aiohttp, msal, jupyter-client, yt-dlp). "No failing test" is weaker there.

**Equal to a parent (43):** all 32 merges marked in stage 1 as "one parent contains the other" really have the tree of a parent; 11 more have it for other reasons, mostly the same change on both sides. gitpython and gitdb share one commit, which is counted in both but stored once.

**What this says.** 155,146 merges of 320 projects contain 224 that a person changed in program code while merging, 144 of which could be run or were settled by their trees. Outside one episode in Pygments, 2 of them were repairs of a conflict that a test shows. Repairs of semantic conflicts inside merge commits are therefore rare in
the tested part of these projects. The number is no rate of conflicts: most candidates older than 2021 cannot be run, only conflicts that somebody noticed while merging can appear here, and a repair without a test stays unseen.
Both cases are textbook conflicts, in which each side is right by itself, and both are from the last quarter of 2026.

# 7. M1: testing a merge without repeating tests whose inputs did not change

Rules: `docs/RESEARCH_AGENDA.md`, section "M1", written before any measurement. They govern; the mark is not changed. Code: `benchmark/realmerges/m1.py` (analysis, runs, tables) and `m1_probe.py` (pytest plugin). Data: `benchmark/realmerges/data/m1/`. No model, no paid request, nothing wired into the product.

## 7.1 Closest prior work (checked 2026-12-27)

- **Gligoric, Majumdar, Sharma, Eloussi, Marinov, "Regression Test Selection for Distributed Software Histories", CAV 2014.** Exists. It treats commit, merge, rebase, cherry-pick and revert. For a merge, the tests that are selected against *every* parent are run and the others' results are copied from a parent ("Sk"); this is shown to be safe for every merge if the selection used is safe. A cheaper rule is safe for automatic merges only. Read in the author's thesis (chapter 4), where it also reports 10.89 times fewer tests than an existing technique on a linearised history. **Our rule for merges is their Sk; it is not new.**
- **Ekstazi** (Gligoric, Eloussi, Marinov, ISSTA 2015): files as the unit, recorded at run time, Java, 615 revisions of 32 projects, testing time 32% lower on average. The thesis argues that methods as the unit cost more to analyse than they save.
- **HyRTS** (Zhang, ICSE 2018): methods and files mixed, Java, 2,707 revisions of 32 projects, better than files alone.
- **pytest-testmon**: Python, blocks of code with checksums. By its own page it does not follow data files, and the page says nothing on merges.
- What is left for us is a measurement: real Python merges, function against file on the same records, with every carried result compared to a full run.

## 7.2 Method

**A result is carried** from parent A or B if nothing the test used there differs between that parent and Git's merge. If both parents allow it but disagree, the test runs. Passes, failures and skips are all carried. In the merge run pytest collects only files that may hold a test whose result is not carried, and leaves out the carried ones by name; so a test that exists on neither parent runs too.

**What a test used** comes from one recorded run per parent (`sys.monitoring`, an audit hook and pytest's fixture hooks):
functions of the repository that ran in the test, in its fixtures (also shared ones) or while its file was collected; the module code of its file, of the `conftest.py` files above it, of the files of these functions, and of all they import; files opened and directories listed; names imported; other processes.
A module that an earlier test loaded in a way import statements do not show, and work that an earlier test may have left in a cache or a global, count for every later test that can reach it.

**Two grains on the same record.** *File*: any change of a file other than comments and layout counts for every test that depends on it. *Function*: a changed body counts for tests that ran the function. The rest of a module is cut into its names (a signature with decorators and defaults, an assignment, a class head, an import). A name that changed, is new or is gone counts for tests that ran a function which writes this name, and for module code that uses it.
It counts for all dependents of the module if it can act without being named: special methods, unknown decorators, classes with bases or metaclasses from outside, automatic fixtures, unnamed statements, changed order, or a new definition whose evaluation could fail or have an effect.
A function that lists names (`dir`, `__dict__`, `inspect`) is hit by every such change, one with `getattr` on a variable name by those names that are spelled, whole or in parts, in a string or argument the test depends on.

**Everything runs** if pytest's settings or native code differ, if a new file hides an installed module, or if code that runs for the whole session is hit. A test that starts another process always runs. A file that no Python code was seen to open, but which was changed, is looked up by its name in the strings of the program.

**Known holes, not closed:** state changed inside an object through a method we do not recognise as changing it, and read by a later test; methods without underscores that a library calls on a plain object, other than a fixed list; line numbers; environment, time and network; a test that only passes or fails because of the tests before it.

## 7.3 Details fixed before scoring

1. Development uses the seed-0 projects only: pygments, requests-oauthlib, authlib, jinja2, sse-starlette. Pygments is used on its first 14 merges, to save time.
2. Per merge, back to back in one worker: record A, record B, full suite on the merge (truth), then the two arms in an order drawn by the merged tree. At most two workers. The machine load is stored with every row, and the machine is kept from idle sleep during runs (not from a closed lid, see 7.5).
3. **Amendment, recording overhead:** the rules ask for the cost of recording, but not how to get it. A plain run of both parents of all merges would add about half of the total time. It is done for the first 5 merges of each project. For the total over branches and merge, the plain time of the other parents is their recorded time divided by the project's ratio.
4. Time of an arm = the test process on the merge + reading the records + comparison and decision. Parsing the sources is included when it is first needed; parsed files are kept between merges of a project, as a build cache would do.
5. Every difference from the full run is judged by two more full runs. A carried result is **wrong** if it differs from the first full run; if the three full runs disagree among themselves it is counted apart as flaky.
6. **Amendment, a third kind of difference:** a test that *was run* in an arm can come out differently, because the tests before it did not run. The rules name only carried results. These are counted apart ("run, but different") and listed; for "conflicts missed" they count like carried ones.
7. A **conflict** here is a test that fails on the merge, passes on at least one parent and fails on none. It is missed if an arm does not end with a failure for it.
8. A merge is left out if pytest does not finish on a parent or on the merge; such merges are listed.
9. **Amendment, known conflicts:** the tests that show these conflicts exist on no branch. They are put on both parents and on the merge, because otherwise they would always run as new tests and nothing would be checked. For the 32 benchmark cases that is the hidden test, where there is one; for the two W8 merges the test files of the recorded merge, with W8's lenient imports.

## 7.4 Development and freeze (2026-12-27)

68 adversarial cases (`tests/realmerges/test_m1.py`) compare every carried result with a full run on a small project: changed bases, overrides, constants, decorators, defaults, fixtures, conftest files, data files, monkeypatching, modules loaded or values cached by an earlier test, files that hide an import, dynamic names, generated code, child processes and more. They found several real errors before the freeze.
Development runs, 70 merges, 134,307 tests: 61,871 carried results over both arms, none wrong; all 8 conflicts found (all Pygments). Time on the merge: file 85%, function 69% of the full suite (function: authlib 40, jinja2 52, sse-starlette 83, requests-oauthlib 95, pygments 97). So before scoring the mark of 50% looked uncertain.
In Pygments almost nothing is saved: lexers are loaded on demand and cached, so each one is visible to every later test.
After these runs one number was changed, the count up to which calls of a caching function are recorded apart (5,000 to 20,000). sse-starlette and jinja2 were run again with it (sse-starlette carries 80 to 186 instead of 2 to 90 tests per merge, none wrong); the others were not.

**Frozen before the first scored run:** sha256 `m1.py` fb22a9f8acfa2d8b9d2dfb6c5c09350b856676834d4d05b973298ad52ce546b7, `m1_probe.py` f7cb395108ce310835458d8e593a019cdb1e2edc847687c0d4c617564c3e842b.

## 7.5 Event during the scoring: the lid was closed (written 2026-12-27 14:45, before the results were looked at)

- `pmset -g log`: the power supply was removed at 13:33:59 and the machine slept from 13:34:00 to 14:40:19, with ten dark wakes of 45 seconds. Both workers survived. `caffeinate` prevents idle sleep, not sleep from a closed lid.
- The rows carry no clock time. `wall` comes from a clock that stands still during sleep, and merges run without a pause, so the interval of each merge was counted back from the time its file was last written. Counted back to the first row this gives a start at 12:41:02 and 12:41:08; the real one was 12:41:23. So the error is about 20 seconds.
- **Every merge that overlaps 13:34:00 to 14:40:19 is repeated** with the frozen code, by time only: seven of alembic and four of importlib-metadata, the last of them still running when the list was made (`data/m1/repeat.json`). The first rows stay in `score-superseded.jsonl`. No merge was left out by a time limit in this window.
- **Mains and battery:** scoring began on mains and went on with the battery after 13:33:59. The low power mode is off for both. The arms of a merge run back to back, so a slower machine changes both sides of a share. What could still distort: a change of speed inside one merge (heat, other programs), and the fixed order record, full, arms; the two arms change places at random.
- An earlier sleep of the same kind (11:16 to 11:31) fell into a development run that was thrown away. The development runs kept in 7.4 began later.
- **Second event:** the lid was closed again; the machine slept from 15:17:33 to 16:08:42 with short dark wakes, on battery. Main scoring was over (15:02). The repeated rows carry their clock times: only importlib-metadata `650996fb` (15:16:02 to 15:26:13) overlaps. It was repeated once more, the earlier row is in `score-repeated-superseded.jsonl`.
- In the check of known conflicts only outcomes count. No case hit a time limit. In parsedatetime a speed test (`testRepeatedModifierIsFast`) failed in one of three full runs during the dark wakes, was carried as passed, and so appeared as a missed conflict in both arms. A failure of a speed test may come from the sleep, so this case, and only this one, was repeated; the test then passed. The first row is in `conflicts-superseded.jsonl`. No time from this check is reported.
- The repeats ran alone, the main run with two workers. With the first rows of the eleven merges the function arm comes to 60% instead of 58%; no conclusion depends on the repeats.

## 7.6 Result (2026-12-27, scored once; `data/m1/score.jsonl`)

| Mark | Needed | Measured, 15 projects, 283 merges | |
|---|---|---|---|
| Time saved by function-level, analysis included | at least 50% | **41.8%** (interval by project 4 to 73) | **missed** |
| Less time than file-level | at least 20% | 37.3% (5 to 72) | met as a point, not secured by the interval |
| Conflicts missed | 0 | 0 of 4 failing tests (one merge, rich); 0 of 34 known conflicts | met |
| Wrong carried results | at most 1 in 10,000 | 0 of 86,768 (file: 0 of 28,640) | met |

**The mark as a whole is missed.** Time on the merge as a share of the full suite (above 100% = slower than running everything); "recording" is the extra time on a branch:

| Project | merges | full, s | file, % | function, % | median file / function, % | recording | carried file / function, % | wrong | conflicts missed |
|---|---|---|---|---|---|---|---|---|---|
| alembic | 40 | 345 | 104 | 97 | 114 / 114 | +48% | 11 / 19 | 0 / 0 | 0 / 0 of 0 |
| click | 40 | 125 | 107 | 105 | 107 / 106 | +26% | 0 / 4 | 0 / 0 | 0 / 0 of 0 |
| docker | 2 | 3 | 114 | 72 | 115 / 105 | +21% | 0 / 48 | 0 / 0 | 0 / 0 of 0 |
| flask | 1 | 1 | 123 | 123 | 123 / 123 | +26% | 0 / 17 | 0 / 0 | 0 / 0 of 0 |
| identify | 33 | 14 | 114 | 115 | 115 / 116 | +14% | 4 / 5 | 0 / 0 | 0 / 0 of 0 |
| idna | 9 | 32 | 116 | 86 | 114 / 100 | +26% | 18 / 40 | 0 / 0 | 0 / 0 of 0 |
| importlib-metadata | 11 | 240 | 52 | 51 | 58 / 57 | +6% | 0 / 4 | 0 / 0 | 0 / 0 of 0 |
| more-itertools | 40 | 548 | 98 | 9 | 101 / 5 | +8% | 3 / 95 | 0 / 0 | 0 / 0 of 0 |
| oauthlib | 22 | 49 | 72 | 56 | 95 / 56 | +11% | 37 / 62 | 0 / 0 | 0 / 0 of 0 |
| pluggy | 8 of 10 | 4 | 121 | 126 | 116 / 124 | +10% | 0 / 0 | 0 / 0 | 0 / 0 of 0 |
| rich | 40 | 192 | 92 | 85 | 107 / 104 | +19% | 19 / 29 | 0 / 0 | 0 / 0 of 4 |
| tabulate | 28 | 25 | 113 | 110 | 112 / 107 | +9% | 0 / 32 | 0 / 0 | 0 / 0 of 0 |
| werkzeug | 3 | 14 | 109 | 89 | 102 / 93 | +11% | 0 / 37 | 0 / 0 | 0 / 0 of 0 |
| wrapt | 5 | 6 | 128 | 74 | 127 / 67 | +24% | 0 / 72 | 0 / 0 | 0 / 0 of 0 |
| zipp | 1 | 2 | 104 | 65 | 104 / 65 | +1% | 0 / 94 | 0 / 0 | 0 / 0 of 0 |
| all | 283 of 285 | 1600 | 93 | 58 | 108 / 104 | +18% | 10 / 30 | 0 / 0 | 0 / 0 of 4 |

**One defect found after the freeze, in our favour, and not corrected in the table.** importlib-metadata has a checking item of a pytest plugin that belongs to the directory (`.::project`). It ran in every full run, but both arms neither ran nor carried it, in all 11 merges. So its share of about 52% is not a saving. It fails on the parents too, so no conflict was hidden, but a conflict there would have been.

| | file, % | function, % | function less than file, % |
|---|---|---|---|
| as scored | 93 (74 to 104) | 58 (27 to 96) | 37 (5 to 72) |
| importlib-metadata left out | 100 (95 to 106) | 59 (24 to 99) | 41 (6 to 76) |
| importlib-metadata counted as a full run | 100 (96 to 105) | **65** (30 to 99) | 35 (4 to 70) |
| more-itertools left out as well | 101 (92 to 110) | 93 (80 to 101) | 8 (5 to 15) |

The fairest single figure is therefore **a saving of about 35%, and nearly all of it is one project**: more-itertools, a third of the test time, one large module with small independent functions, 548 s down to about 9%.

**Per merge it does not pay.** The median merge takes 104% of the full suite with functions and 108% with files; 116 of 283 merges become faster with functions. Suites here take seconds, so starting pytest, collecting and the analysis (105 s in all, 6.6% of the full time) eat what is saved. Without the analysis the function arm would be at 52%, still over the mark.

**With the branches included** (recording costs 18% more there): file 110%, function 98% of running all three suites plainly; with importlib-metadata counted as full, 112% and 101%. **Over branches and merge together nothing is saved.** In use, recordings might serve several merges; that was not measured.

**Why so little:** 120 of 283 merges carry nothing with functions, 244 with files. In 59 merges code that runs for the whole session (mostly `conftest.py` and what it reaches) differs on a side. Elsewhere a changed import, a new definition whose evaluation is not certain to be harmless, or a widely used module hits everything.

**Differences that are not wrong carried results:** the 11 dropped items above, in each arm, and `rich` `test_brokenpipeerror`, which failed once in the file arm although it had been run, and passes in three full runs.
In two werkzeug merges the function run did not report a regular end, but all its results are there and agree.

**Known conflicts:** all 32 benchmark conflicts (19 held-out, 13 blind) and both W8 merges are found by both arms. These branches are small and the detecting test touches the change of the other side, so this is an easy check. The Pygments cause of W8 is in the development data and was found there (8 of 8 failing tests). Together 35 causes, counted once.

**What the figures do not show**

- Four failing tests in one merge are the only conflicts among the 283 merges, so "none missed" rests on the constructed cases.
- 0 of 86,768 gives an upper bound of about 0.35 in 10,000 only if results were independent. They are not: tests of one project share their fate. The known holes of 7.2 remain.
- Small suites with small projects, one machine, Python 3.12, no parallel tests. Whether long suites save more was not measured, and cannot be concluded from here.
- The load was above 8 at times (median 3.8, highest 9.8, eight cores), and the power changed. The arms of a merge were run back to back, but always after the full run.
- Two of the ten pluggy merges are left out: the project replaces a part of pytest itself, and our plugin does not start on it.

**Decision by the rules:** file-level is not as good, so "adopt the simpler one" does not apply; it saves nothing here. No conflict was missed, but the 50% is not reached and the total does not fall. We would not build it into the product on this evidence. A narrower question is open: whether it pays for suites that take many minutes.

**Time:** the stored rows add up to 4.2 worker hours; with discarded development runs and the tests we estimate 6 to 6.5 of the 8 allowed hours (the discarded runs were not logged).
