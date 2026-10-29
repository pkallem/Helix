# Studies W1 and W2: does the writer of witness tests need the detector?

Design, written 2026-12-26 19:09 **before any model call of these studies**. Criteria: `docs/RESEARCH_AGENDA.md`, "S1 dropped; next candidate W", not changed here.
Code: `src/helix/bench/witness.py`, with `intent.py` from the pilot ([s1-pilot.md](s1-pilot.md)). Development cases only.

## Correction to the pilot's report

I wrote that no blind case was opened. No blind *case* was, but `cases.repos()`, which the pilot called, also reads `cases-blind/repos.json`, the list of repositories next to the blind cases.
The program used it as a lookup; nothing of it was printed, shown to a model or read by me. The code of these studies points that path at nothing (`keep_blind_closed`), and so does `intent.py` now.
Other harness code still reads that file through `cases.repos()`.

## Criterion (copied)

W is built if in W2, at 16 changes, (c) costs at most half of the cheaper of (a) and (b) that reaches the recall of (c) within 0.05, with no more false alarms per stream.
If the arm without the detector is as good and as cheap, the static detector is not needed there, and the product uses the simpler design.

## W1

- Cases, hidden tests, materials, model, effort and scoring as in the pilot. 21 conflicts and 22 controls; `ledger-filed-periods` apart.
- **Judge and writer alone**: the pilot's prompts with two sentences changed, the one on the suspicion and the one on where to look. No `<suspicion>` part. In repositories too large to show whole, files are chosen by the patches only.
- **Judge and writer with the detector**: the pilot's runs for the 27 cases (and `ledger-filed-periods`) with a suspicion of the detector. The 16 cases without one count as "no conflict" at no model cost. The pairs I chose by hand are left out of this table and
  shown only in a note. These runs existed before this design; the runs without a pair do not exist yet.
- "As good" means here: balanced accuracy not more than 0.05 lower. One sample per arm.
- *Right reason*, for every flagged conflict: does a test that fails on the merge pass on the reconciled program? A flag on a control is a wrong expectation by definition; I read each of them.

## W2

- **Streams** from `queue.py`, unchanged: up to n/4 families of cases, each with its change B and either the conflicting or the compatible change A, filled with generated harmless changes. For each of 13 repositories streams 0 and 1 of size 16 and
  stream 0 of size 8: 26 and 13 streams.
- **Generated changes**: they have no task text, so I state in one or two sentences what they add. Their first line says "Generated for the merge queue study"; a model would learn from it that they are harmless, so it is replaced in the code that models see.
- **Truth**: a pair conflicts if some test, hidden ones included, fails on the merge of the two although each side passes alone. Outcomes come from `queue-truth.jsonl`; pairs missing there I run with the same code. Failures of a whole stream that no pair explains are conflicts
  of more than two changes and reported apart.
- No arm sees a test file. All written tests run on the merge **of the pair** without the tests of the changes, twice; a different result makes them invalid.

| Arm | Calls |
|---|---|
| (a) every pair | the writer without a named pair, once per pair of the stream |
| (b) all patches | one prompt with all tasks, all patches and the merged program; the answer is a list of pairs, each with a test. A pair is flagged if its test fails |
| (c) suspected | the writer with the detector's finding, once per pair that the detector suspects |

- (a) needs 120 calls per stream of 16 and cannot be paid. It runs on **all truly conflicting pairs** in the streams, so its recall is measured, and on a **seeded sample of the others**, half between two real changes and half with a generated one. From
  these its cost and false alarms are scaled to all pairs by stratum. Those two figures are **estimates**.
- An answer about a pair does not depend on the rest of the stream, so a pair that occurs in two streams is asked once and counted, with its cost, in both.
- **Detector time**: processor time, child processes included, for indexing the base and all changes from nothing and for all pairs, as the detector is built. In USD at 0.05 per processor hour. It is part of the cost of (c).
- The detector is the version of 18:11 that the pilot used, so W1 and W2 are about the same detector. A newer one with more rules exists since; it is not used.
- **Measures** per size: recall over the conflicts of all streams, false alarms per stream, USD and tokens per stream; intervals by resampling repositories.
- The criterion is applied to the means at 16. Also reported: size 8; only streams that contain a conflict; (b) if every pair it names counted without a test.

