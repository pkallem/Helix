# I3: do conflict predictions save test time in a merge queue?

Direction I3 in [../docs/RESEARCH_AGENDA.md](../docs/RESEARCH_AGENDA.md). An engineering measurement, not a novelty claim. **Part 1 is the design, written on
2026-12-26 at 18:44, before any policy was run on any stream.** By then only this was known: each change passes alone, and which pairs conflict textually.
Later changes are in section 1.9 with their reason. Results are in part 2.

# 1. Design

## 1.1 Pass mark (copied, not changed)

At 16 changes, at least 25% less test time than the best baseline, with no more bad changes on the trunk. The share of conflicts at which the advantage ends must also be shown.

## 1.2 Data

Development cases only (`dev` in `benchmark/split.json`, and `cases-dev2`): 13 repositories. The program opens no other case. Results here are **not an evaluation**, because the
detector was developed with these cases in view.

- **Change**: one side of a case, with its own tests. Cases that share a change B form a *family*: B, an A that conflicts by label (*rival*), an A that does not (*twin*).
- **Generated changes**: 16 per repository, from seed 20261226, labelled `generated`. Each adds one new module and one new test file. Every second one also calls a public
  function of the repository drawn at random, so that it depends on code that others may change. None modifies an existing file.
- **Stream** of n = 4, 8 or 16 changes: up to n/4 families, each with B and, by the toss of a coin, its rival or its twin; then generated changes up to n. Random order. 30 streams
  per repository and n. All changes are waiting when the queue starts.
- **Textual conflicts**: a change that does not merge with an earlier one of its stream goes back to its author before the queue starts and a generated change takes its place. This is the same for all systems, costs nothing, and is counted.

## 1.3 Truth

The complete suite runs on the merged tree of every set of changes that a system asks for with one runner, once per tree, in the project's sandbox. Labels are not used. A set *fails* if a visible test fails.
The hidden tests of a case also run when both its sides are present, but no system sees them; they only count bad changes on the trunk.
All pairs of every repository are run as well. From singles and pairs follows a **rule**: a set fails exactly the tests that one of its failing pairs fails. It is compared with every larger tree that was run. The number of
differences is reported. Only the secondary analyses (degraded detector, naming of partners) may use the rule in place of a run.

## 1.4 Systems

Every system knows the same: order of arrival, results of finished builds, and (scope below) what coverage says. A policy is a function from results to the next build.

| Name | Rule |
|---|---|
| serial | one change at a time on the trunk |
| batch | 2, 4, 8 or 16 at once. After a failure: *halves* (recursive), *prefix* (binary search for the first failing prefix; a passing prefix lands), or *probe* (the search repeats only the failed tests, then the rest is tested as a batch) |
| adaptive | as batch, starts at 4 or 16, doubles after a success, halves after a failure |
| speculative | any of the above with spare runners that build ahead under a constant chance of passing (0.5, 0.7, 0.9, 0.98), in the style of SubmitQueue. With one runner it is the same as without |
| RG-group | suspected pairs go to different batches; the batch size minimises the expected number of builds; failures are searched where they are most likely. Chance of conflict per class of risk, estimated on the *other* repositories |
| **RG-first** | batch of 16. The build starts with the tests that both changes of a suspected pair can affect. If they fail, the pair is confirmed by running those tests on it alone, the later change is rejected, and only then is the rest of the suite paid for. If they pass, the rest runs on the same tree, so a false alarm costs no test time. Suspected means risk of at least 0.15, the detector's own limit; nothing is tuned |
| coverage-first | RG-first **without the detector**: the first tests are those that any two changes can affect |
| oracle | knows all outcomes; rejects without a run and lands the rest in one build |

**Scope of a build**, for every system: *full* (whole suite), *select* (the verifier's selection: recorded coverage, static links, touched test files; everything if a data file changes) and *reuse* (of the selected tests,
those that at least two changes can affect; the others ran with the same content when their author tested the change alone. Build systems with a content cache do this).

## 1.5 Comparison

- **Primary**: RG-first/select, one runner, n = 16, mean test time over all streams, against the **best** serial, batch or adaptive configuration of scopes *full* and *select*. The best is chosen on the same streams, which favours the baseline.
- **Must be shown next to it**: the same within scope *reuse*; coverage-first, which says whether the *detector* contributes or only the order of tests; the oracle.
- The pass mark counts as met only if the saving is at least 25% and no more bad changes land. If coverage-first does as well as RG-first, the gain is not credited to conflict prediction, whatever the pass mark says.

