# S1 pilot: both authors as the oracle for their combination

Design note, written 2026-12-26 18:20 **before any model call of this pilot**. The question and the pass mark come from
`docs/RESEARCH_AGENDA.md` and are not changed here. Code: `src/helix/bench/intent.py`.

## Pass mark (copied, not mine to change)

S1 goes on only if its balanced accuracy on conflicts against controls is at least 0.10 above the better of the baselines A and B, **and** its
false alarms on controls are no more than 0.20. Otherwise S1 is dropped.

## Data

- 44 development cases: the 10 named `dev` in `benchmark/split.json`, opened by name, and the 34 of `benchmark/cases-dev2`. No held-out or blind
  case is opened. Merged programs come from the reference patches.
- **All** test files are removed from what any model sees and from the programs the probes run on, not only the revealing tests. Removing only
  those would itself be a trace. Also hidden: case name, label, explanation, category, twin.
- Pair: from the detector in the snapshot. For a suspicion known only through tests, the changed symbol is given and the reader is called "not known"
  (4 conflicts, 4 controls). For the 16 cases without a suspicion (2 conflicts, 14 controls) I took the pair by hand from the patches, in
  the same wording, so the wording does not give the label away.
- **Primary set**: the 19 suspected conflicts and all 22 controls. `ledger-filed-periods` and the unsuspected conflicts `press-base-address` and
  `quill-implied-product` are reported apart. Also reported: suspected cases only; with the two unsuspected conflicts; without the debug cases.
- All controls are used, not only the 8 suspected ones, because 8 controls could not show whether false alarms stay under 0.20. In a real system the
  detector would have spared the other 14, for every arm alike.

## Arms (model `claude-haiku-5-5`, effort `low`, one sample, no prompt caching)

- **S1**: one call writes a probe of one to three functions, without expectations. It sees both sides. It runs on the merge. Then one call per author,
  who sees only its own task, its own patch, the code of its own branch and the probe; not the suspicion, not the merge's result.
- **A**: one judge, sees both tasks, both patches, the merged code and the pair.
- **B** (our re-implementation in the style of ConflictLens): the same material; writes one to three tests with assertions, which run on the merge.
- **C**: arm A with k samples; half or more for "conflict" flags the case. k is the largest odd number for which k times the mean cost of A is
  not above the mean cost of S1, and at least 3. C is reported but is not part of the pass mark, which names only A and B.

The probe writer, A and B get the same text about the case and the same introduction; only the last paragraph differs. So S1 against B differs
in one thing: who says what is correct. Probe writer and B may repair code once if it is itself at fault.

## Scoring, fixed now

Per function of the probe, comparing the merge's result with the two answers (numbers with tolerance 1e-9; an exception matches its base classes):

| Answers | Outcome | Case flagged? |
|---|---|---|
| both determined, equal, differ from the merge | both against: conflict, the value is the missing assertion | yes |
| only one determined, differs from the merge | one against | yes |
| both determined, unequal | disagree: escalate | yes, and counted apart |
| every determined answer equals the merge | agree | no |
| neither determined | undetermined | no |

The case takes the first row that any of its functions reaches. B flags if a test fails, by an assertion or by an exception from inside the program.
Invalid (no usable function after one repair, or results that change between two runs) flags nothing in any arm, so it counts against
recall. Sensitivity checks, which do not enter the decision: escalations not flagged; "one against" not flagged as well.

An exception belongs to the program if its innermost frame is in the program or in a library it called. If it is in the model's own code, the code is
at fault. For the analysis only, the probe also runs on each branch and on the reconciled program, whose result I take as the truth.
"Both authors agree on the same wrong answer" is counted against that.

Balanced accuracy is the mean of recall and 1 minus the false alarm rate. Intervals: 95% bootstrap, whole repositories resampled, 10,000 draws. With 41
cases from 13 repositories the interval of a difference will be roughly 0.2 to 0.4 wide each way. The pilot can show that S1 is far worse
or far better; it cannot confirm a true advantage of 0.10.

## Order and money

1. Debugging of the plumbing on four cases named now: `shop-cents`, `schedule-clear-count`, `race-time-objects`, `seed-plain-labels`. Prompts are changed only if an arm cannot be run or read; any
   change is listed below, and S1's prompts are not tuned more than the others. Their final runs count in the primary set, and results without them are given.