## Known before the runs

- From the pilot: with the pair, the writer reached 0.95. From preparing the streams: the first two repositories show that the detector suspects most pairs of two *real* changes there. The repositories are tiny, so many pairs touch.
- My guess, for the record: (b) will be much cheaper than (c), and the criterion will fail on cost unless (b) misses conflicts.
- Streams are mostly generated changes that are easy to dismiss, and there are few real ones. This favours (b) and (c) over (a) in cost, and probably (b) in recall.

## Order and money

W1, then (b), (c), (a) on the conflicts, (a) on the sample as far as the money goes. Limit 0.35 USD in the common ledger, which stood at 0.5483. Estimates: W1 0.075; (b) 39 calls of 0.0025, 0.10; (c) about 100 pairs of 0.001, 0.10; (a) the remaining 0.07.
If (c) turns out to need more, the third stream of a repository (size 8) shares its pairs, so nothing is dropped; whole repositories are dropped from the end of the seeded order and for all arms alike.

The new part, arm (b), is tried first on the three streams of `dev2-apiary`. Its prompt changes only if the answers cannot be run or read; any change is noted here.
Code snapshot: the pilot's of 18:11 plus `queue.py` as of 19:06, `intent.py` and `witness.py`; SHA-256 over its sorted list of file hashes `4c51d3e4731878f9161ea43acd03a12ca15c415ec1aa92a6aa45cf7bbad93479`.

## Revision of W2, 2026-12-26 19:19, before any model call of W2

The coordinator asked for a stronger comparison: a queue needs one check per landing change, not one per pair. **This section replaces the W2 design above wherever they differ.** The text above is left as it was.

**What had run and what I had seen:** W1 was running, and I had seen its progress lines (names and costs, no verdicts). Of W2 only the free preparation had run for ten repositories: the detector's suspicions, its processor time and the sizes of the
prompts. No model call, no outcome per arm. That preparation is kept in `benchmark/results/superseded/` and not used.

**Criterion (replaces the old one).** At 16 changes, (c) costs at most half of the cheapest arm among (a), (b), (d) and (e) whose recall is within 0.05 of the best arm; the recall of (c) itself is no more than 0.05 below the best arm; and it has no more false
alarms per stream. If (d) is as cheap at equal recall, the static filter is dropped.

**Added arms**

- **(d) per landing**: one call per landing change with its patch, all patches that landed before it and the merged program so far: 15 calls per stream of 16. The model names the landed changes that may conflict and writes a test for each.
- **(e) shared name or file**: the writer on pairs whose patches touch a common file or have a name of three letters or more in common, on changed lines or in the header of a hunk. Keywords, built-in names, `self`, `cls`, `args` and `kwargs` do not count.
  It gives the same answers as (a) for the pairs it lets through, so it costs no further calls and is an estimate like (a).

**Changed for money**

- **One stream of each size per repository, not three.** I take the first stream of `queue.py`'s list in which two real changes conflict by execution, else the first. Streams without a conflict are therefore rarer here than in the queue study. This serves recall; the number of conflicts per
  stream must not be read as a frequency.
- The sample of (a) and (e) is taken from streams of 16, in two strata: pairs that share a name or file, and pairs that do not. All truly conflicting pairs are run. If the sample is small, its false alarms are uncertain, and that is said.
- No arm uses prompt caching. (d) repeats most of its prompt from call to call, so caching could make it cheaper; not using it favours (c).

**Order:** W1. Then for size 16, repository by repository in the seeded order, (b), (c) and (d) together, so that a repository without money for all three is missing for all. Then (a) on the conflicts and the sample. Then size 8, if money is left.

**Trial:** the first repository in the seeded order. The prompts change only if answers cannot be run or read.

### Are the cases too easy?

ConflictLens (SEKE 2025) reports a recall of 0.41 for a plain LLM and 0.58 for tests written without a location, on 85 Java merges. Our judge found 18 of 19. That is a warning about our cases, not a sign of a better method:

- **The program fits into the prompt.** All development repositories except two (python-dotenv, tinydb) are shown whole; the nine of `cases-dev2` have only 1,600 to 4,000 characters of program. The model needs no search, and finding the place is most of the difficulty in a real project.
- **The cases were built**, by this project, to contain one clear interaction with a clear truth. Unclear cases were left out, and real conflicts are often unclear.
- **The tasks are stated exactly.** Merges from history come with a commit message at best.
- **Half of the pairs are conflicts** in W1. In reality few are, so precision there would be lower at the same false-alarm rate. The prompt does say that most pairs are harmless.
- **The model is newer** than theirs, and it may do better for that reason. We cannot separate this from the rest.
- **The pilot named the pair**, for 16 cases by hand. W1 measures what that gave away.

What follows: absolute recall on these cases must not be compared with ConflictLens or offered as an expected value. A comparison *between arms* on the same cases is fair, but it favours arms without a detector, because a small program leaves little for a filter to save. If the detector loses here, this shows
that it is not needed for **small repositories that fit into one prompt**, and nothing about large ones.

### Prompt of arm (d)

```text
A change is about to land on the main branch of a Python repository. Since its developer began, other changes, each for a task of its own, have landed there; its developer does not know them. Each change is right on its own, and Git merged them without a textual conflict. It is not known whether the new change and those that landed affect each other. Most pairs of changes do not.

You get the task and the code of the landing change, those of every landed change, and the code of the merged program, which contains all of them.

There is a conflict between two changes if something that one of the two tasks asks for, or that worked before and that neither task meant to change, does not work with both changes because of the other one. It is no conflict that both changes touch the same place, that one makes a change its task asked for, or that the code could be nicer.

Go through the landed changes. For every one that may be in conflict with the landing change, write a test that settles the question for these two. It will run on a program that contains these two changes and no others. It passes if the two are compatible and fails if they are in conflict. Choose inputs for which the effect would make a difference, and assert the results that are correct according to the two tasks and the behaviour that was there before. These need not be the results that the merged program gives. Leave out landed changes that are compatible; the list may be empty.

Each test is a complete file of its own with one to three functions `test_1`, `test_2`, ... without arguments, which use plain `assert`.

Rules for the code:
- Python, at most 40 lines, imports at the top. Use the merged program as its users would, through its public functions, classes or commands, with small concrete inputs. Look the names and signatures up in the merged code.
- It runs once, from the root of the repository, in a sandbox without network. No fixtures; use tempfile if you need files.
- No randomness and nothing that depends on the present time. Do not patch or replace parts of the program.
```

Code of W2: the same snapshot with the revised `witness.py`; hash `eb80972d3110d1b6980d8d611da949323200722e0d97b3893fc8dc43afc129d4`.

## Prompts

The writer and the judge with a pair are in `s1-pilot.md`. New are the following three; the rules for code are the same.

### Judge without a pair

```text
Two developers, A and B, changed the same Python repository at the same time, each for a task of their own and without knowing of the other. Each change is right on its own, and Git merged the two without a textual conflict. It is not known whether the changes affect each other. Most pairs of changes do not.

You get both tasks, both changes and the code of the merged program.

There is a conflict if something that one of the tasks asks for, or that worked before and that neither task meant to change, does not work in the merged program because of the other change. It is no conflict that both changes touch the same place, that one makes a change its task asked for, or that the code could be nicer.

Decide whether the changes are in conflict or compatible. Look for places where one change could affect the other, think of concrete uses of that code, and follow what the merged program does with them. Then give your reason in at most three sentences, and your verdict.
```

### Writer without a pair

```text
Two developers, A and B, changed the same Python repository at the same time, each for a task of their own and without knowing of the other. Each change is right on its own, and Git merged the two without a textual conflict. It is not known whether the changes affect each other. Most pairs of changes do not.

You get both tasks, both changes and the code of the merged program.

There is a conflict if something that one of the tasks asks for, or that worked before and that neither task meant to change, does not work in the merged program because of the other change. It is no conflict that both changes touch the same place, that one makes a change its task asked for, or that the code could be nicer.

Write a test that settles the question. It passes on the merged program if the changes are compatible and fails if they are in conflict. Look for the place where one change is most likely to affect the other, choose inputs for which that would make a difference, and assert the results that are correct according to the two tasks and the behaviour that was there before. These need not be the results that the merged program gives.

Write one to three functions `test_1`, `test_2`, ... without arguments, which use plain `assert`.

Rules for the code:
- Python, at most 40 lines, imports at the top. Use the merged program as its users would, through its public functions, classes or commands, with small concrete inputs. Look the names and signatures up in the merged code.
- It runs once, from the root of the repository, in a sandbox without network. No fixtures; use tempfile if you need files.
- No randomness and nothing that depends on the present time. Do not patch or replace parts of the program.
```