## 1.6 Measures

- **Test time** in *suite durations*: a build costs (tests run) / (tests in that tree), so a full build costs 1. Every test counts alike. All of this is **simulated time**. Multiplied by a declared suite of 1, 10 or 30 minutes, plus
  the detector's analysis (processor time measured cold: base, every change, all pairs), it gives minutes. The headline uses 10 minutes. The real suites take about a second.
- Executions (builds with at least one test), including those stopped early.
- Time to land all good changes, and mean time to land, with 1, 4 and unlimited runners (64, building ahead down to a probability of 0.01).
- Time until the pair is named: rejection plus a search for the partner on a runner of its own (suspected partners first for RG, else binary search). It is not part of the test time and is reported apart.
- Bad changes on the trunk: landings after which the full suite newly fails; hidden tests apart. Good changes wrongly rejected: a rejected change that passes on the final trunk.
- 95% intervals: bootstrap over repositories (13 clusters, so they are rough). Baseline fixed.

## 1.7 Share of conflicts

Streams are grouped by the number of truly conflicting pairs and by the share of changes that belong to one. The best baseline is chosen again in each group. Beyond the shares that real cases reach, a **planted** model is used
(400 tests; each change affects 5% of them and one test of its own; planted pairs), labelled synthetic.

## 1.8 Degraded detector

On the same streams the detector's answer is replaced by a random one: a truly conflicting pair is flagged with probability *recall*, any other pair with probability *false alarm*. Recall 0 to 1, false alarms 0 to 0.5, five draws per stream. This curve, not the
result with the tuned detector, says what accuracy the pass mark needs.

## 1.9 Changes after the design

Both made before any policy was run on a stream.

1. **Analysis time counts child processes.** A trial on one repository showed that the detector starts a Git process for each piece of source it reads (about 26 per pair, one second per pair on this loaded machine). Processor time therefore includes
   child processes. It is measured for the detector as built (25 random pairs per repository) and, for all pairs, with those reads kept in memory, which gives the same answers. The headline uses the detector as built.
2. **Selection of other changes' tests by generated changes is not computed**: these add only files that nothing else imports, so the selection cannot include them.
3. **Several runners: 10 streams per repository** instead of 30, and batches only of 4 and 16 with a chance of passing of 0.9, because simulating 64 runners is slow. Decided after a dry run on three repositories that was stopped before its tables were read.
4. **Two exploratory systems, added after a second dry run** on the first three repositories (whose pairs were partly collected) had shown that RG-first saved little there, because the tests that a suspected pair shares were most of these small suites. *RG-new* starts with those of the
   shared tests that one of the two suspected changes brought itself. *coverage-new* is the same without the detector: new tests that another change can affect run first. The primary system stays RG-first/select. A gain of RG-new is a hypothesis, not a result.
5. **RG-new and coverage-new wait before they reject**, added after the first complete simulation at 16 changes had shown 8 wrongly rejected changes for RG-first (0 to 2 for the baselines): a change was sent back because of a partner that was itself rejected later. In these two systems a confirmed
   pair is named at once, but the later change is rejected only when its partner has landed, and returns to the queue if the partner is rejected. RG-first is left as designed.

# 2. Results (2026-12-26)

**The pass mark is not met.** RG-first saves 8.7% [-2.5, 19.7] of the test time of the best baseline at 16 changes with a 10-minute suite, against the 25% required. No system lands more bad changes than another.

Test times are simulated, in suite durations; outcomes come from executed suites. Numbers: `benchmark/results/queue-summary.json` (`python -m helix.bench.queue report`).

## 2.1 What was run

- Snapshot of `src` without `bench/queue.py`: hash `5d533e62…783d5cd` (sha256 of the sorted sha256 list).
- 16,307 different trees, each with its complete suite. Every tree that a system asked for with one runner was run, at 4, 8 and 16 changes. No requested set failed to merge.
- The rule (1.3) gave the right verdict for all 13,118 trees of more than two changes, 3,717 of which fail. In 404 the set of failing tests differed: a third change hid or added a failure. The several-runner and degraded-detector analyses use the rule where a tree was not run, and a random
  sample of those trees was run too, with no wrong verdict.
