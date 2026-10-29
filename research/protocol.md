# Evaluation protocol

Version 3, 2026-12-26, amended the same day after the development result of the clearing study (section 5c, "Amendment"; section 10). When version 3 was written there were development replays, a cost pilot and a cost check on development cases, and single development cases had been examined for the clearing rules (section 5c). No blind or held-out case had been scored or run live. The run plan, stages and costs are in [../benchmark/README.md](../benchmark/README.md) ("Plan" and "Amendments"); if the two documents disagree, the README holds. Definitions come from
[formal-model.md](formal-model.md). Every change is listed in section 10.

The seven conditions, the five ablations and the required metrics are **fixed by the project specification**. The merge queue (C8), the message experiment (E1) and the interaction-coverage studies (R6, section 5c) are additions.

## 1. Questions and hypotheses

| | Hypothesis | Tier | Refuted if |
|---|---|---|---|
| **H1** (primary) | Helix (C7) has higher combined completion than dependency-aware scheduling without contracts (C5) | live | the paired interval includes 0 |
| **H2** (primary) | C7 has higher combined completion than a merge queue (C8) | live | the paired interval includes 0 |
| H3 | C7 has a lower integration regression rate than independent worktrees (C1) | live | the paired interval includes 0 |
| H4 | C7 finishes sooner than sequential work (C6) without lower combined completion | live | the interval for speedup includes 1, or completion is lower |
| H5 | Detection ranks conflicting pairs above compatible ones, and confirmation by execution lowers false alarms without losing a conflict | replay | the AUROC interval includes 0.5, or the false-alarm interval includes 0, or a conflict is lost |
| R6 (secondary) | A rule that asks what the tests executed or observed clears fewer true suspicions than a green run or changed-line coverage, without leaving most controls open (section 5c) | replay only | D1 in section 5c. **On development data no such rule met the criterion, and none was adopted** |
| E1 (exploratory) | Generated notices recover more cases than a vague warning (section 5b) | live | not a confirmatory test |

**H2 is the hardest and the most informative.** C7 runs combined tests before committing and C1 to C5 do not, so C7 may beat them only because it tests. C8 has the same kind of gate without semantic
analysis; the difference between C7 and C8 is what the semantics add. H3 is close to a sanity check for the same reason.

## 2. Two tiers, never pooled

- **Replay.** The case's reference patches stand in for agents. This is deterministic and cheap. It measures detection, unnecessary invalidations and verification cost. Patches are fixed, so nothing can adapt:
  C1, C2 and C3 are **identical** in replay, and completion, rework, tokens and speedup are undefined. Replay reports only C4, C5, C7 and C8, and only what they flag.
- **Live.** Language-model agents do the tasks. The project budget is 4 USD. It allows one seed, and not every condition on every split (see the README). Live results are
  **exploratory** unless the sample in section 7 is reached. If the money runs out, drop whole cases from every condition in a fixed random order, and never drop a single condition's runs.

## 3. Cases

The unit is a **case**: a base commit, two tasks, reference patches, tests for each side, hidden tests where needed, and a reconciliation. Counts as given in the benchmark README:

| Split | Conflict | Control | Joint | Use |
|---|---|---|---|---|
| dev | 6 | 4 | 0 | development |
| dev2 | 16 | 18 | 0 | development |
| heldout | 19 | 17 | 2 | scored once |
| blind | 13 | 11 | 0 | scored once; its author had not seen the detector |

**All conflicts were constructed by us.** Joint requirements are reported separately and never as conflicts.

A case is accepted only if execution shows that the base suite passes, each side's tests fail on the base, each side passes alone, the merge is textually clean, the merge fails exactly when the label
is `conflict`, and the reconciliation passes everything (`bench/validate.py`).

Hidden tests are also run on A alone and on B alone. A failure on the merge counts as interference (Conf_T) only if the test passes on both; otherwise it is an unmet joint requirement (Joint_T).