### All patches in one prompt

```text
Several developers changed the same Python repository at the same time, each for a task of their own and without knowing of the others. Each change is right on its own, and Git merged them without a textual conflict. It is not known which changes affect each other. Most pairs of changes do not.

You get every task, every change and the code of the merged program, which contains all changes.

There is a conflict between two changes if something that one of the two tasks asks for, or that worked before and that neither task meant to change, does not work with both changes because of the other one. It is no conflict that both changes touch the same place, that one makes a change its task asked for, or that the code could be nicer.

Go through the pairs of changes. For every pair that may be in conflict, write a test that settles the question for this pair. It will run on a program that contains these two changes and no others. It passes if the two are compatible and fails if they are in conflict. Choose inputs for which the effect would make a difference, and assert the results that are correct according to the two tasks and the behaviour that was there before. These need not be the results that the merged program gives. Leave out pairs that are compatible; the list may be empty.

Each test is a complete file of its own with one to three functions `test_1`, `test_2`, ... without arguments, which use plain `assert`.

Rules for the code:
- Python, at most 40 lines, imports at the top. Use the merged program as its users would, through its public functions, classes or commands, with small concrete inputs. Look the names and signatures up in the merged code.
- It runs once, from the root of the repository, in a sandbox without network. No fixtures; use tempfile if you need files.
- No randomness and nothing that depends on the present time. Do not patch or replace parts of the program.
```


## Results (added after the runs, 2026-12-26)

**W fails its criterion, on cost and on the recall floor. For small repositories that fit into one prompt, the detector is not needed. One prompt with all patches, whose tests run on the pairs it names, is the best design measured here.**

### W1: 21 conflicts, 22 controls

| Arm | Balanced accuracy (95% interval) | Conflicts found | False alarms | Model USD per case |
|---|---|---|---|---|
| Judge alone | 0.98 (0.93 to 1.00) | 21/21 | 1/22 | 0.00059 |
| Judge with the detector | 0.91 (0.77 to 1.00) | 18/21 | 1/22 | 0.00034 |
| Writer alone | 0.93 (0.86 to 1.00) | 21/21 | 3/22 | 0.00116 |
| Writer with the detector | 0.93 (0.84 to 1.00) | 19/21 | 1/22 | 0.00063 |
| Detector alone | 0.77 (0.67 to 0.87) | 19/21 | 8/22 | 0 |

Alone minus with the detector: judge +0.07 (0.00 to 0.17), writer 0.00 (-0.09 to 0.10). With hand-chosen pairs (not a valid arm, for information): judge 0.95, writer 0.95. `ledger-filed-periods` is flagged by every arm.

- The model needs no pair. The detector removes two of the writer's three false alarms and halves its cost, but loses the two conflicts it does not suspect.
- Right reason: 20 of 21 flagged conflicts have a failing test that passes on the reconciled program. The other, `race-time-objects`, does hit the real error (seconds compared with a `timedelta`), but its test also fixes the number format that the reconciliation changes.
- The writer's three false alarms are wrong expectations: a muddled assertion (`bots-point-tuple`, which also fails on one side alone), a wrong guess at which list a dropped job goes to (`job-retries`), and the debatable `seed-plain-labels`.

### W2: 13 streams of 16 changes, 19 conflicting pairs in 12 of them