2. Scoring: all 44 cases in a fixed random order (seed 20261226), arms S1, A, B for each case. Pass mark on this sample only.
3. C. 4. If at least half of the money is left, a second sample of S1, A and B, to see how much the result depends on chance. Descriptive only.

Estimate: prompts of about 1,000 to 13,000 tokens, S1 0.0025, A 0.0010, B 0.0015 USD a case; 0.22 USD for step 2, 0.08 for C. Hard limit 0.40, enforced as a cap in
the common ledger, which stood at 0.2389 USD before.

## Disclosures

- I had read the tasks, patches and explanations of the 16 unsuspected cases and one line on `apiary-hive-state` before writing the prompts. I needed them for the pairs.
  The prompts name no mechanism from a case.
- Source snapshot taken 2026-12-26 18:11, SHA-256 over the sorted list of file hashes `f4a907d1a033723f614d4f12f6fe6cd05941a86a4b8a1986735cfb6bb8bf2415`; only `intent.py` was added to it.
- A bug found while preparing, before any call: my code stripped the reconcile patch of `race-time-objects`, and it no longer applied.

## After debugging, before the scoring run (2026-12-26 18:26)

The four debug cases ran through on the first attempt. **No prompt, rule or code was changed**, so these runs are also their scored runs. Cost 0.0225 USD:
S1 0.0034, A 0.0009, B 0.0013 a case on average. Seen in them, and left as it is: S1 flags all four cases, both controls included; A flags three, B three
(both wrongly flag `seed-plain-labels`). The scoring run on the other 40 cases starts now.

## Prompts

They follow in full. Effort and model are the same in all; answers are constrained to a JSON schema.

### Probe writer (S1)

```text
Two developers, A and B, changed the same Python repository at the same time, each for a task of their own and without knowing of the other. Each change is right on its own, and Git merged the two without a textual conflict. A static check suspects that the changes affect each other at the place named below. Many such suspicions turn out to be harmless.

You get both tasks, both changes and the code of the merged program.

There is a conflict if something that one of the tasks asks for, or that worked before and that neither task meant to change, does not work in the merged program because of the other change. It is no conflict that both changes touch the same place, that one makes a change its task asked for, or that the code could be nicer.

Write a probe that can settle the question. It uses the merged program at the suspected place and reports what comes out. Choose inputs for which the suspected effect would make a difference. The probe contains no expectation: others will say what the correct results are. They know only one of the two changes each, so names and inputs in the probe have to make clear what is being asked, but do not mention the changes or your suspicion.

Write one to three functions `check_1`, `check_2`, ... without arguments. Each returns one result as plain data (numbers, strings, booleans, None, lists, dictionaries) that a reader can work out by hand. Do not catch exceptions; an exception from the program is a result too.

Rules for the code:
- Python, at most 40 lines, imports at the top. Use the merged program as its users would, through its public functions, classes or commands, with small concrete inputs. Look the names and signatures up in the merged code.
- It runs once, from the root of the repository, in a sandbox without network. No fixtures; use tempfile if you need files.
- No randomness and nothing that depends on the present time. Do not patch or replace parts of the program.
```

### Author (S1)

```text
You are the developer of one change to a Python repository. You get your task, your change, and the code of your branch, which contains your change. At the same time another developer changed the same repository for another task, which you do not know. The two changes have been merged.

A probe will be run on the merged program. For each of its functions, say what the correct result is.

Correct is what your task asks for, and what the program did before where your task does not change it. You need not defend your code. The probe may use things that are not on your branch because they came with the other change; go by what their names and the way they are used make clear.

If your task and the program as you know it do not determine the result, say so with `determined` false and do not guess. Otherwise work the result out carefully from the inputs, and give it as JSON text (a tuple or set is a list, text is in double quotes), or name the exception if the correct result is an exception.
```

### Judge (A, C)

```text
Two developers, A and B, changed the same Python repository at the same time, each for a task of their own and without knowing of the other. Each change is right on its own, and Git merged the two without a textual conflict. A static check suspects that the changes affect each other at the place named below. Many such suspicions turn out to be harmless.

You get both tasks, both changes and the code of the merged program.

There is a conflict if something that one of the tasks asks for, or that worked before and that neither task meant to change, does not work in the merged program because of the other change. It is no conflict that both changes touch the same place, that one makes a change its task asked for, or that the code could be nicer.

Decide whether the changes are in conflict or compatible. Think of concrete uses of the code at the suspected place and follow what the merged program does with them. Then give your reason in at most three sentences, and your verdict.
```