**Split discipline.** Weights, thresholds, prompts and the clearing rule are chosen on `dev` and `dev2`. `heldout` and `blind` are scored once, after the code and this file are frozen, and the commit or content hash is recorded. Whoever tunes the detector should not
have written the held-out cases; if that is not possible, say so.

## 4. Conditions

All conditions get the same tasks, base commits, model, tools, retry limit and token budget. The same graders' tests judge the final trunk, after the condition has finished.

| | Condition | What agents and the coordinator do | Combined tests before commit |
|---|---|---|---|
| C1 | Independent agents in Git worktrees | No contact. Branches are merged with `git merge` in order of completion | no |
| C2 | Shared repository context | As C1, plus the same generated context package on the base commit. It says nothing about the other task | no |
| C3 | Shared task board | As C1, plus a board where agents post and read tasks, claims and free-text notes. Nothing is enforced or analysed | no |
| C4 | File-level collision detection | As C1, plus a warning when both transactions touch the same file; the later one continues after the earlier one has landed | no |
| C5 | Dependency-aware scheduling without semantic contracts | The dependency graph orders or separates tasks. No contracts, assumptions, notices or semantic validation | no |
| C6 | Sequential execution | One agent after another, each on the updated trunk | the second agent sees the first one's code and tests |
| C7 | Complete Helix protocol | Context, transactions, contracts, invalidation, scheduling, verification and commit gate | yes |
| **C8** (extra) | Merge queue | As C1, but each branch is tested merged with the current trunk; the failing output goes back to its author | yes |

Rules that keep the comparison fair:

- In every condition an agent may run any test it likes in its own worktree.
- A textual merge conflict goes back to the later author in every condition, with the same number of retries.
- C2 must not mention the concurrent task, or it becomes C3. C3 must not add analysis, or it becomes C7.
- C5 uses the same graph and scheduler as C7. State which detector signals feed its risk score, with `assumptions` off.
- C1 to C5 and C8 are our implementations of an idea. Do not label them with the name of a published system.
- C6 is a strong baseline: in ParallACT a plain hand-off recovered much of the gap at similar token cost.

## 5. Ablations

Each removes one part of C7 and keeps the rest.

| Ablation | What replaces it | Switch in the code | What it can show |
|---|---|---|---|
| Semantic graphs | file-level overlap decides reads, conflicts and test selection | none seen; needs a file-only mode | value of symbols over files |
| Versioned contracts | contracts are neither published nor sent; declared assumptions are ignored | `DetectorConfig.without("assumptions")`, plus no contract publication | value of explicit interfaces |
| Context invalidation | no notice after another commit; problems surface at propose or commit | none seen; needs a switch for forward validation | value of *early* notice |
| Scheduling | all tasks start at once | `policy="optimistic"` | value of ordering |
| Selective verification | the full suite always runs | `VerifyConfig(always_full=True)` | time saved, and regressions missed by selection |

The first four are read against C7 in the live tier. Semantic graphs and selective verification can also be read in replay. The commit gate stays on in all of them, so **ablations should mostly change cost, rework and timing, and regressions less**. Switching off single detector signals
is a secondary replay analysis; name the affected cases and do not rank the signals.

**Status in version 3.** A sixth ablation, *interaction coverage* (`without_coverage`), was planned and is dropped: it is now the same system as C7 (section 5c). The live runs of the graph, contracts, invalidation and scheduling ablations run last, as far as money allows. Selective verification is compared in replay only,
through the policies `auto`, `selective` and `full`. An ablation that did not run is reported as "not run".

## 5b. Exploratory experiment E1: does the content of a notice matter?

This is direction R5 in [novelty-check.md](novelty-check.md). C7 is run with only the message changed: *none*, *vague* ("a concurrent change may affect your work"), *symbols only*, *generated* (what the system sends) and *oracle* (a full description of the other
change), all at one token budget. The oracle is an upper bound. The outcome is recovery: the share of conflict cases that succeed.