| Arm | Recall (95% interval) | False alarms per stream | USD per stream | Tokens | Calls |
|---|---|---|---|---|---|
| (b) all patches | 16/19 = 0.84 (0.67 to 1.00) | 0.00 | **0.0018** | 11,500 | 1 |
| (c) suspected | 15/19 = 0.79 (0.59 to 1.00) | 0.08 | 0.0042 | 19,600 | 3.6 |
| (d) per landing | 16/19 = 0.84 (0.67 to 1.00) | 0.15 | 0.0141 | 116,900 | 15 |
| Detector, no model | 18/19 = 0.95 (0.81 to 1.00) | 2.23 | 0.0004 | 0 | 0 |

(c) includes 0.0004 USD for the detector: 29 s of processor time per stream as built, 3.4 s if repeated reads come from memory. Without any detector time, (c) still costs 0.0038.

**(a) and (e) have no result for whole streams.** The ledger refused after 12 of the 19 conflicting pairs, and no harmless pair was run, so their false alarms, cost and recall per stream are unknown. On those 12 pairs (a) found 10; (b), (c) and (d) found 9 each. All 19 conflicting pairs share a name or file, so (e)
would not have lost any before the writer; it lets through 82 of 120 pairs.

**Against the criterion**

1. *Recall floor*: fails. (c) has 0.789, and the best arm at least 0.842, a gap of at least 0.053 against 0.05 allowed. This is one pair, so it is weak evidence. (a) could only raise the best arm, so running it could not have rescued (c) here.
2. *Cost*: fails against (b). (c) costs 2.35 times as much (1.6 to 3.3), where at most 0.5 was allowed. Had (a) found 17 of 19, the most still possible, (b) would have fallen outside the 0.05 and the cost comparison would have been with an expensive arm; the floor would then fail by more.
3. *False alarms*: fails by one, 1 in 13 streams against 0 for (b).

(d) costs 3.4 times as much as (c) at nearly the same recall, so against (d) alone the filter would have paid on cost. It is (b) that makes it unnecessary, not (d). Prompt caching, which was off, would lower the cost of (d).

**Size 8** was not run for (b) and (d); the money was gone. There is no comparison at 8.

**Is a failing test caused by the interaction?** Judged by execution:

| Arm | Flags | Pair truly conflicts | Passes on the reconciled pair, where one exists |
|---|---|---|---|
| (b) | 16 | 16 | 13 of 13 |
| (c) | 16 | 15 | 12 of 12 |
| (d) | 18 | 16 | 13 of 13 |

For three true pairs per arm, which come from different cases, no reconciliation exists; there only the pair's truth is known. (c)'s false alarm calls a function with an argument it never had. Both of (d)'s blame a harmless change for an effect that a third change has: its prompt shows the whole program, but the test runs on the pair.

**More than two changes.** Five test failures of whole streams had no counterpart by name among the pairs. Reduced to the smallest failing set, one is an ordinary pair recorded under another name (`job-mail-module/a` with `gen-00`, size 8). The other four, three in apiary and one in gridbots, need three changes, but two of the three already conflict as a
pair. So there is no conflict of three changes that is free of a conflicting pair, and these streams cannot test for one.

**Doubtful truth, seen after the results.** Two of the three pairs that all arms of full streams (b, c, d) missed are `race-lazy-results/a` with a change whose *test* indexes or reuses the former list. The task asked for that change of type, so they can be called wrong expectations of a test. Without them: (b) 16/17, (c) 15/17, (d) 16/17; the verdict stays.
The third miss is the seedbank pair already called debatable in the pilot.

### Money and deviations

- 0.3440 USD for both studies of 0.35 allowed (W1 0.077); the ledger stands at 0.8922.
- (a) stopped early, (e) and size 8 not run as planned, see above.
- After W1 I corrected one sentence of this note: two, not three, repositories are too large to show whole.
- The prompts were not changed after the trial.

### Limits

- **Nine of 13 repositories have 1,600 to 4,000 characters of program.** This is where one prompt is strongest and a filter saves least. The result says nothing about repositories that do not fit into a prompt.
- One model, one sample per arm, 19 conflicting pairs, development cases built by this project. The intervals for recall are wide; the cost difference is clear.
- 10 to 14 of 16 changes are generated and easy to dismiss, which favours (b). Real streams have more changes that look relevant.
- Streams were chosen to contain a conflict.

## Replay under the product's rule (2026-12-26, no model calls)