### Test writer (B)

```text
Two developers, A and B, changed the same Python repository at the same time, each for a task of their own and without knowing of the other. Each change is right on its own, and Git merged the two without a textual conflict. A static check suspects that the changes affect each other at the place named below. Many such suspicions turn out to be harmless.

You get both tasks, both changes and the code of the merged program.

There is a conflict if something that one of the tasks asks for, or that worked before and that neither task meant to change, does not work in the merged program because of the other change. It is no conflict that both changes touch the same place, that one makes a change its task asked for, or that the code could be nicer.

Write a test that settles the question. It passes on the merged program if the changes are compatible and fails if they are in conflict. Choose inputs for which the suspected effect would make a difference, and assert the results that are correct according to the two tasks and the behaviour that was there before. These need not be the results that the merged program gives.

Write one to three functions `test_1`, `test_2`, ... without arguments, which use plain `assert`.

Rules for the code:
- Python, at most 40 lines, imports at the top. Use the merged program as its users would, through its public functions, classes or commands, with small concrete inputs. Look the names and signatures up in the merged code.
- It runs once, from the root of the repository, in a sandbox without network. No fixtures; use tempfile if you need files.
- No randomness and nothing that depends on the present time. Do not patch or replace parts of the program.
```

# Results

Added 2026-12-26 after the runs. Everything above this line was written before the scoring run and is unchanged; its state at the start of that run has SHA-256
`d1c21cccacbaa9bcc0d1dd8beba8320145d87183efc345cb56045cdf6bd7d10b`. The running code was `intent.py` `2c2d0eaf225865a0`; afterwards only analysis functions were added.

## Verdict: S1 fails both parts of the pass mark and is dropped

| Part | Required | Measured | |
|---|---|---|---|
| Balanced accuracy against the better baseline (B, 0.95) | at least +0.10 | **-0.25** (interval against B -0.37 to -0.14, against A -0.39 to -0.10) | fails |
| False alarms on controls | at most 0.20 | **12 of 22 = 0.55** | fails |

With baselines at 0.95 the first part could not have been met by any method, because it asks for 1.05. The failure does not hang on that: S1 is 0.25 *below* both baselines, the
intervals exclude zero, and the second part fails on its own.

## Primary set: 19 suspected conflicts, 22 controls, 13 repositories

| | S1 | A judge | B test writer | C judge, 5 votes |
|---|---|---|---|---|
| Balanced accuracy | 0.70 | 0.95 | 0.95 | 0.95 |
| 95% interval, by repository | 0.60 to 0.80 | 0.83 to 1.00 | 0.88 to 1.00 | 0.83 to 1.00 |
| Conflicts flagged | 18/19 | 18/19 | 19/19 | 18/19 |
| Controls flagged | 12/22 | 1/22 | 2/22 | 1/22 |
| Escalations, conflicts / controls | 2 / 4 | - | - | - |
| Twin pairs ordered correctly | 5/13 | 12/13 | 12/13 | 12/13 |
| Invalid | 0 | 0 | 0 | 0 |
| USD per case | 0.0030 | 0.0006 | 0.0011 | 0.0030 |
| Tokens per case | 16,135 | 4,549 | 5,726 | 22,869 |

Other sets, balanced accuracy:

| | S1 | A | B | C |
|---|---|---|---|---|
| Without the four debug cases | 0.72 | 0.97 | 0.97 | 0.97 |
| Suspected cases only (19 and 8) | 0.66 | 0.91 | 0.94 | 0.91 |
| With the two unsuspected conflicts | 0.70 | 0.95 | 0.95 | 0.95 |

Apart: `ledger-filed-periods`, `press-base-address` and `quill-implied-product` are flagged by all four arms.

S1 by outcome. Conflicts: 1 both against, 15 one against, 2 disagree, 1 agree. Controls: 8 one against, 4 disagree, 6 agree, 4 undetermined.
Sensitivity checks: escalations not flagged 0.74 (16/19, 8/22); "one against" not flagged 0.60. Counting only "both against", the idea in its pure form (*not planned beforehand*), gives 0.53 (1/19, 0/22).

## Why it fails