The planned live runs cover the arms *none*, *vague*, *symbols* and *oracle* on the 13 blind conflicts, and on the held-out conflicts if money is left; *generated* comes from C7. C7 requests no tests. Report every run, compute no p-value, and make no claim beyond "worth testing further" or "no sign of an effect". The scheduler's constant `AVOIDED = 0.5` presumes a positive answer and
should be revisited in the light of E1.

## 5c. Interaction coverage (R6)

Definitions: [formal-model.md](formal-model.md), section 10. Prior work: [novelty-check.md](novelty-check.md), R6. A suspected pair is **exercised** (a passing test on the merge ran the reader into the changed symbol), **open** (the trace shows that none did) or **undecided** (the trace cannot tell). *Exercised* never means "compatible".

**Not evidence.** The development case `ledger-filed-periods` inspired R6. It is left out of every R6 total and shown apart.

**The first definition failed on development data.** R6 began as "a passing test exercised the pair, so the suspicion may be cleared". That rule cleared 3 of the 3 true conflicts that could be traced, the inspiring case among them: the tests ran both functions and never triggered the changed behaviour. The rule stays in the comparison as rule 3.
Rules 4 and 5 were designed **after** this was seen. Development results for them are therefore not evidence; only the blind and held-out scores are.

### Study A: which rule clears true conflicts? (no agents)

*Construction.* The reference patches are merged and every test that fails on the merge is removed, so the remaining suite is green although the conflict is real. Further suites keep each remaining test with probability 0.75, 0.5 and 0.25 (20 seeded draws each). Controls are treated alike. Code: `helix.bench.clearing`.

| | Rule | Clears a suspicion when | Origin |
|---|---|---|---|
| 1 | always | the suite is green | behaviour before R6 |
| 2 | lines | every changed executable line of both sides ran in some passing test | known baseline |
| 3 | pair | a passing test exercised the pair | original R6; failed on development data |
| 4 | within | the changed lines of the changed symbol ran while the reader was on the call stack | after seeing development cases |
| 5 | exposed | in some test, identical on the reader's branch and on the merge and passing on both, the changed symbol called below the reader had a different outcome (value returned or yielded, exception, change to its arguments) | after seeing development cases |
| 6 | never | never | bound |

What cannot be traced stays open under rules 3 to 5. A case is cleared when none of its suspicions stays open. The code names the rules `always`, `changed_lines`, `pair`, `lines_under_reader`, `exposure` and `never`. Rule 5 needs an outcome on both versions; a call on one side only is undecided.

*Choice of the rule for C7*, written before the full development table was looked at. On `dev` and `dev2` together, over cases with a suspicion and with only the failing tests removed: among the rules that leave at most 0.30 of the suspected controls open, take the one that clears the smallest share of suspected conflicts.
Ties go to the rule that leaves fewer controls open, then to the lower number. If only rule 1 qualifies, C7 keeps rule 1 and the report says so.

*Evidence.* The rules are then frozen, and **all six** are scored once on `blind` and `heldout`. The table shows all six, whichever was chosen.

*Measures*, per split:

- **False clearing**: share of suspected conflicts that a rule clears.
- **Needless open suspicions**: share of suspected controls that it does not clear. The two are always shown together, because rule 6 never clears falsely and is useless.
- **Ceiling**: conflicts without a suspicion, conflicts whose suspicion cannot be traced, and conflicts that rule 5 still clears because the test saw the change and passed anyway. No coverage rule helps with these.

Draws are averaged within a case first. Intervals resample whole repositories. The main figure removes only the failing tests; the thinner suites show sensitivity.

*What it cannot show.*