The study flagged a pair if a test failed on the merge. The product (`helix.witness`) also requires that the test does not fail on either change alone and passes on at least one. I ran the study's recorded tests again under this rule:

| Tests of | Flagged in the study, true / false | Count under the rule, true / false |
|---|---|---|
| (b) all patches | 16 / 0 | 13 / 0 |
| (c) suspected | 15 / 1 | 12 / 0 |
| (d) per landing | 16 / 2 | 12 / 0 |
| W1 writer alone, `ledger-filed-periods` included | 22 / 3 | 18 / 1 |

- **The rule removes five of six false alarms and loses 3 of 16 finds of (b).** Its recall would be 13/19 = 0.68 and not 0.84. The lost tests assert something that only one change provides, or run into a missing feature there. The remaining false alarm is `seed-plain-labels`.
- The rule was adjusted once after a first replay: a file that only the other change adds counts as missing, like a symbol. That gained one case (`press-cards`), 12 to 13 for (b). So these numbers are not independent of the rule.
- The product tells the model about the rule and sends rejected tests back once. **Whether this wins back the lost finds is not measured**: the product's prompt has never been run with a model.
- All but one of the accepted tests can run on one side only. That is the usual form of these conflicts: something new meets something changed.

## W3: the product's own prompt (design written 2026-12-26 22:26, before any paid request)

- **Question.** How many of the 19 conflicting pairs does `helix.witness` find with its own prompt, rule and single repair?
- **Mark** (from the research agenda): accepted with at least 15 of 19 pairs and at most 1 false alarm in all streams. Otherwise the recall is reported as measured.
- **Material.** The 13 streams of 16 changes of W2, in the same order of changes; repositories in the seeded order. **These are development streams**: the prompt idea and the rule were developed on them. The result says nothing about unseen code.
- **Setting.** `WitnessChecker` with its default settings (claude-haiku-5-5, low effort, 90,000 characters, one repair), a new empty store for each stream. Fixed copy of `src`, hash `ecb599eba33f6993c75b6501f3c16398415f8c8ca4c89c9d0051af77478c030a`. Runner: `research/scripts/w3_product.py`.
- **Differences from W2(b).** The product shows a title, unchanged files, documentation and settings, which gives longer prompts. The cases have no titles that may be shown, so the title is the first sentence of the task, at most 70 characters. Tests of the changes and existing tests are left out, as before. A free dry run found no case name in any prompt.
- **Counting.** A pair is flagged if the report has a witness for it. A flagged pair is a false alarm if the executed tests of the cases show no conflict (the same truth as in W2). Reasons for a miss: not named; test rejected on one side; test passes on the combination; other fault of the test.
- **Runs.** One. Only requests that the provider did not answer are repeated, and they are reported.
- **Money.** Cap 0.10 USD on top of what is spent, never above 3.60 in all. Estimate 0.03 to 0.06 USD. The cost without caching is computed from the same token counts at the plain input price.

### Results of W3 (added after the run, 2026-12-26; one run, development streams)

**The mark is met: 16 of 19 pairs (0.84, Wilson 95% interval 0.62 to 0.94), 0 false alarms among 1,541 pairs without an executed conflict.** The interval treats pairs as independent, which they are not (12 repositories). Rows: `benchmark/results/w3.jsonl`.

| | |
|---|---|
| Tests written / accepted | 17 / 16 |
| Missed | 3, all "not named": `race-lazy-results/a` with `race-short-times/b` and with `race-time-objects/a`; `seed-plain-labels/b` with `seed-shared-labels/a` |
| Rejected on one side, or no usable test | 0 |
| Passes on the combination | 1 (`apiary-paint/a` with `apiary-queen-numbers/b`, no conflict: correctly not flagged) |
| Won back by the repair | 0; it was never used, because no test was faulty |
| Requests | 13, all answered, none repeated |
| Cost | 0.03122 USD, 0.0024 per stream; 0.03147 without caching |
| Time per stream | median 28 s (23 to 45), of which the model 10 s (4 to 24); 386 s in all, on a machine loaded by other work |

