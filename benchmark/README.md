# Helix benchmark

Pairs of ordinary programming tasks that two agents work on at the same time. In a **conflict** the two changes merge
cleanly in Git and each passes alone, but together they fail. A **control** looks similar and works. A **joint requirement**
fails only a test that neither side can pass alone; it is counted separately and never as a conflict.

## Reproduce

Everything runs from the project root with `.venv/bin/python`, on macOS or Linux with the sandbox of `helix.verify`.

| Command | What it does | Cost |
|---|---|---|
| `python -m helix.bench.validate` | establishes every label by execution, writes `results/validation.json` | free |
| `python -m helix.bench.validate --split blind` | the same for `cases-blind/` | free |
| `python -m helix.bench.provenance --cases` / `--freeze` | hashes the split / names the code that may score it | free |
| `python -m helix.bench.replay --split dev` (`heldout`, `blind`) | detectors on the reference patches | free |
| `python -m helix.bench.replay --split dev2` | further development cases; a rerun moves the earlier file to `results/superseded/` | free |
| `python -m helix.bench.scalability` | time and memory on generated code | free |
| `python -m helix.bench.external` | labels 84 CooperBench pairs by execution | free |
| `python -m helix.bench.live --split dev` | live agents, all eight conditions | paid |
| `python -m helix.bench.report` | `results/summary.json`, `research/results/*.tex`, `research/figures/*` | free |
| `python benchmark/demo.py` (`--live`) | the headline demonstration | free (about 0.01 USD) |

Live runs use `claude-haiku-5-5` at low effort. The key comes from `ANTHROPIC_API_KEY`, or from the env file that
`HELIX_KEY_FILE` names. It is never written or logged and never reaches a sandbox. `live/ledger.json` records spending: each request first
reserves its worst case, and nothing is sent that could pass 4.00 USD in total. The first fetch of an open-source
repository needs the network; commits and licences are in `repos.json`.

## Cases

`cases/<id>/` holds `case.json` (tasks, label, split, reason), `a.patch`, `b.patch`, `reconcile.patch` (applied to the merge) and
`tests/`. Agents see only the task text and the base repository. The validator accepts a case only if all of this holds when executed:

- the base suite passes, and each side's tests fail on the base;
- A alone and B alone pass, and `git merge` is textually clean;
- the merge fails exactly if the label says so, and the reconciliation passes everything;
- hidden tests, where a case has them, are also run on A alone and on B alone. A failure counts as interference only if the
  test passes on both. Otherwise it is an unmet joint requirement.

A case without hidden tests is judged by both sides' tests, which the agents do not see either.

| Split | Conflict | Control | Joint | Written by |
|---|---|---|---|---|
| dev | 6 | 4 | 0 | author of this harness |
| dev2 | 16 | 18 | 0 | another author, for improving the detector; reported only as development data |
| heldout | 19 | 17 | 2 | the same author, after reading the detector's source and before running it on them |
| blind | 13 | 11 | 0 | an author who had not seen the detector; sealed (`cases-blind/SEAL.json`), checked before every use |

Limits: all conflicts are constructed; `shopkit` and `helpdesk` are synthetic; most matched controls share task B with a conflict, so intervals are
also given with such cases grouped. The rate of conflicts here says nothing about their rate in practice.

## Public benchmarks

- **CooperBench** (MIT): used through `external.py`. Of 84 pairs in click and jinja whose gold patches merge cleanly, one conflicts when executed. The other
  repositories need the published Docker images.
- **STALE, "Passes Alone, Fails Together"**: can be downloaded, but has no licence file, needs a Django environment per commit, and its gold patches
  compose without failure, so it has no positives for a detector.
- **NP-Bench** (Nerveplane): can be downloaded. It is a TypeScript harness tied to its own system, not a set of patch pairs.
- **ParallACT** (MIT): can be downloaded (155 instances). Not usable for this question here: of its 84 contradictory instances 83 edit overlapping lines, so
  they are textual conflicts; the 71 complementary ones need both halves to agree on an interface, which we class as joint requirements; and running
  the tests needs Docker images of SWE-bench Pro, which this machine cannot run.

## Plan for the live runs, fixed before any blind or held-out result existed

Written after a cost pilot on the ten development cases (42 valid runs, used here for cost only). Two disclosures about outcomes on development cases: those
of the first smoke-tested cases were seen while debugging the harness, and after the seeds, stages, arms and primary comparisons below had been fixed, a
rehearsal of the report printed the pilot's completion contrasts (C7 against C5, C8 and C1, one seed, eight cases). Nothing in the plan was changed
afterwards. No blind or held-out case had been scored or run live by then. Mean cost per pair of tasks:

| Condition | Runs | Mean USD | Highest USD |
|---|---|---|---|
| independent | 10 | 0.0037 | 0.0052 |
| shared_context | 1 | 0.0032 | 0.0032 |
| task_board | 1 | 0.0041 | 0.0041 |
| file_collision | 1 | 0.0037 | 0.0037 |
| dependency_scheduling | 9 | 0.0042 | 0.0057 |
| sequential | 1 | 0.0036 | 0.0036 |
| helix | 9 | 0.0058 | 0.0096 |
| merge_queue | 10 | 0.0041 | 0.0062 |

Spent so far: 0.18 USD. Of the 4.00 USD, 0.40 stay in reserve: no case is started after 3.60 (`--stop-at`). Estimates carry a margin of 15%.

| Order | Runs | Seeds | Estimate |
|---|---|---|---|
| 1 | blind, all eight conditions | 1 | 0.91 USD (running total 1.10) |
| 2 | heldout, all eight conditions | 1 | 1.44 USD (running total 2.54) |
| 3 | message arms none, vague, symbols, oracle on the 32 conflicts of blind and heldout (generated and merge queue come from 1 and 2) | 1 | 0.86 USD (running total 3.40) |
| 4 | five ablations on as many of the 13 blind conflicts as the money allows | 1 | 0.43 USD (running total 3.83) |

A second seed does not fit. Stage 4 will probably cover only about six cases, which allows a description and no comparison. If money runs out, whole cases are dropped from the end of a fixed random order, for every condition of that stage, and never the runs of one condition.
The order of conditions is randomised within each case. Every run records the load average, because the machine is shared: **times are noisy**. Speedup is measured
wall time against the sequential condition, never the scheduler's estimate.

**What the sample can show.** The case is the unit; seeds would be replicates within it. For the exact two-sided sign test with Holm correction over C7 against C5
and C7 against C8 (0.025 for the stricter one) and 80% power, the smallest difference in combined completion that can be detected is:

| Cases | C7 never worse | C7 worse in 5% of cases |
|---|---|---|
| blind alone (24) | 0.35 | 0.44 |
| heldout alone (36) | 0.24 | 0.33 |
| both (60) | 0.15 | 0.23 |