- Rules 1 and 6 have 100% and 0% false clearing **by construction**.
- Rules 4 and 5 can clear only what rule 3 clears, up to the exceptions in the formal model. Fewer false clearings than rule 3 are therefore expected; **the cost on controls is the real question**.
- **Rule 5 cannot clear a change that preserves behaviour.** A harmless refactoring never shows a different outcome, so its suspicion stays open however good the tests are. Report controls of this kind separately.
- **The construction favours rules 3 to 5.** The tests that reveal a conflict are removed, and they are also the tests most likely to exercise and expose it.
- The gaps in the suites are artificial and say nothing about how often teams have them. At low probabilities a suite can be empty; the real system calls that untested and not green, so the number of empty suites is reported.

### Amendment, 2026-12-26: no coverage-based rule is adopted

**Development data, not a result.** The criterion above was applied to `dev` and `dev2` (21 conflicts and 22 controls without `ledger-filed-periods`; 19 and 8 of them suspected). Source: benchmark README, entry of 17:21.

| Rule | Suspected conflicts cleared | Suspected controls left open | The same without suspicions known only from tests |
|---|---|---|---|
| 1 always | 19/19 | 0/8 | 15/15, 0/4 |
| 2 lines | 1/19 | 4/8 | 1/15, 0/4 |
| 3 pair | 3/19 | 5/8 | 3/15, 1/4 |
| 4 within | 2/19 | 5/8 | 2/15, 1/4 |
| 5 exposed | 2/19 | 7/8 | 2/15, 3/4 |
| 6 never | 0/19 | 8/8 | 0/15, 4/4 |

Only rule 1 leaves at most 0.30 of the suspected controls open, so C7 keeps it. **It is the rule that clears every one of these true conflicts.** The criterion chose it for its cost on controls, not because it is safe.

**The choice is fragile.**

- **It hangs on four controls.** Four of the eight suspected controls have only tests as readers. By the product's convention such a suspicion stays open under every rule except rule 1. Without them the same criterion takes rule 2.
- **It hangs on one convention, fixed with its effect known.** The study first left such suspicions out. It was then aligned with the product, when the benchmark's author already knew that only rule 1 could stay within 0.30, and the coordinator knew that the choice could be affected.
- **It changed under correction.** The first complete table chose rule 4. An error in counting signature lines was then found, by a check planned beforehand, and the corrected table chose rule 2. The criterion itself was never changed.

**The table says little about the judgement of rules 3 to 5.** In only 3 of the 19 suspected conflicts was a remaining test seen to run the pair. In those three, rule 3 clears all and rules 4 and 5 clear two. The other 16 stay open for different reasons, counted from the stored records:

| Reason | Conflicts |
|---|---|
| traced, and no remaining test ran the pair | 5 |
| the pair could not be traced, so nothing is known about its execution | 7 |
| only tests are known as readers, so there is no pair to trace | 4 |

The README and the caption of `clearing.tex` say that in all 16 no remaining test ran the pair. That is shown for five.

**What follows**

- C7 runs with rule 1. A cleared suspicion is not evidence of compatibility, and one that no test exercised must be shown as "cleared, not exercised".
- Requests for tests are not built.
- Study A continues: **all six rules are still scored once on `blind` and `heldout`**, with the convention above, and the choice without test-only suspicions is reported beside it. No rule will be adopted or changed from those scores.

### Study B: live (withdrawn before it ran)

Study B was to compare C7 with C7 without the rule (`without_coverage`), C8 with a test requested on every pair (`merge_queue_tests`) and, if affordable, a notice that names the pair. With rule 1 in C7, the first arm is the same system as C7. The other two existed to judge targeted requests, which are not built. All three are dropped, and their money goes to C2, C3 and C4 on the held-out set.
C7 against C8 remains a primary comparison. It says nothing about R6.

### Drop conditions, fixed before any blind or held-out score