- **The gain over the replay (13) comes from the first answer.** The likely reason is that the prompt states the rule; this was not isolated. The three misses are the same as in all arms of W2.
- **Nothing is known about the repair**, because it had nothing to do.
- **Caching saves 0.8% here.** Each stream is another repository, so only the system prompt is shared. This says nothing about repeated checks of one repository.
- **Weakness of the rule, found by reading the tests.** Nine witnesses pass on both sides, but five of them first ask whether the other feature is there (`if not hasattr(book, "annotate"): return`) and then pass without testing anything. "Passes on both sides" is therefore no stronger evidence than "cannot run on one side". I removed these guards and applied the rule again (after the run, no model call): four are accepted as one-sided, one (`quillc`) is rejected. **Without guards the result is 15 of 19 and 0 false alarms**, which is exactly the mark.
- I read all 16 accepted tests. Each fails for the reason it states.
- **Correction to the design above.** W2(b) also showed small programs whole, with their documentation. The real differences are the titles, `pytest.ini`, the marking of the parts, the size limits and the wording. The README of `shopkit` tells the model that it is synthetic and written for this benchmark; it says nothing about conflicts.
- **Limits.** One run, so its variation is unknown. The prompt idea and the rule come from these same streams. Neither number is an estimate for unseen code.

## W4: harness (2026-12-26, no paid request, no sealed case opened)

Rules: `docs/RESEARCH_AGENDA.md`, with the amendments before the freeze. The program follows them: a mark on blind only, the comparison with arm 2 on both splits together, no mark for an incomplete split, cap 0.35 USD. Program: `src/helix/bench/witness_unseen.py`; guard rule: `src/helix/bench/guards.py`, with tests in `tests/bench/`.

At the freeze, from a fixed copy of `src` (with `benchmark` linked beside it):

    HELIX_KEY_FILE=... PYTHONPATH=src python -m helix.bench.witness_unseen freeze --open-sealed

- **Dry run on the streams and answers of W3:** 16 of 19 as accepted, 15 without guards, 0 false alarms. The rule finds the same five tests as the reading by hand. It takes nothing out of the 101 tests stored in W2. The numbers of arm 2 in the dry run are scripted and mean nothing.
- **Rehearsal on dev and dev2 with the new streams:** every pair labelled as a conflict is in a stream and fails when executed; no prompt shows the name of a case.
- **Streams differ from W2.** W2 took the conflicting or the compatible partner of a change by the toss of a coin, so about half of the conflicts would not be tested. Here every case is in exactly one stream, with at most 8 changes from cases.
- **Truth:** a test that fails on the pair and neither on the base nor on one change alone. A hidden test alone counts by the label that `validate` has confirmed; joint requirements are neither hits nor false alarms.
- **Arm 2** gets the prompt of arm 1 up to the part about tests. It also has to give a concrete use, the correct result and the result with both changes, so that it is not the weaker one for thinking less.
- **"Pairs with a test, not run"** is a third figure from the answers of arm 1, at no cost. It shows what running the tests changes when everything else is the same.
- **Texts for the models:** titles are the first words of the task. Sentences that mention "benchmark" or "Helix" are taken out of the text files of made-up repositories.
- **Product change before the freeze:** if the changes do not fit into the prompt, small ones are now shown whole and large ones share the rest (`witness/material.py`). For the 13 streams of W3 the prompts, the lists of omitted files and the notes are identical before and after, so W3 describes this version too. A test holds the hash of a prompt in which everything fits.

### The run (started 2026-12-27 00:41; written before any sealed case was opened by this program)

Frozen source 922b62282299094f, run from a byte-identical copy with the project's own `benchmark` beside it, so that the common ledger counts the money and the results are stored in the project. `dry` gave 16 of 19, 15 without guards, 0 false alarms; the prompts of W3 come out unchanged with this version. Blind first, then held-out, once.

### Results of W4 (2026-12-27; one run)

**Blind: the mark is met. 14 of 15 conflicting pairs without guards (0.93, exact interval 0.68 to 1.00), 0 false alarms.** The rule allows the claim "at least 60% on unseen code". **Against arm 2: no benefit shown (undecided).** Asking the model for the pairs, without any test, found one more pair on blind and three more in all, with the same number of false alarms.