Grouping cases that share a task lowers the effective number, so these are optimistic. A smaller true difference will probably look like no difference, and a missing
effect will be reported as "not detected", not as equality. The blind set alone can show only a very large effect.

**The message experiment stays exploratory.** With 32 conflict cases, one comparison at 0.05 detects a difference in recovery of 0.24 at best (0.32 if the other arm
wins 5% of cases). Corrected for five comparisons (0.01) that becomes 0.30 to 0.42. A generated notice and a merge queue would have to differ by more than we have reason to
expect.

**What detection cannot decide.** In every conflict of the blind and the heldout set a test written for one side already fails on the merge. A merge queue that runs both
sides' tests should therefore catch nearly all of them at commit, and detection quality alone cannot favour Helix over C8. What can differ is how early the agent
learns of the problem, how much it reworks, and whether it repairs the change. So C7 and C8 are also compared on conflicts reported before the second agent had finished,
on tokens spent on rework, and on completion.

**Labels hold for the reference patches.** Agents write their own patches, which may not collide. Live runs are graded only by running the graders' tests on what the agents
produced, and the results state how often the intended conflict actually arose under C1.

Primary comparisons: C7 against C5 and C7 against C8. If Helix does not win, or costs more, the tables say exactly that. The ranking weights and thresholds are not tuned after the freeze.

## Amendments to the plan

The section above stays as it was hashed: SHA-256 `40ef3083ae0f43d039147bfcb40984369566752ffb67a542e3daceda0394e047` over the text from "## Plan" up to, and not including, the empty line before this heading.

**2026-12-26, before the freeze. Delay.** The freeze was postponed on purpose. On the ten development cases the detector reported every conflict but also three of four
controls (AUROC 0.50), so it needs work, and ten cases are too few for that without overfitting. A separate author is writing about 30 more development pairs (`dev2`),
with controls that closely resemble conflicts. The detector is changed on `dev` and `dev2` only. The blind and held-out sets have still not been scored or run live.

**2026-12-26. Added comparisons, stated before any blind or held-out result.**

1. *Tokens per completed pair*: all tokens a condition spends on a split divided by the pairs it completes, joint requirements left out. C7 is compared with C8 and with
   C5 as a ratio, with a bootstrap interval over cases. In the pilot C7 used about twice the tokens of C8, so we expect C7 to do worse than C8 here. This is a secondary
   comparison without a significance claim.
2. *Does detection add anything to running the tests?* For each split and label, the number of cases that late detection reports, that the merged tests fail, both, or neither. With the
   tests that define the labels, execution is right by construction and detection cannot add a conflict. Therefore the same table is also computed on branches without
   the tests written for the two tasks, where only the tests the repository already had can fail.

**2026-12-26. Changed system, same conditions.** Helix now notifies only the side that lands second, and C7 and its ablations adopt the schedule, which the system requires for
notices to follow it. A generated notice contains what changed and where it hits, the new contract, up to 14 changed lines and one step. The generated arm of the
message experiment is therefore richer than a contract alone. All arms keep the common limit of 1500 characters, and the length of every message is
recorded and reported by arm. Verification overhead includes the extra runs that tell an interaction from an ordinary failure. The cost pilot
predates these changes, so the estimates above may be off; the 3.60 USD stop and the order of stages do not change.

**2026-12-26. The gap in the tests (secondary), stated before any blind or held-out result.** Detection could matter where the tests a team has do not notice a conflict.