1. **The two authors rarely both have an answer.** Over 96 functions of the probes, both gave one in 26, only one in 58, and neither in 12. The author of the changed symbol usually says, rightly, that the
   reader is not on its branch. What is left is one author judging alone, mostly the reader's.
2. **That author takes the other's intended change for a fault.** It answers from the code it has, and does not abstain. In all 12 flagged controls the merge is right by the case's label and an author's expectation is not
   (`seed-plain-labels` is debatable, see below).
3. When both answered, they agreed in 5 of 26 functions.
4. **The failure we expected did not occur**: both authors agreeing on the same wrong answer, 0 times. The authors fail because each knows too little, and not because they share a model.
5. The probes were good. All 41 ran at the first attempt, and in all 19 conflicts the probe gave another result on the merge than on the reconciled program. In 14 of the 18 flagged conflicts an
   author's value was also the right missing assertion. In B, all 19 flagged conflicts have a failing test that passes after reconciliation.

S1 differs from B only in who states the expectation, so withholding the other side's task is what costs the 0.25.

## Five instructive cases

- `shop-customer-lookup` (conflict, S1 right): the only "both against". Both expect `[1, "new.buyer@example.com", "New Buyer"]`; the merge raises `CustomerNotFound`. This is how it was meant to work.
- `ledger-filing-order` (control, false alarm): the probe touches both changes. A expects the old date and memo of a reversal, B does not know that filing backwards is now refused. Each is right about its own half, the merge is right about both.
- `race-withdrawn-runners` (control, false alarm): B expects a `ValueError` for `DNF`, because it does not know that A was asked to handle it.
- `apiary-treatments` (conflict, S1's only miss): two schema steps with the same number, so a table is missing on the merge. A saw this very possibility from the probe, said that it depends on the other change, and abstained.
- `seed-shared-labels` and `seed-plain-labels` (twins): the judge gets both wrong in five of five votes, and the writer flags both, the conflict for another reason than the case's
  (names that consist of a remark only). The judge reads "case and spacing do not matter" as the whole rule, so merging `Crème` with `Creme` looks like a fault and
  dropping `(organic)` looks intended. The tasks leave room for this, so the labels are debatable. These are the judge's only errors in the primary set.

## Cost

0.3093 USD for the pilot of 0.40 allowed: S1 0.130, A 0.026, B 0.048, C's further votes 0.105. The common ledger went from 0.2389 to 0.5483 USD. The estimate for the first three arms was 0.22, the actual 0.204. The planned second sample was not run: after C less than half of the money was left.
That uses money of the main plan, which stops at 3.60 USD.

## What this can and cannot decide

- It decides that S1 *as specified* loses to one cheap judge on these cases. It does not separate A from B or C.
- One sample per arm. Votes on A were almost always unanimous, so chance matters little for A; for S1 it is unknown.
- **The cases are easy for a judge.** They are small, synthetic for the most part, and the prompt holds both patches, nearly the whole program and the suspected place. A result of 0.95 here is no estimate for real repositories.
- Development data. The pairs for 16 cases were chosen by me by hand, and I had read those cases before writing the prompts. All arms share this advantage.
- One small model at low effort. A stronger author would work values out better, but cannot know the other's task either.
- A probe that returns several facts at once makes an author abstain or miss on all of them. Asking for single facts might save some answers. It would not change point 2.
- Taking all test files away also removes the authors' own remaining tests, which a real author would have.

## Recommendation: drop S1

Do not repair it by telling the authors about the other change: that turns it into arm A or B at a higher price.

What the pilot suggests instead, as a hypothesis from development data and **not a novelty claim** (Testora and ConflictLens are close):

1. **Confirm the detector's suspicions with the judge or the test writer.** On the 27 suspected cases A keeps 18 of 19 conflicts and flags 1 of 8 controls, which the detector alone would all flag; B keeps 19 of 19 and also flags 1 of 8.
   B costs 0.001 USD and leaves an executable witness. Judge it once on the blind set, with a criterion written first.
2. **Add the plain judge as a baseline for the detector.** A reviewer will ask for it. On the 43 development cases without `ledger-filed-periods`, the judge, *given a pair*, reaches 0.95, and the detector alone 0.77 (19/21, 8/22). How the judge does without a pair is not known and should be measured.
3. If the detector is to show its worth, it needs cases where both patches and the relevant code do not fit in one prompt.