| | Blind: found of 15 | false | Held-out: found of 21 | false |
|---|---|---|---|---|
| Witness check, guards removed | 14 (0.68 to 1.00) | 0 | 18 (0.64 to 0.97) | 2 |
| Witness check, as accepted | 15 (0.78 to 1.00) | 0 | 20 (0.76 to 1.00) | 3 |
| Pairs with a test, not run | 15 | 0 | 20 | 5 |
| Arm 2, asked for pairs | 15 (0.78 to 1.00) | 0 | 20 (0.76 to 1.00) | 3 |
| Detector | 7 (0.21 to 0.73) | 26 | 10 (0.26 to 0.70) | 39 |
| Detector, what it would announce | 4 | 3 | 2 | 4 |
| Queue, existing tests | 2 (0.02 to 0.40) | 0 | 0 (0.00 to 0.16) | 0 |
| Queue, tests of both sides too | 15 | 0 | 21 | 0 |

- **Without `clinicq` and `tidewatch`** the mark is met with 8 of 9, but the interval (0.52 to 1.00) does not allow the claim. Held-out without the development repositories: 15 of 17 (0.64 to 0.99), 2 false alarms.
- **Both together:** 32 of 36 against 35 of 36 for arm 2, 3 false alarms each. The difference in recall, by repository, is -0.17 to 0.00.
- **Money:** 0.1526 USD (check 0.0865, arm 2 0.0661); without caching 0.1576. 63 requests, all answered. Median time of a check: 21 s on blind, 25 s on held-out.
- **Interruption.** Preparation of held-out stopped once: a batch of test suites for `python-dotenv` gave no result within 900 s. No held-out request had been sent. The same step, repeated with the unchanged program, took 270 s in all, and the run went on from there. The cause of the stall is not known. The tables of blind were looked at in between; nothing was changed.

#### Read by hand afterwards; no figure above changes

False alarms:

- `hd-newest-first/a` with `hd-spam-dynamic-board/b` (both arms): **a real conflict that no test of the cases covers.** The board must list the oldest first, and the other change reverses the order.
- `tinydb-frozen-tables` a/b (both arms): debatable. The task says "returns the set", and the result becomes a frozenset. Callers would hardly notice.
- `toolz-get-in-dotted` a/b (check only): **a wrong test.** It expects something that already fails without the other change; a guard hid this.
- `hd-deferred-events/b` with `hd-foreign-keys/b` (arm 2 only): **a real conflict**, confirmed by execution. A preview of closing tickets sends real surveys.
- Two tests that were rejected when run (page size of 1,000) blamed a change for a limit that the other side had by itself. Here running the tests helped.

Misses without guards:

- `relay-retry-duplicates`, `hd-command-help`, `tinydb-sorted-tables` with `drop_tables_except`: found, and lost only because the test had a guard. For `tinydb` the repair won the pair back by adding that guard.
- `hd-close-needs-owner/a` with `hd-spam-status/b`: not named by either arm. The failing test closes a ticket without an owner in its own preparation; the two programs do not really disturb each other.

**The guard rule missed three guards on held-out** (it lists them as `left`): `'spam' not in STATUSES`, a query for a column, and a call that probes the behaviour. Taken out by hand (`research/scripts/w4_after.py`), two more finds are lost and the wrong `toolz` alarm disappears: 16 of 21 and 1 false alarm. On blind no guard was left, so its figure stands.

#### What a sceptical reader should know

- **The value of running the test is not shown.** The model's word alone did as well. What a test adds is something that a person can run; this study did not measure whether that helps anybody.
- **The streams are easy.** 9 of the 15 blind streams contain only one pair of real changes; the rest are generated and easy to recognise. Of the 1,410 blind pairs, 76 are between real changes, and 15 of these are conflicts. The false alarm rate says little about 16 real changes.
- **The pairs are not independent.** Three of the 15 blind pairs have one cause (two migrations with the same number). Counted once, it is 12 of 13, lower limit 0.64.
- **A queue that has the tests of both authors finds everything.** The check matters only where such tests are missing.
- The cases are constructed, small, and written by language models of the same family as the one tested. Held-out was written after reading the detector, and 20 of its 38 cases come from one program.
- One run. The model may answer differently next time.