| | Dropped | If | Status |
|---|---|---|---|
| D1 | rule 3, the original R6 | on blind plus held-out it clears most of the true conflicts, or not fewer than rule 2 | **applies: 4 cleared against 2 of 23; dropped** |
| D2 | the rule chosen for C7, if it is 4 or 5 | the same test as D1; or it leaves more than 0.30 of the suspected controls open | not tested, because no rule was adopted |
| D3 | the claim that a targeted request helps | C7 catches no more conflicts than the blanket request at equal cost, or than the notice-only arm if that runs | not tested, because no rule was adopted |
| D4 | the same claim | requests are as frequent on controls as on conflicts | not tested, because no rule was adopted |

D1 is the README's condition. D2 applies it to the chosen rule and is added here, together with D3 and D4. The author of this file had not opened any results of the clearing study when writing them, although a first development file (`clearing-dev.jsonl`) had just been written. The conditions use point estimates, because the sample is small, with intervals beside them. If too few conflicts can be judged, the result is **undecided** and not support. Passing D1 supports rule 3 on constructed cases only. It would not reverse the choice for C7. Because the denominator of D1 includes conflicts that cannot be traced, passing it must be reported together with the number of conflicts in which a remaining test ran the pair.

## 6. Metrics

Let *N* be the scored cases, *C* the conflict cases and *K* the controls. For one condition, *final trunk* is the trunk when the condition has finished.

**Required metrics**

| Metric | Definition |
|---|---|
| Combined completion | share of N whose final trunk contains both changes and passes the base suite, both sides' graders' tests and the hidden tests |
| Detection recall | share of C for which the condition reported a conflict between the two tasks before both had landed |
| Detection precision | cases in C reported / all cases reported. State the ratio of C to K, because ours is artificial. Undefined, and shown as such, if nothing was reported |
| Integration regression rate | share of N whose final trunk has a failure in Conf_T, counted on the same tests in every condition; also given over C alone. Unmet joint requirements (Joint_T) are a separate column |
| Unnecessary invalidations | an invalidation is a state change to `needs_revision` or `deferred`, or a notice that asks for action. It is unnecessary if the work **as it stood**, merged with the trunk that triggered it, passes all graders' tests. Report the share of all invalidations, and the number per transaction |
| Rework | tokens spent, and lines added or removed, after a transaction was first proposed, as a share of its totals |
| Tokens | input, output and cached tokens, and USD, summed over all attempts of both agents, failures included |
| Wall-clock time | from the start of the first agent to the last commit or the final failure |
| Parallel speedup | time(C6) / time(condition) for the same case; geometric mean over cases. Report it next to combined completion, for all cases and for those that both conditions completed. A fast failure is not a speedup |
| Verification overhead | time in verification / wall-clock time, and CPU seconds of all verification runs, including base, solo, combined, rerun and reversal |
| Scalability | time and peak memory of indexing, detection and planning against the number of symbols and of open transactions; median and range over at least 5 repetitions; synthetic load is labelled |

C1, C2, C3 and C6 report no conflicts, so detection metrics do not apply to them. C4, C5 and C8 are scored by what they flag: a shared file, a pair that is separated because of risk, a failed combined run.

**Additional metrics**

| Metric | Definition |
|---|---|
| False-alarm rate | share of K reported, separately for *suspected*, *detected* and *verified* |
| AUROC, average precision | ranking of cases by their maximum risk (replay) |
| Time to detection | stage of the first report: declared, in progress, proposed, commit |
| Untested approvals | commits whose `evidence` is `untested` |

An unnecessary invalidation is judged by tests, so an invalidation may count as unnecessary only because no test covers the problem.

An abstention (`unverified`) is its own outcome. It is neither a detection nor a pass. Report how many there are.

## 7. Analysis

**Pairing.** Every condition runs every case, and differences are taken within a case. With several seeds, average within the case first. Runs are not independent samples.

**Intervals.** 95% percentile bootstrap over cases, 10,000 resamples, fixed seed, resampling whole cases and keeping conditions paired. Cases from one repository are related, so repeat with repositories as clusters. With only
five clusters that interval is unreliable and is given only as a sensitivity check. For a single proportion use Clopper-Pearson, because a bootstrap of 0/n or n/n has zero width.