- 390 streams of 16; 224 contain a conflict; 77% of the changes in them are generated. 73 changes were sent back for textual conflicts.
- 35 of 2,896 pairs conflict, more than the labels say, because sides of different cases also conflict. The detector flags 33 of the 35 and 101 of the 2,861 others (3.5%; 36% of the 150 compatible pairs of two real changes).

## 2.2 Sixteen changes, one runner, 10-minute suite

| System | Executions | Test time | Saving [95%] | Wrongly rejected | First pair named after |
|---|---|---|---|---|---|
| **Best baseline**: batch of 16, *probe*, full | 4.47 | 1.956 | | 2 | 1.69 |
| Serial, full suite | 16 | 16 | | | |
| **RG-first/select (primary)** | 3.51 | 1.634 | **8.7% [-2.5, 19.7]** | 8 | 0.95 |
| RG-group, best variant (*probe*, select) | 3.11 | 1.799 | 0.2% [-8.5, 8.6] | 8 | 1.22 |
| coverage-first/select (no detector) | 4.44 | 2.041 | -4.4% [-18.2, 12.8] | 2 | 1.64 |
| *RG-new/select (exploratory)* | 3.75 | 1.381 | *21.6% [8.0, 34.1]* | 0 | 0.54 |
| *coverage-new/select (exploratory, no detector)* | 4.86 | 1.793 | *8.3% [-0.1, 19.6]* | 3 | 1.28 |
| Oracle/select | 1.00 | 0.940 | 52% | 0 | 0 |

- Bad changes on the trunk: no visible failure for any system. In 3 streams a conflict that only a hidden test shows (`ledger-filed-periods`) landed, under every system alike.
- Scope *reuse* (cached results): best baseline 1.874; RG-first 13.6% [-1.7, 26.7]; RG-new 27.7% [7.9, 43.7]; coverage-new 13.8% [4.5, 22.8].
- The savings include the detector's analysis: 91 s of processor time for 16 changes, nearly all of it Git processes. With source text kept in memory it is 4 s, and the savings become 16.1% (RG-first) and 29.0% [16.0, 40.4] (RG-new).
- At 4 and 8 changes RG-first saves 12% and 12%.
- Every rejection was matched to a partner that really conflicts (checked for the best baseline, RG-first and RG-new; the search uses the rule, the pairs were run).

| Declared suite | RG-first, as built | RG-first, reads cached | RG-new, as built | RG-new, reads cached |
|---|---|---|---|---|
| 1 s (about the real suites) | 47 times slower | 2.9 times slower | 47 times slower | 2.8 times slower |
| 1 min | -61% | 13% | -48% | 26% |
| 10 min | 9% | 16% | 22% | 29% |
| 30 min | 14% | 16% | 27% | 29% |

A fixed cost of a tenth of a suite per build changes little (RG-first 11.1%, RG-new 20.6%).

## 2.3 Several runners (10 streams per repository, analysis of 10-minute suite included in the comparison)

| Runners | Quickest baseline | All landed after | RG-first | RG-new | Test time: baseline / RG-first / RG-new |
|---|---|---|---|---|---|
| 1 | batch of 16, probe | 1.94 | 1.60 | 1.36 | 1.94 / 1.60 / 1.37 |
| 4 | batch of 4, probe, building ahead | 1.36 | 1.37 | 1.15 | 3.45 / 1.93 / 1.71 |
| 64 | serial, building ahead (0.98) | **0.97** | 1.29 | 1.08 | 14.98 / 4.37 / 3.62 |

With analysis added, RG-first lands later than the quickest baseline at 4 runners (12%) and at 64 (49%). With many runners, plain speculation is quickest, at about four times the test time. RG saves machines there, not waiting.

## 2.4 Where the advantage ends

| Streams of 16 that contain a conflict | 0% | 1% | 5% | 10% | 20% | 30% | 50% | 100% |
|---|---|---|---|---|---|---|---|---|
| RG-first, as built | -16% | -15% | -10% | -6% | 1% | 4% | 8% | 13% |
| RG-first, reads cached | -1% | 0% | 3% | 7% | 11% | 13% | 15% | 19% |
| RG-new, as built | -16% | -14% | -8% | -2% | 7% | 12% | 20% | 30% |
| RG-new, reads cached | -1% | 1% | 6% | 11% | 18% | 22% | 27% | 35% |
| coverage-new | 0% | 1% | 3% | 5% | 8% | 8% | 8% | 9% |