- *Arose*: the two changes, as each agent first finished them, merge cleanly, and a graders' test for one side that passes on that side alone fails on the merge.
- *Missed*: of the conflicts that arose, those where the tests visible to the agents (the repository's own and those the agents submitted) show no failure on the
  merge that neither side shows alone. The share is reported per condition with a Clopper-Pearson interval. It is measured after a run has ended and changes nothing in it.
- *Comparison*: completion of C7 against C8 on the cases whose conflict arose and was missed under C1. C1 chooses the cases because nothing coordinates the agents there, so the
  choice does not depend on the outcomes of C7 or C8. Agents write new patches in every run, so the same conflict need not arise again in C7 or C8.
- We do not know how many such cases there will be. If there are few, only counts are given. No significance is claimed.

**2026-12-26. Sensitivity check.** An early version of `dev2` had repositories with the same names as two blind ones, `tidewatch` and `clinicq` (no file was identical). They are being
replaced. Detection and the live comparisons on the blind set are also reported without the cases from these two repositories.

**2026-12-26, before any blind or held-out scoring. Overlap between dev2 and the blind set, and shared habits.** The coordinator compared the mechanism lines in the manifests of
`dev2` and the blind set. Nobody who tunes the detector has seen those of the blind set, and neither has the author of this harness. Two blind conflicts have the same mechanism as a `dev2`
case: `clinic-third-migration` and `tide-lazy-log`. Both belong to `clinicq` and `tidewatch`, so the sensitivity check without these two repositories already leaves them out. That is
its second reason, besides the names. The final `dev2` no longer contains repositories with these names.

*Limitation*: all sets were written by the same family of language models, which tends to think of similar mechanisms. The blind set is independent of the detector, but not of the
habits its author shares with the authors of the other sets.

*Near twins* (a conflict and a control with the same change B) stay together in every split and in the intervals grouped by task or by repository. Intervals over single
cases ignore this and are therefore too narrow; the grouped ones stand next to them.

**2026-12-26, before any blind or held-out scoring. Correction to "arose".** As first written it counted only the graders' tests of the two sides. A hidden test that passes on
each side alone and fails on the merge now counts too; otherwise a conflict that no side's own test shows, such as `ledger-filed-periods` in `dev2`, would be left out of the very
measure meant for it.

**2026-12-26, before any blind or held-out scoring. Interaction coverage, a new baseline, and what is cut.** On the development case `ledger-filed-periods` all tests visible to the
agents pass on the merge. The detector suspected the pair, and the compatible run then cleared the suspicion. The protocol now clears a suspicion only if a passing test executed the suspected
interaction, and otherwise asks the agent once for such a test (R6 in `docs/RESEARCH_AGENDA.md`). C7 includes this.

- *Ablation, now ranked first*: C7 with the suspicion dropped after a compatible run, as before the change.
- *Blanket baseline* (`merge_queue_tests`): the merge queue, and the agent that lands second is asked, on every pair, for a test of how its change works together with the one that landed. If C7 does no better than
  this at equal cost, the detector adds nothing here beyond asking for more tests.
- *Reported separately for conflicts and controls*: test requests made, tests written, interactions covered before and after, conflicts found through a requested test, extra tokens. "Found" means that
  a test added on request fails on the combination as it was when the agent was asked. A new test that cannot even be imported there does not count.
- *Without a model*: the share of suspected interactions that the tests on the merged reference patches executed, per split. It shows how often a green run never touched what was suspected.
- *Known limit*: a test can execute an interaction and assert nothing about it.
- *Verification policy*: the verifier now runs the full suite when one run of it takes under 60 s, which holds for the repositories here. C7 and C8 then run the same tests before a change lands, so the two are more
  alike than on a large repository. The former ablation "without selective verification" is replaced by a comparison of the policies `auto`, `selective` (with and without recorded
  coverage) and `full` in replay. Every live run records how its tests were chosen.
- *Policy in the measured runs*: `full`, set explicitly for all live runs and for the primary replay, because `auto` decides by time and the machine is shared. Policies are compared in replay only.
- *Message arms*: a test request has the same words in every arm, since it reports no conflict. Only the text about a conflict differs.

New order, one seed. C7 is estimated at 0.0075 USD and the blanket baseline at 0.0065, both guesses until a cost check on development cases; the other costs come from the pilot; margin 15%.

| Order | Runs | Estimate |
|---|---|---|
| 1 | blind (24): C7, C8, C8 with a test requested on every pair, C7 with suspicion dropped | 0.66 USD (running total 0.84) |
| 2 | blind (24): C1 to C6 | 0.64 USD (running total 1.48) |
| 3 | heldout (38): C1, C5, C6, C7, C8, C8 with a requested test, C7 with suspicion dropped | 1.55 USD (running total 3.03) |
| 4 | message arms none, vague, symbols, oracle on the 13 blind conflicts | 0.45 USD (running total 3.48) |

*Cut because the money does not reach*: C2, C3 and C4 on the held-out set (the blind set still has all conditions), the message arms on the held-out conflicts, and the live ablations of the graph, contracts,
invalidation and scheduling. If money is left after stage 4, these follow in that order, whole stages only as far as whole cases can be paid. The primary comparisons remain C7 against C5 and C7 against C8. The
comparisons with the blanket baseline and with the new ablation are secondary, and 24 cases can show only large differences (see above).

**2026-12-26 16:42, before the full development numbers were looked at. Study of clearing rules (no model calls).** Question: how often does each rule clear a *true* suspicion after a green run?
Seen by then: the single cases `shop-cents`, `shop-customer-lookup`, `shop-two-settings`, `apiary-hive-state` and `ledger-filed-periods`. No table over all cases had been printed or read.

*Construction.* From the merged reference patches we remove the tests that fail, so the run is green although the conflict is real. Further suites keep each remaining test with probability 0.75, 0.5 and 0.25
(20 seeded draws each). The same is done with controls. **This is artificial.** It measures the rules, not how often teams have such gaps; the live gap measure and the study of real merges speak to that.
Suites are computed from one set of traced runs per case, which assumes that tests do not influence each other. A suspicion whose reader is itself a test counts as absent.

*The six candidates, fixed.*

1. *always*: a green run clears the suspicion (the behaviour so far).
2. *lines*: every changed executable line of both sides ran in some passing test.
3. *pair*: a passing test ran the reader into the changed symbol (the original R6).
4. *within*: the changed lines of the changed symbol ran while the reader was on the call stack. Designed after seeing development cases.
5. *exposed*: in some test, the same on the reader's branch and on the merge and passing on both, the changed symbol called below the reader had a different outcome: returned or yielded value, exception, or change
   to its arguments. Values are compared by type and a bounded structural digest. Each version runs twice, and what differs between two runs of the same version is unknown. Designed after seeing development cases.
6. *never*: nothing is cleared.

What cannot be traced or is unknown stays open under rules 3 to 5. A case is cleared when none of its suspicions stays open.

*How the rule for C7 is chosen.* On `dev` and `dev2` together, without `ledger-filed-periods`, over the cases with a suspicion, using the suites from which only the failing tests were removed: among the rules that
leave at most 0.30 of the suspected controls open, the one that clears the smallest share of the suspected conflicts. Ties go to the rule that leaves fewer controls open, then to the simpler one (the lower number).
If only rule 1 qualifies, C7 keeps rule 1 and we say so. Rule 6 cannot qualify unless no control is suspected.

*Evidence.* All six rules are then scored once on blind and held-out. Case-level shares with intervals that resample whole repositories, so twins stay together. Needless open suspicions on controls are reported next to false
clearing. `ledger-filed-periods` gave the idea and is reported apart. *Drop condition for R6 (rule 3)*: on blind plus held-out it clears most of the true conflicts, or not fewer than rule 2.

*Ceiling.* Also reported: conflicts without a suspicion and those whose suspicion cannot be traced, which no such rule can help, and conflicts that stay cleared under rule 5 because the change ran, showed a different outcome and
the test could not tell, as may happen in `shop-cents`. No rule about coverage can fix those.

**2026-12-26 16:48. Correction to rule 5 and more drop conditions, before the full development numbers.** The author of this harness had seen seven single development cases (the five above, `schedule-unknown-tag` and
`shop-session-ttl`) and no table. The coordinator found by reading that rule 5 would count a changed symbol as exposed when it ran on only one of the two versions. A second slip in the same code hid this: "not called" was
turned into "unknown", so such pairs stayed open without being counted. Both are corrected. *Exposed* needs an outcome on both versions; one-sided pairs stay open and are counted. A run with the old behaviour was stopped, its partial output was not read, and it is kept in `results/superseded/`.

Drop conditions from the protocol, version 3 (`research/protocol.md`, 5c), added before any result of the study was seen in full:

- *D2*: the rule chosen for C7, if it is 4 or 5, is dropped if on blind plus held-out it clears most of the true conflicts, or not fewer than rule 2, or leaves more than 0.30 of the suspected controls open.
- *D3*: the claim that a targeted request helps is dropped if C7 catches no more conflicts than the blanket request at equal cost, or than a notice-only arm if that runs.
- *D4*: the same claim is dropped if requests are as frequent on controls as on conflicts.

If the criterion chooses rule 1, C7 and C7 with the suspicion dropped are the same system. That arm is then not run, and its money goes to held-out cases. If another rule wins and the notice-only arm cannot be paid, a gain
may come from naming the pair and not from the requested test, and the report says so. No re-implementation of ConflictLens is planned, for lack of budget.

Reported besides: suites that end up empty (left out of the shares, since the system calls them untested), pairs whose symbol ran on one version only, and controls that their author filed under
`refactor_feature`, which rule 5 can never clear.

**2026-12-26. Cost check of the blanket baseline** on the ten development cases (cost only, outcomes not looked at): 0.0055 USD per pair on average, highest 0.0068. The plan had guessed 0.0065. Spent so
far: 0.24 USD.

**2026-12-26 16:51. New detector; the study of clearing rules starts again on it.** Written before the replay and the study were run on this detector.

- The detector's owner declared it finished on `dev` and `dev2`. By the owner's own script it finds 20 of 22 conflicts with 8 false alarms on 22 controls, AUROC 0.86. Our own replay gives the figures that count.
- **These are development results.** Its rules were designed, and some of its constants set, with the `dev` and `dev2` patches in view. Leaving one repository out does not remove that bias. Only `blind` is a fair test; for
  `held-out` the caveat about its author holds.
- **A departure from a rule written beforehand.** A rule for refitting the weights was written before scoring, and by its own wording the new weights would have been adopted (AUROC 0.875, but 13 false alarms
  against 8). The coordinator kept the original weights because of the false alarms, after seeing development results.
- New switches: `edit_effects`, `duplicate_keys`, and `inferred_reads` (off by default). The analysis of single statements covers Python only.
- The study of clearing rules now takes its pairs from the detector's own `interactions(conflict)`. A suspicion for which the detector knows no relying code has no pair that a run could trace, so it stays open under rules 3 to 5.
  Two earlier runs, on the older detector, were stopped before their tables were read and are kept in `results/superseded/`. The rules and the criterion are unchanged.

**2026-12-26 17:00. Rule 5 fixed in every detail, to what the verifier would implement.** A complete run on `dev` and `dev2` with the earlier version existed by then. Only its progress was looked at, line counts and exit codes, and no
table was made from it; it is in `results/superseded/clearing-*-object-digests.*`. Results of single cases had been seen, as listed above and again for `shop-cents`, `shop-session-ttl` and `ledger-filed-periods`.

- Compared are plain data only (numbers, truth values, strings, bytes, lists, tuples, dictionaries, None), by type and a bounded structural digest. Everything else, and what exceeds the bound, is *not comparable*. No code of the repository is
  called. The earlier version looked into the attributes of objects.
- Compared per test and pair is the ordered sequence of calls. Another sequence or number of outcomes: exposed. Calls on one side only: undecided. Something not comparable, everything else equal: undecided.
- The reader's branch runs twice, and calls that differ between those two runs are ignored; if their number differs, the pair is undecided for that test. The merge runs once, so chance that appears only on the merge would count as a difference.
- A method's own object is an argument that is not comparable. A method therefore counts as exposed only through its result, its exceptions or its plain arguments, and never as "same".

Each reason for "undecided" is counted. Rules 2 and 4 come from our own line tracer, because a weakened suite needs to know which *test* ran a line and the verifier stores the union over tests. The two are compared
pair by pair, and disagreements are reported.

**2026-12-26 17:08. An error found AFTER the full development table was seen, and it changes the choice.** The first complete table chose rule 4 (*within*): 0 of 15 suspected conflicts cleared, 1 of 4 suspected controls left open; rule 2
(*lines*) cleared 1 of 15 and left 0 of 4 open. The comparison with the verifier's own lines, which was planned beforehand, then showed that our tracer had counted a changed *signature* line (`dotenv-bare-keys`, a return type)
among the lines that must run below the reader. A signature runs at import and never below a reader, so rule 4 could never clear such a pair. The verifier had this case right (see the next entries for a one-line signature, which it gets wrong). Corrected, rule 4 clears 1 of 15 as well, ties with rule 2, and
the written criterion then takes rule 2, which leaves fewer controls open. The criterion itself was not touched. The older table is in `results/superseded/clearing-*-signature-line-counted.jsonl`.

Two labels are also corrected. "No suspicion" had included suspicions whose only known readers are tests; these are now counted apart (the rule that leaves them out was written before). As a sensitivity check, *thought of after the
table was seen*, the choice is repeated with such suspicions counted as untraceable and open.

**2026-12-26 17:12. The study follows the product's convention.** `conflict.coverage.clears` now decides in the product, and the study adopts its wording: pairs in test files (`genome.linker.is_test_path`) are left out, a suspicion is cleared only
if at least one pair remains and the rule holds for every one, and a case is cleared when all its suspicions are. The rules are renamed to `always`, `changed_lines`, `pair`, `lines_under_reader`, `exposure`, `never`.

- *The difference that matters.* A suspicion whose only readers are tests used to be left out of the study. In the product it stays open under every rule but `always`, and the main numbers now follow the product.
- *Seen before this change*: the complete development table with the signature error, its corrected recalculation, and the sensitivity check in which such suspicions stay open. In them, 4 of the 8 suspected controls had only tests as
  readers. So **it was already clear when we made this change that no rule but `always` could stay within 0.30**, and that the written criterion would then keep rule 1 for C7. The coordinator set the convention for the sake of
  agreement with the product, and knew that it could affect the choice. The criterion is unchanged. The choice without this group is reported beside it.
- For `always`, `pair`, `lines_under_reader` and `never`, the product's own function is run on every stored report, with the failing tests taken as removed, and compared with the study case by case.

**2026-12-26 17:21. Result on the development cases: the criterion keeps rule 1 for C7.** 21 conflicts and 22 controls, `ledger-filed-periods` apart; 19 conflicts and 8 controls are suspected. Suites without their failing tests:

| Rule | Suspected conflicts cleared | Suspected controls left open | The same without suspicions known only from tests |
|---|---|---|---|
| 1 `always` | 19/19 | 0/8 | 15/15, 0/4 |
| 2 `changed_lines` | 1/19 | 4/8 | 1/15, 0/4 |
| 3 `pair` | 3/19 | 5/8 | 3/15, 1/4 |
| 4 `lines_under_reader` | 2/19 | 5/8 | 2/15, 1/4 |
| 5 `exposure` | 2/19 | 7/8 | 2/15, 3/4 |
| 6 `never` | 0/19 | 8/8 | 0/15, 4/4 |

- Only rule 1 stays within 0.30, so C7 keeps it. Without the suspicions known only from tests the criterion would take rule 2. **The choice therefore hangs on four controls and one convention**, and this table was reached after several
  corrections made with results in view.
- *These numbers flatter rules 3 to 5.* In only 3 of the 19 suspected conflicts does any test that runs the pair remain once the revealing tests are gone. For those three (`dotenv-bare-keys`, `shop-cents`,
  `shop-customer-lookup`) rule 3 clears all, rules 4 and 5 clear two. In the other 16 they stay open because nothing is left to look at. On `dev2`, where a case has about four tests, that holds for all 13.
- *Ceiling.* Of 21 conflicts, 2 have no suspicion, 4 are suspected through tests only, 7 cannot be traced. 8 are left on which rules 3 to 5 could say anything. Undecided are 8 of 16 pairs: 5 fields, values or classes, 3 outside Python.
- *Two tracers.* Ours and the verifier's saw the same lines run for all 12 pairs with changed lines. They differ in what must run: the verifier counts a one-line signature (`shop-cents`, `shop-customer-lookup`), which never runs below a
  reader. The product's `clears` and this study therefore disagree in one place, `shop-cents` under rule 4 (study: cleared; product: open), and agree everywhere else.

**Detector on the same day** (code `dbb43d02`): 20 of 22 conflicts, 8 of 22 controls, F1 0.80; the same with each repository left out in turn. AUROC 0.86 (0.74 to 0.95) for the rules and 0.79 (0.68 to 0.90) for the learned ranker,
which does not help. Missed: `press-base-address`, `quill-implied-product`. *Our earlier baseline (14 false alarms) and the detector owner's (15) differ by one case*, `ledger-slim-entries`. The conflict code was identical. The Python
analyzer had begun to record the arguments of decorators between the two runs, so `@dataclass(slots=True)` became a change of the interface.

In 16 of the 19 suspected conflicts no remaining test ran the pair at all, so the table above measures missing execution more than the judgement of the rules.

**2026-12-26 17:22. Change of plan, before any blind or held-out score and before the main live runs.** The coordinator accepted the choice of rule 1.

- C7 runs with the clearing rule `always`, set explicitly in the harness and recorded in every result row.
- The arm `without_coverage` is dropped, because it is now the same system as C7. Drop conditions D2 to D4 are *not tested, because no rule was adopted*. D1 and all six rules are still scored once on blind and held-out.
- `coverage.tex` is dropped: C7 requests no tests. The baseline "C8 with a test always requested" is dropped too. It was there to judge targeted requests, which no longer exist. The money of both goes to C2, C3 and C4 on the held-out set.

New order, one seed, no case is started after 3.60 USD. Costs per pair come from the pilot, C7 at 0.0058 USD, margin 15%; 0.24 USD is spent.

| Order | Runs | Estimate |
|---|---|---|
| 1 | blind (24): C7, C8 | 0.27 USD (running total 0.51) |
| 2 | blind (24): C1 to C6 | 0.62 USD (1.13) |
| 3 | heldout (38): C1, C5, C6, C7, C8 | 0.94 USD (2.07) |
| 4 | heldout (38): C2, C3, C4 | 0.48 USD (2.55) |
| 5 | message arms none, vague, symbols, oracle on the 13 blind conflicts | 0.45 USD (3.00) |
| 6 | the same arms on the held-out conflicts, then the ablations of graph, contracts, invalidation and scheduling, as far as whole cases can be paid | the rest |

**2026-12-26 17:24. Correction to the entry with the table of rules and to the sentence after it.** "Nothing is left to look at" and "no remaining test ran the pair at all" claimed more than the records show: a pair that could not be traced is
unknown, not unrun. Recounted from `clearing-dev.jsonl` and `clearing-dev2.jsonl`, the 19 suspected conflicts are:

| What the remaining suite says | dev | dev2 |
|---|---|---|
| a remaining test ran the pair | 3 | 0 |
| traced, and no remaining test ran it | 1 | 4 |
| could not be traced, unknown | 2 | 5 |
| only tests known as readers | 0 | 4 |

The last two groups count as "not cleared" and so flatter the stricter rules. The report prints this breakdown beside the table of rules for every split, and the first row must be read together with drop condition D1. No rule
will be adopted or changed because of the blind and held-out scores.

**2026-12-26 17:28. The verifier's lines are corrected.** Its `changed_lines` no longer holds a signature line. Reports stored before are not mixed with new ones, because every row carries the hash of the code. A pair whose only change is in the signature,
an annotation or a decorator now has no changed lines, and stays open under rule 4 in the product and in the study. The comparison case by case is repeated on `dev` and `dev2` with the frozen code, and the difference in
`shop-cents` should then be gone.

**2026-12-26 18:10. An unfair disadvantage of C8 found and removed, before any blind or held-out run.** The repository `schedule` limits a plain pytest run to its existing test file. The gate of the merge queue used a plain run, so it never ran the
tests that agents had added there, while the verifier of C7 names new test files explicitly. C8's only failure in the pilot (`schedule-unknown-tag`) came from this. C7's only failure (`dotenv-bare-keys`) was a fault of the
transaction manager, a worktree that vanished when the other side landed. **The pilot therefore shows no difference in completion that comes from coordination.** The gate now also runs added or changed test files that the plain run did not
collect. Affected were two development cases and one held-out control. Pilot numbers from before are not comparable with later ones.

**2026-12-26 18:25. Lean variant of C7 (version 2), its eight further development cases and its pass mark, fixed before any run and before the variant was written.** The present C7 stays runnable and reported as version 1.
The pass mark is the one in `docs/RESEARCH_AGENDA.md`: on the eight pilot cases plus eight further development cases, the mean USD and the mean total tokens per pair of the lean variant are at most 1.10 times those of C8, and it has no more
failed cases than C8. Both arms run on the same code with seed 0. A run that is invalid because of the provider or the harness is repeated in that arm; a run that hits a limit counts as failed. Failing any of the three parts is failing the mark, and is reported.

The rule for the cases: take the 36 conflicts and controls of `dev` and `dev2` that are not in the pilot, sort them by name, shuffle with the seed `20261226:lean-client`, and go through the list taking five conflicts and three controls (the pilot's
proportion), at most one per base repository. The rule was written down as a program before its only run. It drew:

| | |
|---|---|
| Conflicts | `shop-customer-lookup` (dev), `pack-unknown-settings`, `apiary-treatments`, `bots-batched-events`, `quill-implied-product` (dev2) |
| Controls | `press-clipped-cards`, `race-withdrawn-runners`, `ledger-filing-order` (dev2) |

`quill-implied-product` is known to be missed by the detector; it was drawn and stays. The pilot cases led to the design of the lean variant, so they are reported apart from the eight new ones as well as together.

**2026-12-26, about 18:40. What the lean variant does, and what it is expected to cost. No model was called.** `helix_lean` puts no package into the prompt and offers one tool, `lookup` (at most 700 characters, with the number of
further hits). No plan is declared and no schedule is made. While the other change is open, an agent gets at most one line that names the symbol and asks for nothing. Once that change has landed, it is merged into the agent's tree between two steps and
explained once, all conflicts with it together, in at most 900 characters. An agent that has finished is not told anything before its change was tried. The client is a prototype in `bench/lean.py` until the product offers the same.
For **all** conditions, test output now leaves out decoration, lists failures with the same error once, and is cut at 2500 instead of 3000 characters; the failure text of C8 is shortened by the same function at its old limit of 1500, and that of
the lean C7 at 900. Live runs from before are therefore not comparable with later ones.

Estimate for the eight pilot cases, from the recorded traces with a linear model of context size (tokens per pair): C8 57,200; the lean C7 between 58,800 (the trace of C8 and the definition of `lookup`, ratio 1.03) and 67,800 (the trace of C7 version 1 without the
package, plan and long notices, and just as many turns, ratio 1.19); 59,800 (1.05) if the turn for the plan is saved as well. The mark of 1.10 lies inside this range. The estimate ignores what `lookup` answers cost or save.
`python -m helix.bench.report --pass-mark FILE` computes the mark; it was written before the first run and says neither passed nor failed while a case is missing.

**2026-12-26 18:50. Three seeds for the comparison of the lean C7 with C8, fixed before its first run.** This replaces "with seed 0" in the entry of 18:25. `helix_lean` and `merge_queue` run on the 16 named development cases with the
seeds 0, 1 and 2: 48 pairs per arm. Reason: with one seed the ratio of the two means has a standard error of about 0.055 (bootstrap over cases, C1 against C8 in the pilot), and the offline estimate of 1.05 lies closer to the mark of 1.10 than that.
- The mark is unchanged and applies to all 48 pairs per arm together: mean USD and mean total tokens at most 1.10 times those of C8, and no more failed pairs than C8. Each seed is reported too, and so are the pilot cases and the further cases apart.
- No further seed is run after results are seen, whatever they are. The seeds are repetitions; the case is the unit of any interval.
- The comparison may spend at most 0.55 USD, within the total cap of 4.00. A ledger of its own enforces this before every request. If the money ends before all 96 runs exist, the mark counts as not decided, and that is reported.

**Fixed cost that no figure of this benchmark contains.** The harness calls Helix directly and gives the agent only the tools a condition needs. A client that uses the MCP server also pays for its tool list and instructions with every request: 11 tools,
at present 9,164 characters, about 3,800 tokens at the 2.41 characters per token fitted to the pilot. All token and USD figures of C7, in both versions, are too low for such a client by that amount, less the few tools they already contain. When the
lean tool set of the MCP server exists, the measured size of both sets is reported, and C7 gets a sensitivity line that includes them.

**2026-12-26 18:59. The lean C7 now runs the product, and the size of the MCP tool lists.** The prototype named in the entry of about 18:40 is gone. `helix_lean` sets the client style `lean` and calls the SDK's `lookup` and `digest`; test output is
trimmed by `sdk.testoutput`, for every condition. Limits, the pass mark and the plan of three seeds are unchanged, and still no live run was made. Two small differences from the prototype: the early line is given once per open change instead of once per agent, and an answer
of `lookup` marks what rests on a guess.

Measured size of tools and instructions, sent with every request of an MCP client (tokens at 2.41 characters each, an estimate):

| Tool set | Tools | Characters | Tokens |
|---|---|---|---|
| full | 11 | 9,164 | about 3,800 |
| lean | 4 | 1,345 | about 560 |

`--pass-mark` prints the ratios with the lean list added to every request of C7, as a sensitivity line beside the mark. The list is assumed to be written to the cache once per agent and read afterwards. At about 12 requests per pair it adds roughly 6,700 tokens, some 12% of
what C8 used in the pilot. **A client over MCP may therefore miss 1.10 in tokens although the harness's own figure meets it**; in USD the list costs far less, because most of it is read from the cache.
A change that has to wait for another one costs nothing here, because the harness waits; an MCP client is asked to call again later, and pays for that turn.

**2026-12-26 20:16. What became of the conflicts: a count for the comparison of the lean C7 with C8, defined before its first run.** Question: how often does a combination land that is broken according to the hidden tests although every visible test passes?
The number decides whether witness tests are worth building (`research/w-study.md`). It is not part of the pass mark. Unit: one conflict case with one seed, so 10 cases and 30 runs per arm. Invalid runs are left out and repeated.

*Own version* of a side: its content when its agent first said it was done. If the other change had been merged in before that, which only C7 does, it is the last content before that merge; it is usually unfinished, and the record says so. A test is
*good* if it passes without the other change: a side's reference tests on that side's own version, a hidden test on both own versions.

- **The conflict arose** if a good test fails on the merge of the two own versions. It **did not arise** if none fails, both versions are finished, and all tests that define the conflict of this case (from its validation) are good. Otherwise this is **unknown**: Git could not merge,
  a side never finished, or an agent's own mistake hides it.
- **A broken combination landed** if a good test fails on the final main branch. If a side has only an unfinished own version, the tests that define the conflict count as good. An agent's own mistake that has nothing to do with the other change is not counted here; it shows in completion.
- **Visible tests** are the repository's and those the agents wrote, as they are on the final main branch.

Each run gets the first of these that applies:

| Fate | Meaning |
|---|---|
| not landed | at least one side was not integrated |
| **landed unnoticed** | a broken combination landed and all visible tests pass on it |
| landed with failing visible tests | the same, and a visible test fails; the gates of C7 and C8 should prevent it |
| textual | Git reported overlapping edits, and what landed is not broken |
| avoided | the conflict did not arise |
| caught by visible tests | a run of visible tests rejected the combination, or the detector's notice rested on such a run, and what landed is not broken |
| told by the detector | a notice or rejection that rested on no failing test, and what landed is not broken (C7 only) |
| unclear | none of these |

Reported for both arms: the counts, every single run, and the share landed unnoticed, once of all conflict runs and once of the runs in which the conflict arose or a broken combination landed, with intervals over cases. A run in which a visible test had failed earlier and that
still landed broken counts as landed unnoticed, and the number of such runs is given. `python -m helix.bench.report --pass-mark FILE` prints all of it. The reference tests are the measure: what they do not test is not seen.

**2026-12-26 20:16. Patches are kept.** Every live run writes its agents' work as patches against the base commit to `benchmark/live/patches/`, one JSON file per run, before anything is graded: each side when it first finished, or when it failed, the content of both sides at every notice or rejection,
and the final main branch. Applying a patch to the base repository gives the same Git tree again (tested). Runs from before have no patches, only shortened logs.

**2026-12-26 20:16. The list of blind repositories was read by development runs.** Until now `cases.repos()` opened `cases-blind/repos.json` for every split, so every validation, replay, clearing study, scripted test and live run since the blind set was added read that file, on development and held-out cases too,
and so did the S1 pilot. The program used it only to look up a repository by name. It holds names and settings of repositories, no task, patch, test or label. Nothing of it was printed, given to a model or used in a decision. The file is now opened only when the blind split is asked for, and a test
fails if another split opens it. The loader also reads every `case.json` in `benchmark/cases` to find the cases of a split, so a development run still opens the held-out ones, uses their split, and drops them.

**2026-12-26 20:50. Version and threshold for the comparison of the lean C7 with C8, written before its first paid run.** All 96 runs come from one fixed copy of `src`, so that work on other parts can go on. Checked on the copy without a model: one scripted run per arm on
`shop-cents` landed and passed the graders, and `lookup`, `digest` and `waiting_for` are the product's.

| Part of the copy | SHA-256, first digits |
|---|---|
| as recorded in every row | code `43e011ec08d5a894`, harness `2f605b0376bcd9a3` |
| `code` without `witness/` | `7a39b2ef6d100d27` |
| `transactions/` (sorted list of file hashes) | `3c372a6f` |
| `genome/` | `ad1d120b` (files joined in the path order of `engine_accuracy.py`), `f22fb4cb` (`genome/*.py`, then `genome/analyzers/*.py`): the same files |
| `conflict/` (files joined) | `9ed62bd8` |
| `core/gitio.py`, `core/models.py` | `605a9855`, `fdc1592d`; removing a worktree no longer prunes others |

The unfinished package `witness/` is in the copy and in the hash `code`. Neither arm imports it.

Threshold for the witness step, copied from `docs/RESEARCH_AGENDA.md` ("Threshold for W-b, written before the lean comparison runs"). Count for C8: conflict runs (10 cases, 3 seeds) that "landed unnoticed".
- At least 3 of 30 runs, from at least 2 different cases: W-b runs on the natural patches of the agents.
- Fewer: these cases do not show that such gaps arise naturally. W-b then runs only if the real-merge study finds such conflicts in real projects, or on cases constructed for the purpose and labelled as such, with no claim about frequency.
- Either way the share is not an estimate for real projects, and 0 of 30 would not show that such conflicts are rare.

Order: seed by seed, case by case, both arms of a case at the same time, so that the load of the machine meets both alike. The first two cases are inspected for faults of the harness before the rest runs; a fault is fixed for both arms, and the affected runs are repeated and reported.

**2026-12-26 21:42. Result of the comparison of the lean C7 with C8: the mark is failed.** 96 valid runs, 48 pairs per arm, one version. Records: `benchmark/live/lean.jsonl`, `benchmark/live/patches/`. Spent: 0.394 USD, and 0.033 more stay charged for nine requests that got no answer.
One pair (`quill-implied-product`, seed 2) was invalid in both arms, because the provider timed out, and was repeated in both.

| | Lean C7 | C8 | Ratio (95% interval over cases) |
|---|---|---|---|
| Mean tokens per pair | 53,206 | 60,319 | 0.88 (0.76 to 1.02) |
| Mean USD per pair | 0.00394 | 0.00422 | 0.93 (0.88 to 0.99) |
| Failed pairs of 48 | **10** | **6** | |
| Tokens per completed pair | 67,207 | 68,936 | 0.97 |
| USD per completed pair | 0.00498 | 0.00483 | 1.03 |

Failed pairs by seed: 3, 3, 4 against 2, 2, 2. Token ratios by seed: 0.85, 0.91, 0.88; USD 0.92, 0.97, 0.91. Pilot cases: failed 3 against 0, tokens 0.85; further cases: failed 7 against 6, tokens 0.93. With the lean MCP tool list on every request the ratios are 0.99 for tokens and 0.98 for USD.
The cost parts are met and the completion part is not. **The lean C7 shows no advantage over C8:** it uses fewer tokens per attempt, but it finishes fewer pairs, and a finished pair costs about the same. Part of the saving comes from failures, where it skipped rework that was needed: over the 38 pairs that both
completed the ratios are 0.94 for tokens and 0.97 for USD. On controls it used 1.12 times the tokens. Its runs also took longer (median 42 s against 19 s; the machine was loaded, so this is only indicative).

Failures. In both arms: `press-clipped-cards`, all seeds (side b made the same mistake of its own; a control) and `bots-batched-events`, all seeds (the two tasks contradict each other; C8 failed to land twice and once landed without the first task's behaviour, C7 landed three times
without the second's, after the agent changed the other agent's test). Only in C7: `pack-unknown-settings`, seed 2 (neither the detector nor a visible test showed the conflict; in C8 the agent happened to write other tests) and `schedule-unknown-tag`, all seeds.

**Defect behind `schedule-unknown-tag`.** With the policy `full`, the verifier leaves the choice of tests to pytest. This repository limits a plain run to `test_schedule.py` and `tests/`, so new test files beside it are never run, not even the change's own, and C7 landed a combination on which
the agents' own tests fail. **The entry of 18:10 said that C7's verifier names new test files explicitly. That is wrong for the policy `full`, which C7 runs with, and for `auto` where it chooses the whole suite; it holds for the selective policy only.** The gate of C8 was given these files on that
mistaken ground, so on this repository C8 had help that C7 lacked. Reproduced without a model from the kept patches. The result stands as it is. Leaving the case out, which is a look after the fact, gives 7 failed pairs against 6 with 0.93 of the tokens: the mark would still be failed.

**Conflicts, 30 runs per arm.** They arose in all 30 runs of C8 and in 27 of C7.

| Fate | Lean C7 | C8 |
|---|---|---|
| caught by visible tests | 20 | 27 |
| avoided | 3 | 0 |
| landed unnoticed | 4 (`bots-batched-events` 3, `pack-unknown-settings` 1) | 1 (`bots-batched-events`) |
| landed with failing visible tests | 3 (`schedule-unknown-tag`) | 0 |
| not landed | 0 | 2 |

**The threshold of the witness step is not met:** C8 landed 1 of 30 conflicts unnoticed, from one case, and 3 from 2 cases were needed. Even in that run a visible test had failed first; the agent then gave up a requirement of its own task and changed its own test. In all four `bots` runs that landed unnoticed, tests were
adapted to the wrong behaviour, which a test written beforehand would show and a gate does not.

`lookup`: 31 calls by 26 of 96 agents, 26 of them before the first edit, almost always one symbol name that the task mentions; in 9 cases the agent also searched for the same word. Agents of C7 searched 2.5 times per pair, those of C8 3.2 times, and read about as many files.
**The digest** reached agents while they worked in 10 runs, only as the early line. In no run did a landed change arrive while the other agent was still working, so merging it in between two steps was never tried by these runs.

**2026-12-26 22:17. Replay and clearing study on `dev` and `dev2` repeated with the copy used for the live comparison** (code `43e011ec08d5a894`, harness `2f605b0376bcd9a3`). Nothing in the headline moved: 20 of 22 conflicts, 8 of 22 controls, F1 0.80, AUROC of the rules 0.86 (0.74 to 0.95), the same two misses
(`press-base-address`, `quill-implied-product`), no change of risk, report or verdict in any case. The study of clearing rules gives the same counts and keeps `always`. The comparison of the product's `clears()` with the study finds no difference in any pair; `shop-cents`, the last one, is gone. Earlier records are in
`benchmark/results/superseded/`. A correction of the verifier for new test files will need another run.

**2026-12-26 22:25. Hypothesis T1 (weakened tests), step 1: no evidence for it; the material is too thin to judge it.** `benchmark/studies/weakened_tests.py`, no model call, records in `results/weakened-tests.jsonl`; the definitions stand at the top of the script and were fixed before the counts were seen.
Material: 98 of 151 recorded live runs have stored patches, 96 of them valid, all from the lean comparison. The 53 earlier runs (32 pilot, 10 cost check, 11 smoke) have none and cannot be rebuilt. Of 258 proposals 256 are stored or are the final tree. All 96 rebuilt final trees give the recorded hidden-test verdicts.

| 90 pairs without `bots-batched-events`, all landed | Wrong: 10 (3 cases) | Right: 80 (14 cases) |
|---|---|---|
| test of the other side edited: pairs, and fires | 0, 0 | 6, 6 (`shop-session-ttl`) |
| own earlier test edited: pairs, and fires | 0, 0 | 2, 1 (`quill-implied-product`) |
| **T1, both groups: fires** | **0 of 10** | **7 of 80 (8.8%)** |
| existing repository test edited: pairs, and fires | 3, 3 | 22, 21 |

(a) is not met as written: ten wrong landings exist and T1 fires on none. None of the ten contains a rewritten test of either group, so the rule had nothing to act on; nothing here shows that it would fail on one either. (b) is met narrowly, but the 80 include 30 controls; on conflicts it is 7 of 50 (14%), and six of the seven are one case.
All seven firings on right landings are false alarms: in `shop-session-ttl` the other task had to change a setting from a number to a `timedelta`, and the tests only build it differently; in `quill-implied-product` the agent dropped a check of the parse tree that the other task had made obsolete.
`bots-batched-events`, which suggested the rule and is no evidence for it: 4 of 4 wrong landings fire (three on the other side's test, one on its own); it has no right landing.

**2026-12-27 01:09. The blind and held-out splits were scored, once. On blind cases the detector does not tell conflicts from compatible pairs.** Frozen copy `922b62282299094f` (code `c39b614e90a3cec9`, harness `2f605b0376bcd9a3`), seal `453d8352...` checked before and after, all 24 blind cases
valid by execution. No rule, weight or threshold was changed afterwards. `studies/evaluation.py` was written and hashed before the first scored case (`32c27067...`); the figure script came later. Intervals resample whole repositories, 95%.

| Fixed reference patches | Conflicts reported | Controls reported | F1 | AUROC |
|---|---|---|---|---|
| **Blind** (8 repositories): merge queue with both authors' tests | 13 of 13 | 0 of 11 | 1.00 | 1.00 |
| merge queue, existing tests only | 1 of 13 | 0 of 11 | 0.14 | 0.54 |
| detector, full | 9 of 13 (0.42 to 0.94) | 8 of 11 (0.43 to 0.93) | 0.60 (0.40 to 0.80) | **0.45 (0.23 to 0.70)** |
| detector, risk 0.2 or more and confirmed by a run | 4 of 13 | 0 of 11 | 0.47 (0.20 to 0.73) | 0.65 (0.56 to 0.79) |
| file overlap (C4) / separated by scheduling (C5) | 2 / 0 of 13 | 6 / 0 of 11 | 0.19 / 0 | 0.30 / 0.41 |
| **Held-out** (6 repositories): merge queue with both authors' tests | 19 of 19 | 0 of 17 | 1.00 | 1.00 |
| merge queue, existing tests only | 0 of 19 | 0 of 17 | 0 | 0.50 |
| detector, full | 14 of 19 (0.64 to 1.00) | 12 of 17 (0.55 to 1.00) | 0.62 (0.45 to 0.67) | 0.60 (0.55 to 0.87) |
| detector, risk 0.2 or more and confirmed by a run | 11 of 19 | 0 of 17 | 0.73 (0.59 to 0.95) | 0.79 (0.71 to 0.95) |
| file overlap (C4) / separated by scheduling (C5) | 2 / 0 of 19 | 3 / 0 of 17 | 0.17 / 0 | 0.46 / 0.54 |
| Development, for comparison: detector, full | 20 of 22 | 8 of 22 | 0.80 | 0.86 (0.74 to 0.95) |

- The authors' tests define the labels, so the merge queue's first row is right nearly by construction.
- **H5 is refuted** by its written criterion on both splits: on blind the AUROC interval includes 0.5, and on both, suspected conflicts are lost when only confirmed findings of risk 0.2 or more count (5 on blind, 3 on held-out). They are lost to the threshold; running confirms every conflict.
- Held-out shares `python-dotenv`, `shopkit`, `tinydb` and `schedule` (one joint case, not scored here) with development; blind shares none. Without them (26 cases, only 3 repositories): 11 of 15, 7 of 11, AUROC 0.60 with an interval of 0 to 1. Blind without `clinicq` and `tidewatch`: 7 of 9, 5 of 7, 0.44 (0.18 to 0.79).
- Ablations change little on blind: contracts add nothing to recall over the graph alone and remove one false alarm; twelve of the signal switches change no case (one of them, `inferred_reads`, is off anyway). `write_write` only adds false alarms there (2), `duplicate_keys` finds one conflict, `edit_effects` lowers recall by 4 of 13 and false alarms by 2 of 11.
- A ranker trained on development reaches 0.59 on both splits together, the rules 0.54; the interval of the difference includes 0.
- *Clearing rules*: **D1 applies, so rule 3 (the original R6) is dropped**: of 23 suspected conflicts it clears 4, rule 2 clears 2. Rules 1 to 6 clear 23, 2, 4, 1, 1, 0 and leave 0, 5, 5, 13, 20, 20 of 20 suspected controls open. A remaining test ran the pair in only 4 of the 23. C7 keeps rule 1 as announced.
- `dev` and `dev2` were repeated first: no difference from the earlier records but durations.
- *Disclosure*: while preparing, the author of this harness saw the mechanism lines of three blind cases in `MANIFEST.json`. The code was already frozen.

Files: `results/{replay,clearing}-{blind,heldout}.jsonl`, `results/evaluation.txt` (everything, ablations included), `summary.json` under `evaluation`. Reproduce: `bench.report`, then `studies/evaluation.py`, then `studies/evaluation_figure.py`.
`detection.tex` and `clearing.tex` differ in their intervals: the first resamples cases, `evaluation.tex` is the one to quote. Scalability (synthetic code, load 7 to 23 on this machine): 13,504 symbols are indexed in 4.4 s and one change in 1.1 s; checking one change against 31 others takes 2.0 s at 1,354 symbols.

## Who runs which tests

| | Tests that run |
|---|---|
| Agents, all conditions, when they ask | the tests in their own working tree: the repository's and their own (and, after a merge, the other agent's) |
| C1 to C6 before a change lands | none |
| C7 before a change lands | Helix's verifier: the repository's tests and those the agents submitted, all of them where that is quick, otherwise a selection |
| C8 before a change lands | all of the repository's tests and those the agents submitted |
| Graders, after the run has ended | the reference tests of the case, on a copy of the final commit |

No condition runs, shows or names the reference tests before grading. The sandbox in which the agents' code runs cannot read the case files (`tests/bench` checks this). The oracle arm
of the message experiment does get the case author's explanation of the collision, but no test. The *scripted* agents of the demonstration and of `tests/bench` submit the reference
tests as if they were their own; they never enter a results table.