**Tests.** Exact McNemar (two-sided sign test on discordant cases) for paired binary outcomes, and Wilcoxon signed-rank for time and cost. Holm correction over the two primary comparisons, H1 and H2. Everything else, E1 included, is descriptive.

**What this sample can show.** With *d* discordant cases, all in one direction, the exact two-sided p-value is 2 · 0.5^d. It is 0.0625 for d = 5 and 0.031 for d = 6. The blind set has 13 conflicts and the held-out set 19, so conflict cases alone can reach 0.05 only if nearly all discordant cases favour one side. The smallest detectable differences are in the README: 0.35 in combined completion on the 24 blind cases
and 0.24 on the 36 held-out ones, at best. A missing effect is reported as "not detected".

**Order of work.** Freeze the code; run dev; freeze thresholds and the clearing rule; score the blind and held-out sets once; generate tables from the raw records.

## 8. Failures and exclusions

| Event | Treatment |
|---|---|
| Agent gives up, exceeds its budget or time, or produces no patch | **failure** of that condition |
| Textual merge conflict | returned to the later author; a **failure** if still unresolved at the retry limit |
| Provider or network error before any output | retry up to twice, then exclude the case from **every** condition |
| Sandbox or harness error | fix and rerun every condition on that case; log it |
| Flaky grading test (outcome changes over three runs of the unchanged base or reconciliation) | remove the test before scoring; if that is not possible, exclude the case |
| `unverified` | counted as its own outcome |

Report for each condition: planned, run, excluded by reason, and failed. Also report a sensitivity analysis that counts every exclusion as a failure of the condition that caused it. Discard agent edits to grading tests. Run the **same** combined test set in all
conditions, since Xia et al. show that different sets create false interference.

## 9. Threats to validity

**Construct.** Conflicts are defined by tests, and tests are weak oracles. Hidden tests written by the case author encode that author's view of correct integration. Risk is an uncalibrated score.

**Internal.** The same project wrote the detector and the cases, so the cases may suit the detector. Our baselines are re-implementations and may be weaker than the originals. The grader is independent of `helix.verify`, which removes one route
by which the system could grade itself. Model behaviour changes between dates and providers; record model identifiers and dates.

**External.** Small Python libraries, two tasks at a time, constructed conflicts. **The rate of conflicts in this benchmark says nothing about their rate in practice**: STALE found 1 interfering run in 834 on mined pairs and 97% on
constructed ones. The public repositories may be in model training data.

**Conclusion.** The sample is small, five repositories contribute all cases, and many metrics are reported. Confidence intervals will be wide, and an interval that includes zero does not show that there is no effect.

## 10. Output files and changes

The paper reads these files if they exist, and otherwise prints "pending". They must be generated by a script from raw records.

| File in `research/results/` | Content |
|---|---|
| `dataset.tex` | cases by split, label and category; exclusions |
| `detection.tex` | H5: precision, recall, false alarms, AUROC |
| `execution.tex` | detection against combined-test outcomes, two-by-two per split, with and without the tests written for the two tasks |
| `conditions.tex` | C1 to C8: combined completion, integration regression rate, unnecessary invalidations, rework |
| `cost.tex` | C1 to C8: tokens, wall-clock time, speedup, verification overhead |
| `messages.tex` | E1, marked exploratory |
| `ablations.tex` | the ablations that ran, and which did not |
| `clearing.tex` | R6, Study A: all six rules on conflicts and controls, by split; development splits labelled as such |
| `scalability.tex` | time against repository size and number of transactions |

**Changes.** Entry of 2026-12-27, after the blind and held-out splits were scored once:

- **H5 is refuted on both splits.** Rule 3 is dropped under D1. Outcomes with intervals: [hypotheses.md](hypotheses.md).
- **H1 to H4 are untested.** The paid comparison on blind and held-out cases was given up after the free replay, so `conditions.tex`, `cost.tex`, `messages.tex` and `ablations.tex` will not exist, and the paper no longer asks for them. The replay ablations are in `benchmark/results/evaluation.txt`.
- `evaluation.tex` was added by the harness and is the table to quote, because it resamples repositories; `detection.tex` resamples cases.
- Both splits are used up. A changed detector needs new cases.

Entry of 2026-12-26, late evening, before any blind or held-out score. All hypotheses tried since version 3, with criteria, amendments and outcomes, are in [hypotheses.md](hypotheses.md); the agenda governs.

- **C7 is now the lean client** (version 2). On development cases it failed its mark against C8: 10 against 6 failed pairs of 48. Version 1 stays in the report. H1 to H5 and the primary comparisons are unchanged, but **H2 is no longer expected to hold.**
- The verifier now runs new test files outside the configured test directories. The queue had them in that comparison and C7 did not. The comparison was not repeated.
- Dropped or failed on development data: I2, I3, T1, the static filter W. The threshold for a live study of witnesses (W-b) was not met.
- New studies with their own rules in the agenda: W4 (witness check on the blind and held-out cases) and W5 (witnesses in real merges). W4 opens the sealed cases together with the main evaluation, once.
- *Two things are called E1.* Here it is the message experiment (section 5b). In the agenda it is the study of links from recorded test runs.
- Section 9 understates one threat: about a dozen ideas were tried on the same 44 development cases.

Entry of 2026-12-26, after the S1 pilot on development cases, before any blind or held-out score:

- **Negative result: S1, both authors as the oracle for their combination, is dropped.** Record: [s1-pilot.md](s1-pilot.md); the pass mark was fixed before the runs. Balanced accuracy 0.70 (95% interval 0.60 to 0.80) on 19 suspected conflicts and 22 controls, against 0.95 for one judge that sees both patches and
  0.95 for a test writer in the style of ConflictLens; at least 0.10 *above* the better one was required. False alarms on controls 12 of 22 (0.55); at most 0.20 was allowed. **Both parts fail.**
- Reason: an author who does not know of the other change cannot judge it. It takes the other's intended change for a fault.
- The first part could not have been met by any method with baselines at 0.95. This flaw in the pass mark does not alter the decision, because the second part fails on its own.
- `ledger-filed-periods` and two unsuspected conflicts are reported apart, as fixed beforehand. The pilot cost 0.31 USD, which counts towards the total cap.
- S1 was never a condition of this protocol. H1 to H5, C1 to C8 and the primary comparisons are unchanged. The paper must mention S1 among the variants that were tried.

Amendment to version 3 (2026-12-26, after the development result of the clearing study, before any blind or held-out score):

- **No coverage-based clearing rule is adopted**, and requests for tests are not built. The written criterion kept "always clear". Section 5c states how fragile that choice is.
- Study B is withdrawn and `coverage.tex` removed. D2 to D4 are not tested. Study A and D1 remain.
- H1 to H5 and the primary comparisons are unchanged.

Version 3 (2026-12-26, before any blind or held-out score):

- Added section 5c. **It records a failure.** The original R6 rule (clear a suspicion once a passing test has executed the pair) cleared the case that inspired it and the other true conflicts that could be traced, 3 of 3. We had adopted it from a single example and had argued that execution is not enough without testing it. Six rules are now compared,
  two of them designed after this failure, and the final choice follows a criterion written before the full development table was looked at.
- Case counts, statements about sample size, message arms and the status of the ablations now follow the benchmark README.
- H1 to H5 and the two primary comparisons are unchanged.

Version 2 (2026-12-26, before any comparison was run): version 1 had proposed its own seven conditions because the specified ones had not reached the author. They were replaced by the specified conditions, ablations and metrics.
The merge queue moved from a proposed condition to the extra baseline C8. The message experiment moved from a main hypothesis to the exploratory E1.