- **Without a conflict nothing can be saved**: one batch lands everything. The detector then only costs its analysis. As built, break-even lies near 20% of streams with a conflict for RG-first and between 10% and 20% for RG-new.
- Our streams have conflicts in 57% of cases by construction. Conflicts in real merges appear to be far rarer (see `realmerges.md` for the sources), and there the advantage is about zero.
- By number of conflicting pairs, RG-first saves 13.5%, 3.6%, 24%, 14%, 2% and 33% at 1, 2, 3, 4, 5 and 8 pairs. Above 2 pairs these are 35 streams from few repositories.

## 2.5 Accuracy needed (random detector on the same streams)

Saving in test time **without** analysis. As built, analysis takes another 7.8 points at 10 minutes; with cached reads 0.3.

| | Recall | No false alarms | 2% | 5% | 10% | 25% | 50% |
|---|---|---|---|---|---|---|---|
| RG-first | 0.50 | 12% | 12% | 11% | 10% | 5% | -1% |
| | 0.75 | 18% | 18% | 17% | 15% | 11% | 5% |
| | 0.90 | 21% | 21% | 20% | 19% | 13% | 7% |
| | **1.00** | **24%** | 23% | 22% | 20% | 16% | 10% |
| RG-new (exploratory) | 0.50 | 18% | 19% | 18% | 17% | 14% | 9% |
| | 0.75 | 30% | 28% | 29% | 26% | 21% | 15% |
| | 0.90 | 35% | 35% | 33% | 31% | 26% | 19% |
| | 1.00 | 39% | 38% | 36% | 34% | 28% | 22% |

- **RG-first cannot meet the pass mark with any detector**, not even a perfect one. The policy is the limit.
- RG-new would need recall of about 0.75 with at most 10% false alarms *per pair* if analysis is nearly free, and about 0.9 with at most 5% as the detector is built now.
- With recall 0, RG-first is 8% *worse* than the best baseline before any analysis.

## 2.6 Does the detector matter, or only the order of tests?

- On these small suites, yes. RG-new uses 23% [11, 33] less test time than the same policy without a detector (14% [1, 26] with analysis as built). New tests are most of a suite of 20 to 50 tests here, and suspicion narrows them down.
- **On a large suite probably not.** In the planted model (400 tests, synthetic), coverage-new saves 26 to 33% at every share of conflicts above zero. RG-new with recall 0.8 and 10% false alarms saves 4 to 28%, and only a perfect detector does better than coverage-new. When new tests are 1% of the suite, running all
  that another change can affect costs almost nothing. By construction, planted failures appear in a new test; among the real conflicts 34 of 35 do.

## 2.7 Threats

- **Flattering data.** The detector was developed on these cases. RG-new was designed after partial results on these same streams, so its numbers are hypotheses.
- **Small, synthetic projects.** 10 of 13 repositories are synthetic; most trees have 20 to 50 tests. Selection saves little there, which weakens the selection baselines and makes *full* the best scope. 77% of the changes are generated and harmless. `apiary`, with 3.7 conflicting pairs per stream, contributes much of the saving.
- **Time is modelled.** Every test counts alike and declared durations are assumptions. On the real one-second suites Helix is far slower than testing everything.
- All changes wait from the start; there is no arrival process. There are no flaky tests, which would hurt every system that relies on failed tests.
- Selection is composed from per-change results (coverage of the base and of each change alone), not recomputed for each tree. It never let a failure through.
- The best baseline is chosen on the same streams, in its favour. Thirteen clusters give rough intervals.

## 2.8 Recommendation

**Do not build risk-based scheduling (RG-first, RG-group) into the scheduler.** Change the direction instead:

1. Batch everything, locate culprits by repeating only failed tests, and run **new tests that another change can affect first**. This needs coverage, which the verifier already has, and no detector.
2. Use the detector to name the pair, where it is cheap and right: with RG-new the first pair is named after 0.54 suite durations instead of 1.69.
3. Keep source text in memory in the detector. It starts about 26 Git processes per pair; caching cuts analysis for 16 changes from 91 s to 4 s with the same answers. This is worth doing whatever happens to I3.
4. Claim a saving only after a test of RG-new against coverage-new, fixed in advance, on unseen repositories with large suites and realistic rates of conflict. Until then I3 stays what the literature check called it: a small measurement, not a contribution.
