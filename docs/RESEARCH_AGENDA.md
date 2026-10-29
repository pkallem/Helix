# Research agenda beyond the core system

Written on 2026-12-26, before any of these experiments ran. Each direction has a question, a
baseline and a result that would make us drop it. The literature check is in
`research/novelty-check.md`.

## Revision after the literature check (2026-12-26, still before any experiment)

The core idea is not new: Claim Plane, Cordon, STALE, SubmitQueue and others cover versioned intents,
semantic transactions, invalidation and validated integration. The architecture alone would not
support a novelty claim, so the contribution has to be measured.

| Direction | Decision |
|---|---|
| **R5 Generated notices** (new) | First. Do notices generated from detected changes help a working agent more than a vague warning, and more than a merge queue that returns the failing test? A pilot within the live budget is exploratory only |
| R4 Real merges | Second, as a rate study on Python projects. Very few positives are expected |
| R3 Isolation anomalies | One table from existing runs, not a headline |
| R2 Missing reads | Cheap pilot only |
| R1 Group testing | Reshaped: the theory is known, so it needs a merge-queue baseline and realistic batch sizes |

R5 is dropped as a claim if the paired interval for generated notice minus merge queue includes zero.
The original text follows unchanged.

## R1. Integration testing for N agents as risk-guided group testing

N concurrent patches have N(N-1)/2 pairs, and failures may need three or more patches together.
Testing every pair is wasteful; testing only the full batch does not locate the fault.
Question: can predicted semantic risk serve as the prior for an adaptive group-testing policy that
finds the interacting subset in fewer test runs?
Baselines: all pairs, batch then bisect, delta debugging, random order, file-overlap order.
Measure: test executions until all planted interactions are isolated, including triples.
Drop if: the saving over batch-and-bisect has an interval that includes zero, or it disappears
when the prior is as noisy as our measured detector.

## R2. How much of the read set are we missing?

Every guarantee in optimistic concurrency control depends on complete read sets, and an agent's read
set never is. Static, runtime, declared and historical signals observe dependencies separately.
Question: can capture-recapture estimation over those signals estimate the number of unobserved
dependencies, and does that estimate predict missed conflicts?
Baselines: a constant miss rate; the raw count of observed dependencies.
Drop if: held-out estimates are no better calibrated than the constant. The signals are correlated,
which breaks the simplest estimators, so dependence has to be modelled or bounded.

## R3. Isolation levels and anomalies for concurrent code changes

Databases name the anomalies each isolation level permits. Coordination protocols for agents have no
equivalent.
Question: can lost update, stale read, semantic write skew and phantom dependency (a new caller or
implementer appearing concurrently) be defined over code, and does each protocol admit exactly the
anomalies the model predicts?
Test: run the benchmark's cases through each protocol and compare admitted with predicted anomalies.
Drop if: observed failures do not fall into the classes, or the classes do not separate protocols.

## R4. Real conflicts from open-source history

Written cases show possibility and not frequency.
Question: among real merges that were textually clean, how often do both parents pass and the merge
fail, and does the detector rank those merges above the rest?
Method: replay merges from permissively licensed projects in the sandbox, with exclusion rules fixed
in advance and every exclusion counted.
Drop if: too few buildable merges remain to give a useful interval. Report the yield either way.

## R6. Interaction coverage: when do passing tests clear a suspicion?

Added on 2026-12-26 after development data and before any blind, held-out or live comparison. Origin: in one
development conflict all agent-visible tests pass on the merge, the detector suspected it, and the
"compatible" run then discarded the suspicion.
Question: does requiring a passing test that executes the suspected interaction, and asking the agent for one
when none exists, catch conflicts that a merge queue running the same tests cannot?
Mechanism: the detector names pairs (changed symbol, reader); a trace of the combined run decides whether any
passing test ran the reader into the changed symbol; uncovered pairs lead to one targeted test request.
Baselines: the merge queue; the same protocol with suspicion dropped after a compatible run; asking for an
extra test on every pair regardless of suspicion.
Measure: conflicts caught that agent-visible tests miss, false requests on controls, extra tokens and time.
Drop if: it catches no more than the blanket request at equal cost, or requests on controls are as frequent as
on conflicts.
Literature check (same day): the ingredients are published. ConflictLens (SEKE 2025) already shows that targeted
test generation beats untargeted, so that is not our claim. The claim left open is the clearing rule: a suspicion
stays open until a passing test has executed it on the merged code.
Test it first without agents: how often does each rule clear a true conflict that the visible tests miss? Drop R6
if most such conflicts were in fact executed. ledger-filed-periods inspired the idea and never counts as evidence.
**The first definition failed on development data (same day).** "A passing test ran the reader into the changed
symbol" cleared 3 of the 3 true conflicts that could be traced, including the inspiring one: the tests ran both
functions but never triggered the changed behaviour. Six fixed rules are now compared, two of them designed after
seeing this (changed lines executed under the reader; changed outcome observed by the reader). The choice is made
on development data by a criterion written first, and every rule is scored once on blind and held-out cases.
**Outcome on development data (2026-12-26): no coverage-based rule was adopted.** Only "always clear" kept needless
open suspicions within the pre-written limit of 0.30, and it cleared 19 of 19 suspected true conflicts whose revealing
tests were removed. The choice is fragile: it hangs on 4 of 8 suspected controls that have only tests as readers, and
on the convention for them, which was fixed when the benchmark agent already knew its effect. Of the 19
conflicts, a remaining test ran the pair in 3 and did not in 5; 7 could not be traced, and 4 had only tests as
readers. The low clearing rates of the other rules therefore mostly reflect missing or untraceable execution, not good
judgement. All six rules are still scored once on blind and held-out cases.
Limit known in advance: an executed interaction can still be wrong if the test asserts nothing about it.

## Order and evidence rules

(Order superseded by the revision above.) R1 and R4 come first: they need no model calls, so sample size is limited by CPU time and not by the
4 USD live budget. R3 reuses existing benchmark runs. R2 depends on good runtime traces.

Tuning uses development cases only. Held-out cases are scored once. Negative results are reported.
Whether this becomes a publishable paper depends on those results and on peer review.

## Improvement round before the freeze (2026-12-26)

Reason: the development pilot (8 cases, one seed) tied Helix with C8 at 0.88 completion, for about twice the
tokens. On small repositories both run the same tests on the merge, so detection quality alone cannot separate them.
The freeze is on hold and the blind and held-out cases stay unscored until the improved version is final.

Candidate directions, to be judged on development data:
- **I1 Cost.** Find where C7's extra tokens go and remove them. Target: no more tokens than C8 at equal completion.
- **I2 Witnesses.** For a suspected pair, replay the reader's recorded inputs on base, each side and the merge, and look
  for behaviour of the merge that neither side has alone. Give the agents the concrete input and both outcomes. This
  aims at conflicts that every visible test misses, where C8 has no signal. No model is needed for the replay.
- **I3 Scale.** Many concurrent agents: number of test runs and time to name the culprit, against testing every merge.

Rules: headroom is measured first; a direction with no headroom is dropped. Success criteria are written before each
comparison. A scored blind set is never used for tuning; a further version needs new unseen cases. Every version that
was evaluated is reported, including the unfavourable ones.

### Decisions after the literature check (2026-12-26, see `research/novelty-check.md`)

- **I1 Cost: do it, claim no novelty.** Report USD and uncached tokens beside total tokens (pilot: 2.13x tokens, 1.42x USD).
- **I2 Replay of unchanged inputs: on hold.** With both sides' own tests, 21 of 22 development conflicts already fail on
  the merge, so replay has almost nothing to find there. SMAT already does the detection part.
- **I3 Scale: no contribution of ours.** Risk-aware batching is published. At most a small simulation.
- **I4 Runtime links in the genome: build.** On an unseen package 58.6% of direct calls were missing from the graph.
- **S1 Both authors as oracle: pilot.** For a suspected pair, run a concrete probe on the merge and ask each author
  separately, seeing only its own side, what the result should be. Both agree with the merge: clear. Both agree with
  each other against the merge: conflict, with the missing assertion. They differ: escalate with the disagreement.

**S1 pilot, criterion written before any run.** Development cases only, with the tests that reveal the conflict removed;
`ledger-filed-periods` is reported apart. Baselines at equal or lower cost: (a) one judge that sees both tasks and both
patches; (b) one writer that sees both and writes a test with its assertion. S1 goes on only if its balanced accuracy
on conflicts against controls is at least 0.10 above the better baseline, and its false alarms on controls are no more
than 0.20. Otherwise S1 is dropped and reported. Cap for the pilot: 0.40 USD, inside the total cap of 4.00.
The likely failure is that both authors are the same model and make the same mistake.

### Decisions after the headroom analysis (2026-12-26, development data)

- The pilot tie had two artefacts: C8's one failure came from the harness (fixed), C7's from a race in the manager. With
  both removed there is no sign of a completion advantage of C7 on small pairs with fast suites, and none is expected.
- **I1 lean client.** The context package causes about half to three quarters of the extra tokens with no visible
  benefit. It becomes a tool that an agent may call. One notice per conflict, sent only once the change can be merged
  into the agent's tree. Intentions are taken from observed edits instead of a declared plan.
  Pass mark, written before any run: on the 8 pilot cases plus 8 further development cases, mean USD and mean total
  tokens at most 1.10 times C8, with no more failed cases than C8. The old C7 stays in the report as version 1.
- **I2 replay: dropped** (0 of 1 hidden conflict reachable; no reader differed in the other 21). Generated inputs only
  if the real-merge study shows that such gaps are common.
- **I3 scale: build a replay prototype without a model.** An engineering result, not a novelty claim. Streams of
  4, 8 and 16 concurrent development changes per repository. Baselines: test every merge, and a queue that batches and
  bisects, with the batch size tuned in its favour. Measures: test executions (suite runs and test time), time to land
  under a declared suite duration, time to name the culprit pair, and bad changes that reach the trunk.
  Pass mark, written before any run: at 16 changes, at least 25% less test time than the best baseline, with no more
  bad changes on the trunk. The result must also be shown for the share of conflicts at which the advantage ends.

### S1 dropped; next candidate W (2026-12-26)

**S1 failed both parts of its pass mark** on development data (`research/s1-pilot.md`): balanced accuracy 0.70 against
0.95 for each baseline, false alarms 12 of 22 controls. Reason: an author who does not know of the other change cannot
judge it. The part "+0.10" could not have been met with baselines at 0.95; the false alarms fail on their own.

**W, suspicion-guided witness tests.** The detector names a pair; one cheap model call writes a test with its
assertion for that pair; the sandbox runs it on the merge; a failing test is the evidence sent to the agent. The
writer is known work (ConflictLens). Seen before writing this: given the pair, the writer flagged 19 of 19 suspected
conflicts and 1 of 8 suspected controls, with every existing test hidden.
What is unknown, and decides whether our system adds anything: does the writer need the detector?

Study W1, criteria written before any run without a pair. Arms on the same development cases: the judge and the writer
without a pair, against those with the detector's pair (cases without a suspicion count as "no conflict"). Study W2:
streams of 8 and 16 concurrent changes in one repository, with cost and recall per stream, for (a) the writer on every
pair, (b) one prompt with all patches, (c) the writer only on pairs that the detector suspects.
- W is built if in W2, at 16 changes, (c) costs at most half of the cheaper of (a) and (b) that reaches the recall of
  (c) within 0.05, with no more false alarms per stream.
- If the arm without the detector is as good and as cheap, the paper says that the static detector is not needed there,
  and the product uses the simpler design.
- Cap for W1 and W2 together: 0.35 USD.
The planned main evaluation must shrink to fit the total cap of 4.00 USD; the cap does not move.

**Correction to W2, made before its results (same day).** The comparison with every pair was too weak: a queue needs one
check per landing change, so 16 calls at 16 changes and not 120. Added arms: (d) one writer call per landing change
against everything landed since its base; (e) pairs that share an identifier or a file. Stricter criterion: (c) costs at
most half of the cheapest arm whose recall is within 0.05 of the best arm; its own recall is no more than 0.05 below the
best arm; no more false alarms per stream. If (d) is as cheap at equal recall, the static filter is dropped.

**Where a contribution may still lie** (`research/novelty-check.md`, "Direction W"; no part is a new method):
- **W-b** A failing witness test, returned to a coding agent for a conflict that no existing test reveals, raises combined
  completion over the merge queue and over the judge's written reason alone. Does not need the detector.
- **W-c** When does static analysis still help, by repository size, number of changes and hidden tests? Publishable
  whatever the outcome, but it needs real repositories of clearly different sizes, and more than one model.

### W: the static filter is dropped, the simple design is adopted (2026-12-26, development data)

Study: `research/w-study.md`. 13 streams of 16 changes, 19 conflicting pairs, all existing tests hidden, one cheap model,
one sample per arm. One prompt with all patches found 16 of 19 with no false alarm for 0.0018 USD per stream; the writer
on the detector's pairs found 15 of 19 for 0.0042; one call per landing found 16 of 19 for 0.0141. The filter fails all
three parts of its criterion; the cost part is the solid one. Without a stream, the judge needs no pair (0.98).
Easy cases: most repositories fit into a prompt many times over, and 10 to 14 changes per stream are harmless generated
ones. This says nothing about repositories that do not fit into a prompt.

**Decision.** Build the batch witness check as an optional part of the product: one prompt over the open changes names
suspicious pairs and writes a test for each; the sandbox runs each test on both branches and on the merge.
- Opt-in, because it sends source code to a model provider. Everything else keeps working without a model.
- A witness counts only if it passes on each side where it can run and fails on the merge. It is labelled as written by
  a model. It never replaces the existing tests, and it is never called proof.
- The static detector stays for use without a model and for repositories that do not fit; that second role is untested.

**Next, in this order.** (1) The lean comparison (I1), which also shows for free how often C8 lands a conflict that no
agent's test revealed. (2) W-b, only if such gaps occur: lean Helix with witnesses against C8 and against the
judge's written reason alone, graded by hidden tests. (3) W-c on real repositories of clearly different sizes.

**Threshold for W-b, written before the lean comparison runs.** Count for C8: conflict runs (10 cases, 3 seeds) that
"landed unnoticed", as defined in `benchmark/README.md`.
- At least 3 of 30 runs, from at least 2 different cases: W-b runs on the natural patches of the agents.
- Fewer: these cases do not show that such gaps arise naturally. W-b then runs only if the real-merge study finds such
  conflicts in real projects, or on cases constructed for the purpose and labelled as such, with no claim about frequency.
- Either way the share is not an estimate for real projects, and 0 of 30 would not show that such conflicts are rare.

### The product's witness check finds less than the study (2026-12-26, development data)

The product accepts a witness only if it does not fail on either side alone. Replayed on the study's recorded tests, arm
(b) falls from 16 of 19 to 13 of 19 pairs, still with no false alarm; the other arms lose five of six false alarms. The
rule was adjusted once after a first replay. **0.84 must not be quoted for the product.**

Study W3, criterion written before the run: the product's own prompt, rule and one repair, once, on the same 13 streams
of 16 changes. It is accepted if it finds at least 15 of 19 pairs with at most 1 false alarm in all streams. Otherwise
its recall is reported as measured, and the prompt may be changed once more on development data, with every attempt
reported. Cap: 0.10 USD. The run starts after the lean comparison, and its numbers are not a test on unseen data.


### Engine on a second unseen package: pint (2026-12-26)

Engine ad1d120b (= f22fb4cb, hashed another way), unchanged since networkx guided its last corrections. File:
`research/results/engine_accuracy_pint_7files.json`. One run, 7 of 16 chosen test files (those under 50 s traced; the rule was
set after two runs hit the time limit and before any engine result was seen). 292 tests passed, 82 were skipped.

- Direct calls missed: 125 of 575 (21.7%). By cause: implicit protocol methods 48, functions through a value 27,
  methods 19, constructors 17, properties 14.
- `tests_for` returned 1,066 of 1,933 function-test pairs (55.2%); for 97 of 362 functions it returned no test at all.
- Resolver links right: 563 of 577 judged (97.6%). Heuristic links right: 63 of 157 (40.1%).
- Changed functions not noticed: 0 of 7,757 mutants. Reformatting alone was reported as a change for 89 of 2,718 symbols.

**Networkx (10.7% missed, 96.5% of tests returned) must not be quoted as the figure for unseen code:** it had guided
corrections. Pint is the first clean measurement. Its coverage is thin, because the files on quantities, units and
contexts are left out. The engine is not changed in response before mpmath has been measured with the same version.

### I3, many agents and slow suites: failed its pass mark (2026-12-26, development data)

Mark, written before: at least 25% less test time than the best baseline at 16 changes, with no more bad changes on the
trunk. Result for the pre-declared policy: **8.7% [95% interval -2.5, 19.7]**, no more bad changes. It is not built into
the scheduler. Details: `research/i3-queue.md`. Times are simulated; outcomes come from executed suites.

- A perfect detector would bring that policy to 24% before analysis time, so the policy itself is the limit.
- RG-new (21.6% [8.0, 34.1]) was designed after partial results on the same streams. It is a hypothesis, not a result.
- Without conflicts there is nothing to save, and analysis makes Helix 16% worse. With short suites it is far slower.
- In a synthetic model with 400 tests, running first the new tests that another change can affect saves 26 to 33% with no
  detector. This is the simpler explanation to beat.

Decision: no saving is claimed. A confirmation needs RG-new against its detector-free twin, with the design fixed first,
on repositories not used here. Separately, source reads in the detector are to be cached (about 26 Git processes a pair).

Measurement change (after the 7-file pint result, before any mpmath result): each test file now runs in its own process.
mpmath timed out because its failing tests leave the global precision changed, also without tracing. This makes it
possible to use all 16 files first chosen for each package; files over 540 s traced are dropped and listed. The script
gives unchanged figures on `referencing`. Both runs are reported for pint, and the 16-file run is the main one.

### Engine on a third unseen package: mpmath (2026-12-26)

Engine ad1d120b, unchanged. File: `research/results/engine_accuracy_mpmath.json`. 15 of the 16 files first chosen
(`test_format.py` exceeded 540 s). 222 tests passed, 14 failed, 1 was skipped; failing tests count in the trace.

- Direct calls missed: **1,802 of 3,332 (54.1%)**. Operators and other implicit protocol methods 1,062, constructors 213,
  methods 175, functions through a value 128, nested functions 118, properties 106.
- `tests_for` returned 5,170 of 8,194 pairs (63.1%); for 252 of 631 functions it returned no test.
- Resolver links right: 1,250 of 1,267 judged (98.7%). Heuristic links right: 342 of 544 (62.9%).
- Changed functions not noticed: 0 of 5,940 mutants. Reformatting alone reported as a change: 76 of 2,328 symbols.

Reading, before the 16-file pint run: static links are precise where they exist, but on code built on operator overloading
and run-time classes they miss about half of the calls. Selecting tests by static links alone is therefore not safe there.
Next: use recorded test runs as links (built, not wired in) for what static analysis cannot see, measured on a package that
has not been looked at. Whatever is tuned on pint or mpmath from here on makes them development data.

### pint, all 16 files (2026-12-26): the main run

`research/results/engine_accuracy_pint.json`, engine ad1d120b. 2,240 tests passed, 89 skipped, no file timed out. It
replaces the 7-file run as the figure to quote, and it is worse:

- Direct calls missed: **1,634 of 3,343 (48.9%)**; 7-file run 21.7%. Operators and other implicit protocol methods 866,
  constructors 330, properties 163, methods 154, nested functions 72, functions through a value 49.
- `tests_for` returned 24,687 of 59,460 pairs (**41.5%**); for 221 of 1,087 functions no test.
- Resolver links right: 1,745 of 1,765 (98.9%). Heuristic links right: 343 of 729 (47.1%).

**To quote for unseen code: about half of the direct calls are missed (pint 48.9%, mpmath 54.1%), links marked RESOLVER
are 98.7 to 98.9% right, and no changed function goes unnoticed (0 of 13,697 mutants).**

### Improvement E1: links from recorded test runs. Criteria written before the work

Idea: a traced test run sees the calls that static analysis cannot. The verifier already traces runs for coverage; it is
to record caller and callee as well, and the engine adds them as RUNTIME links.
Scoring links on the tests that produced them proves nothing. Therefore: split the test files of a package at random into
two halves (seed 0, stratified by nothing), take links from half A only, and measure on the calls and tests of half B.

Accepted and switched on by default if all hold:
1. On a package not looked at so far (sympy, 16 test files drawn with seed 0 from those that run in under 540 s), direct
   calls missed on half B fall by at least half of the static share.
2. Links marked RESOLVER keep their precision, and RUNTIME links are never presented as static ones.
3. On the development cases the detector finds at least 20 of 22 conflicts with at most 8 of 22 false alarms.
4. Recording makes a traced run at most 25% slower, and no additional run is started for it.
5. After an edit to the caller, the callee or a class involved, a stale link is marked as such, and it never hides a
   static finding.
If 1 fails, it stays off by default, and the result is reported. pint and mpmath are development data from now on.

### Lean Helix against the merge queue (C8): failed its pass mark (2026-12-26, development data)

48 pairs per arm, claude-haiku-5-5, from one fixed copy. Mark: tokens and USD at most 1.10 of C8 **and** no more failed pairs.

| | Lean C7 | C8 | Ratio |
|---|---|---|---|
| Failed pairs | 10 | 6 | not met |
| Tokens per pair | 53,206 | 60,319 | 0.88 (0.76 to 1.02) |
| USD per pair | 0.00394 | 0.00422 | 0.93 (0.88 to 0.99) |
| USD per completed pair | 0.00498 | 0.00483 | 1.03 |

Part of the saving comes from rework that was needed and skipped. Three of C7's failures come from a product defect: a full
run leaves out new test files outside the configured `testpaths`. Without that case, chosen after the fact, it is 7
against 6, still not met. The comparison is **not** repeated after the fix. No advantage is claimed on small pairs with fast suites.

Threshold for W-b on natural patches (C8 lands at least 3 of 30 conflicts unnoticed, from 2 cases): **not met, 1 of 30.**
W-b now depends on the real-merge study.

### New hypothesis T1: weakened tests

All four unnoticed landings of `bots-batched-events` (C7 three, C8 one) came with a test rewritten to accept the wrong
behaviour. A gate that runs the final tests cannot see this. Helix keeps what a merge queue does not: who wrote a
test, for which task, and how it read in every earlier proposal.
Rule T1: when a change edits or removes a test that another transaction brought, or one that it had itself proposed
earlier, run the earlier version on the final tree. If it fails there, say so and ask its author or a person.
It was found on this case, so this case is not evidence for it.

Step 1, free, criterion written before looking: apply T1 to all recorded live patches of every earlier run except
`bots-batched-events`. Go on only if (a) it fires on at least 2 further landings that the hidden tests call wrong, from at
least 2 cases, or no such landing exists to be found, and (b) it fires on at most 10% of the landings that the hidden tests
call right. Step 2, only then: new cases, written by an agent that does not know the rule, against C8.

### T1, weakened tests: stopped after step 1 (2026-12-26)

96 rebuilt runs, all from the lean comparison; 53 other runs have no stored patches. Without `bots-batched-events`: 10 wrong
landings, and T1 fires on none of them; it fires on 7 of 80 right landings, all seven false alarms on inspection.
Criterion (a) could be read as met, because no wrong landing contained a rewritten test. It is read strictly here, against
the hypothesis: wrong landings existed and the rule found none. Step 2 is not started, and nothing is built.
Unverified observation: in `bots` the expected behaviour changed, in the false alarms only the setup did. Testing that
distinction needs its own criterion and new cases.

### W3, the product's witness check with a real model: met its mark (2026-12-26, development data)

Mark: at least 15 of 19 pairs, at most 1 false alarm. Result: **16 of 19, 0 false alarms in 1,541 pairs without a
conflict**, 0.0024 USD per stream of 16 changes, one run, claude-haiku-5-5. This replaces the replay's 13 of 19; the
product's prompt states the acceptance rule. The three misses are pairs the model did not name. The repair was never used.
Reported with it: five accepted tests skip themselves when the other feature is absent, so "passes on both sides" is not
stronger evidence than "one-sided". With these guards removed after the fact it is 15 of 19. The prompt idea was
developed on these streams, so none of this is recall on unseen code.

### W4, the same check on unseen repositories: rules written before the sealed cases are opened

- Data: the held-out and the blind cases, opened once, at the freeze. Streams are built as in W2 (16 changes, all existing
  tests hidden) by a script fixed beforehand. Blind and held-out are reported separately; blind is the main result.
- Version: the product as in W3. No change to prompt, rule or model after this point, except a defect that stops it running.
- Arms: (1) the witness check; (2) the same request, asking only for the names of conflicting pairs, no test. Arm 2 tests
  whether running a test is worth anything over the model's word. The detector and the merge queue are scored on the same
  streams for comparison; with the tests hidden the queue finds nothing by construction, and that is said where it is shown.
- Main figure: pairs found with guards removed (a test that skips itself when the other feature is absent is run without
  that condition). The figure with guards is given beside it.
- Mark on blind: at least 60% of the conflicting pairs found, at most 1 false alarm per 100 changes, **and** fewer false
  alarms than arm 2 at no more than 10 points less recall. If only the last part fails, the check is reported as working
  but without a shown benefit over asking the model.
- Cost: at most 0.25 USD. One run; intervals are resampled by repository.


### R4, real merges: interference is rare and clustered (2026-12-26)

20 PyPI projects, 437 merges replayed, 381 usable. Interference that a project's own tests reveal: 12 of 381, 3.1%, project
bootstrap 0.0 to 9.0%; 11 of the 12 are from one project on one day with one cause, and the twelfth is doubtful. In the 122
merges where nothing failed on either parent: 0 (Wilson, up to 3.1%). Replaying recorded merges instead of automatic ones would have
missed all 11, because people repair them in the merge commit. This is not a rate for unreviewed parallel agents.

The detector is not shown to be useful here: some finding on 34% of the 365 harmless merges it could score, risk at least 0.5
on 14%, none of its findings names the real cause, and file overlap flags 11 of the 12 positives. Defects found: a crash on
5 of 437 merges, one false finding of status `detected` (a moved and re-exported class), and slow reading of large repositories.

Consequence for W-b: conflicts that tests reveal are caught by a merge queue. Whether real merges also hide conflicts that
no test reveals is unknown, here and as far as we have found in the literature we read. The witness check can look for them.

### W5, conflicts that no test reveals in real merges: rules written before any request

- Sample: 100 of the usable merges whose suite shows no interference, drawn with seed 0, at most 10 per project.
- The product's witness check as in W3 and W4, on each merge as one pair (both parents' changes, titles from the merge's
  commits), size limits as shipped; merges that do not fit are counted, not replaced. Public code only.
- Every accepted witness is read by hand against the later history: is it a real defect, a deliberate change that the test
  objects to, or a wrong test? Two agents read independently and without seeing each other's label; disagreements are
  reported. A later commit that repairs exactly this is noted as outside evidence.
- Report: accepted witnesses, share judged real, their projects, cost. No success mark: this is a measurement. The claim
  "finds conflicts that tests miss in real merges" is made only for at least 3 real defects from at least 2 projects.
- Runs after W4, at most 0.45 USD, within the common cap.

### W4, amendments before the freeze (2026-12-26; no sealed case opened, no request sent)

A review of the design found weaknesses. These points replace the ones above:

1. Every case is in exactly one stream, at most 8 changes from cases per stream; "as in W2" would have lost half the conflicts.
2. Mark on blind: at least 60% of the conflicting pairs without guards, and **at most 1 false alarm in all blind streams**
   (instead of 1 per 100 changes). Blind has 13 labelled conflicts, so 60% is 8 of 13 with an exact interval of 0.32 to 0.86.
   The interval is always printed. "At least 60% on unseen code" is claimed only if its lower limit exceeds 0.60.
3. The comparison with arm 2 is judged on blind and held-out together: fewer false alarms, at most 10 points less recall.
   Missing that is reported as "no benefit shown", which is undecided and not equality. Arm 2 gets the same material and must
   give a concrete use with the correct and the combined result, so that it is not a weak opponent.
4. The sentence that the merge queue finds nothing was **wrong**: existing tests caught 3 of 19 pairs in the W3 streams, and
   with both sides' own tests a queue catches all 19. Both figures are reported beside the check.
5. Cap 0.35 USD instead of 0.25, so that the held-out part cannot be cut off.
6. Held-out shares repositories with development and is also scored without them; blind is also scored without `clinicq`
   and `tidewatch`, which overlap. Every false alarm is read by a person or an agent; the count does not change.

**What W4 can show even at its best:** that a model finds such conflicts on unseen small repositories when tests are missing.
A queue that has both authors' tests finds them too. Whether tests are missing in practice is the question of W5.


### W5, amendments before any request (2026-12-26)

Correction to R4: one Alembic merge could not interfere (one parent already contained the other change), so the figure is
12 of **380**, 3.2%, instead of 381. No conclusion changes.

A dry run with a scripted model on all 100 sampled merges found weaknesses. These points replace or complete the rules:

1. Product fix before the freeze: changes share the room in the prompt, so that a large one cannot push out a small one (it
   left 12 of 100 merges unasked). Prompts in which everything fits must stay byte for byte as in W3; this is tested.
2. "Does not fit" means that nothing was asked. Merges asked without a source patch or a relevant file are counted apart.
3. Real commits have titles and no task text, so more "deliberate change" labels are expected. The merge commit's own
   message is withheld, because it was written afterwards.
4. Readers may answer "cannot tell"; the later history of recent merges is short. A witness that fails at the merge and
   passes at the latest commit is supporting evidence, not proof.
5. Results are given with and without guards. The merge that cannot give a witness stays in the sample and is counted.
6. It measures precision only. Finding nothing would not show that such conflicts do not exist.
7. The two readers are of the same model family, and the code may be in the training data. The claim (3 real defects from
   2 projects) additionally needs a person to confirm each of them; until then it is worded as "judged by two agents".
8. Cap 0.60 USD instead of 0.45, since the estimate reaches 0.51 and a cut would lose part of the sample.
9. In 70 of the 88 merges that would be asked, a relevant source file is left out for size. This limits what can be found.

Disclosure for the detector's re-scoring: its owner was given two minimal reproductions that came from these merges, without
the merges' names. The second one resembles the merge behind the one false `detected` finding.

### E1, interim note before sympy is scored (2026-12-26, preliminary development figures)

On the split halves the recorded links cut the missed calls by 38% (pint) and 39% (mpmath; first written as 39% and 41%, corrected from the stored figures); criterion 1 asks for 50%, so it
will probably be missed. The criterion is not changed. Separate static fixes, found by looking at the pint and mpmath misses,
bring the missed share on all traced files from 54.1% to 29.3% (mpmath) and, on a subset of files, from 38.4% to 17.5%
(pint). Both packages are development data now; sympy decides what holds on unseen code, with and without links.

### Freeze 1 (2026-12-27)

Source hash 922b62282299094f (all .py files under src, sorted, shasum of shasums); archive `benchmark/results/frozen-src-922b62282299094f.tgz`. genome
36e0a342, verify 2c0992f4, conflict 4c58f646, transactions 9b9e056a, witness a9e8f446; links from recorded runs built in and
off. All 67 test files pass on this copy, with 56 UI tests, lint and type checks. From here every reported evaluation uses
this copy. A defect found later is reported and does not change these figures.

### E1, measurement rule tightened before sympy is scored (2026-12-27)

The 540 s limit per test file is wall-clock time. On a busy machine slow files drop out and distort the result: a pint run
showed a fall of 76% where all files give 38%. Therefore: the sympy sample is fixed first (the first 16 files of the seeded order
that finish within 540 s traced), it is then scored with a much higher limit, and the script refuses a result if any file
of either half is lost. No sympy figure existed when this was written.

### Blind and held-out, scored once: the detector does not generalise (2026-12-27, freeze 1)

Blind (8 repositories, 13 conflicts, 11 compatible pairs): the detector reports 9 of 13 and 8 of 11, AUROC **0.45**
[0.23, 0.70]. Held-out: 14 of 19 and 12 of 17, AUROC 0.60 [0.55, 0.87]. Development had 0.86. **H5 is refuted.** The fall points
to rules fitted to the development cases. A merge queue with both authors' tests finds all 32 and blames nothing, nearly by
construction; with the older tests only it finds 1 of 32. Our own verifier confirms the same 32 and blames nothing.
Rule R6 (`pair`) is dropped under D1; `always` stays.

Decisions:
1. No claim that static analysis predicts conflicts. The detector stays as a ranking of where to look. No product decision
   may rest on a suspicion alone; notices must say "possible" and name the use, and the false alarm rate goes into the docs.
2. The paid comparison of C7 and C8 on blind is not run: the free replay gives no reason to expect an advantage, and the
   money is better spent on W5 and on a second model.
3. Blind and held-out are used up. A changed detector needs new unseen cases, written by someone who has not seen these.
4. What remains as a candidate for an advantage is the witness check when nobody wrote a test for the clash: with older
   tests only, a queue finds 1 of 32.

### W4, the witness check on unseen repositories: mark met, no benefit over the model's word shown (2026-12-27, freeze 1)

| | Blind, of 15 pairs | False | Held-out, of 21 | False |
|---|---|---|---|---|
| Witness check, guards removed (main figure) | **14** (0.68 to 1.00) | 0 | 18 (0.64 to 0.97) | 2 |
| Arm 2, the model names pairs, nothing runs | 15 (0.78 to 1.00) | 0 | 20 (0.76 to 1.00) | 3 |
| Detector | 7 | 26 | 10 | 39 |
| Queue, existing tests | 2 | 0 | 0 | 0 |
| Queue, both authors' tests too | 15 | 0 | 21 | 0 |

- Blind mark met. The allowed claim, "at least 60% on unseen code", is always given with the figure without the two
  overlapping repositories: 8 of 9, interval from 0.52, for which the claim is **not** allowed.
- Arm 2 on both splits: 35 of 36 against 32 of 36, 3 false alarms each. **No benefit of running tests is shown.**
- Counting three blind pairs with one common cause once: 12 of 13, lower limit 0.64. More guards found by hand make held-out 16 of 21
  with 1 false alarm. Two of the three false pairs of arm 2 on held-out are real conflicts that no case test covers.
- Easy streams: most changes are recognisable filler, only 76 of 1,410 blind pairs are between two real changes. Small cases,
  written by the same model family. One run, 0.153 USD for both arms.

**What this supports:** where the authors' tests for a clash are missing, one cheap request finds nearly all conflicts in small
unseen repositories, which neither static analysis (7 and 10) nor older tests (2 and 0) do. **What it does not support:** that
this beats a queue with both authors' tests, or that executing a generated test adds accuracy.

### W5, second amendment (2026-12-27, after W4 was known, before any W5 request)

W4 leaves open whether running the test is worth anything. Real merges are large and mostly harmless, so false claims should
be commoner there. Added: arm 2 on the same 100 merges with the same material. The readers get every pair named by either
arm, in random order, without the arm and without the outcome of the test. Measured: the share judged real among (a) accepted
witnesses, (b) claims of arm 2, (c) claims of arm 1 whose test was rejected. Running is called useful if (a) exceeds (b) by at least 20
points with an interval above 0 (resampled by project); otherwise "not shown". Cap for both arms 0.95 USD, common stop 3.60.


### W5, result: nothing found in 100 real merges (2026-12-27, freeze 1)

Accepted witnesses: **0 of 100** (99 could give one; exact upper limit 3.7%, too narrow because merges cluster). Arm 2 named one
pair. 0.645 USD for both arms. The claim "finds conflicts that tests miss in real merges" is **not** made, and running against
asking stays "not shown". The flood of false claims that I expected from arm 2 did not come. In 83 merges a relevant file did
not fit into the prompt, so the zero may mean "none there" or "not seen".
One entry without a test, whose reason says that the changes do not interact, is not counted as a claim (decided after
seeing it). Deviation: with a single claim there is nothing to rate blindly, so instead of two readers its scenario is
executed on both sides and on the merge.

Detector re-scored on the 437 merges: findings on 33.2% of harmless merges (33.8% before the fixes), no crash (5), no false
`detected` (1). It gives no evidence of predicting interference in real merges.

### W6, positive control for W5: rules written before any conflict is planted

Question: does the check see a conflict in a merge of real size?
- Planted: 20 merges drawn with seed 1 from the W5 sample, at most 2 per project. An agent that knows neither the prompts nor
  the results adds one conflict to each: a small behaviour change to side A and a new or changed use to side B, both of a kind
  that occurs in practice, in files that the merge touches or that are near them. Each side passes the project's
  tests alone, the merge still merges cleanly and passes them, and a hidden test for each side passes on its own side and one
  fails on the merge. It also writes 10 harmless twins: the same two edits made compatible.
- Natural: the 12 merges with interference from R4, reported apart; 11 share one cause.
- Both arms as in W5, product as frozen, one run. Main figure: planted conflicts found, by arm, with exact intervals and by whether the
  files concerned were in the prompt. False alarms on the twins.
- Reading, fixed now: at least 12 of 20 found by arm 1 means that the zero of W5 is informative, and the upper limit for such
  conflicts is given as W5's limit divided by the lower limit of the sensitivity. Fewer than 6 means that the check does not
  work at this size, and this is said next to every W4 figure. In between: undecided.
- Cap 0.40 USD, common stop 3.60. The planted conflicts are constructed, so the sensitivity holds for this kind only.

### E1 on sympy: the frozen engine does not finish (2026-12-27)

The measurement was stopped after 1 h 52 min in the first step after recording. A separate snapshot of sympy (freeze 1) had
not finished after 100 s; its stack is deep in the new evaluation of operator results in `genome/linker.py`. This is a defect of
the static fixes that came with E1, found on the first very large package. No accuracy figure exists.
Rule: the defect is fixed by a bound on the work, developed on made-up code. sympy may be used to measure time and memory, not
accuracy. Graphs of the packages measured so far must stay the same, or every difference is listed. Then sympy is scored
once with the fixed version (freeze 2), and the report says that freeze 1 did not finish. The blind, held-out, W4 and W5 results
belong to freeze 1 and are not repeated.

### W5, addendum: the one pair named by arm 2 is a real failure (2026-12-27)

`tabulate([[1]], headers=["True"], maxheadercolwidths=2)` works with side A alone, cannot be called on side B (no such parameter), and
crashes on the merge of 2022-06-22 (Tabulate `34dec68b`). It still crashed just before a commit of 2026-03-04 and works after it.
Reproduced twice, by the agent of the study and separately by the lead session. With an ordinary header nothing goes wrong.
- One case on a rare input, not a rate, and below the claim's mark (3 defects from 2 projects). That the header should be wrapped
  is our reading; a person has to confirm it. The model may know the public code or its repair.
- **Arm 1, the product's check, had the same material and missed it.** So its zero contains a known miss.
- The comparison of running against asking stays "not shown", but what there is favours asking.
- To consider after W6, as a new idea with its own criterion and unseen merges: ask for pairs first, then write and run a test
  only for the pairs named. Nothing is changed before W6 is scored.

### Freeze 2 (2026-12-27): only the engine repair

Source hash `43e79098d3c274f5`, archive `benchmark/results/frozen-src-43e79098d3c274f5.tgz`. Differs from freeze 1 only in
`genome/engine.py` and `genome/linker.py`. Reported by the engine's agent: graphs of the six packages identical to freeze 1, tests of
genome, verify, conflict, context and transactions pass, sympy's first snapshot 135 to 162 CPU seconds.
Cause: values from outside the repository kept their whole history of operators in their name, which doubled at every branch.
Said with the sympy score, whatever it is: freeze 1 did not finish; in 766 of 1,561 files a limit was reached, so some calls there
are unknown; sympy was used for time and memory during the repair, and its edges were counted, but its accuracy was not measured.
An edit costs about 90 s by default at this size, 6 to 20 s for most edits with `incremental_link=True` (off by default).

### W6, result (2026-12-27, freeze 1)

| | Product's check | Asked only |
|---|---|---|
| Planted conflicts, of 20 | **20** (0.83 to 1.00) | **20** (0.83 to 1.00) |
| False alarms, 10 twins | 0 (0 to 0.31) | 0 (0 to 0.31) |
| Natural conflicts, of 12, 11 with one cause | **0** (0 to 0.26) | **0** (0 to 0.26) |

Mark met: the check works in merges of real size, for small explicit conflicts whose edits are in the prompt. W5's zero then limits
conflicts **of this kind** to about 4.4% of merges (too narrow, merges cluster). It says nothing about conflicts that arise by themselves:
none of 12 found, and the Tabulate failure missed by the product's check. With guards removed 18 of 20. Running against asking: no difference.
0.318 USD.

### W7, conflicts that arose by themselves: rules written before any is collected

**Collection, free and automatic.** The authors' own later tests are the witnesses. For a commit F that adds or changes tests: take each
test that passes at F and fails at F's first parent. Go back along the first parents to the first commit where it fails. If that is
a merge M that Git makes without a textual conflict, and the test does not fail on either parent (it passes on at least one; on the other it
passes or cannot apply because something it names does not exist), M contains a conflict that its authors found and repaired later.
- Same test run three times per state; the failure must be of the same kind at F's parent and at M. The automatic merge must fail as well.
- Projects: those of R4 and as many more public Python projects with merge commits as the machine allows, chosen by a rule
  written down first, not by result. Report how many commits, tests and merges were tried, and every reason for exclusion.
- Merges used in W5 and W6 are marked. The 11 Pygments cases of one cause count as one.
- By-product: the number of such conflicts per merge and the time until repair. Only a lower limit, since it needs a later test.

**Scoring, once, paid, only with at least 8 distinct causes from at least 4 projects;** otherwise the collection is reported and no
rate is claimed. Three arms with the same material: (1) the product's check, (2) asked only, (3) asked first, then a test written and run
for the named pairs only. Arm 3 is built and tuned on W3, W5 and W6 material, never on W7, and frozen before W7 is scored. Each natural conflict
gets two control merges of the same project without a known conflict.
- Main figure: conflicts found whose text or test describes the repaired failure, by arm, exact interval; false claims on controls, read
  and executed. Useful: arm 3 finds at least as many as arm 2 and has at least half as few false claims. Otherwise "not shown".
- The model may know public code: report the repair's date for each, and separately those repaired after 2026-06.
- Common stop 3.60 USD.

### E1 on sympy, scored once: criterion 1 missed, the links stay off (2026-12-27, freeze 2)

16 fixed files in two halves, no file lost. Links from half A, measured on half B:

| | static | + recorded calls | + calls and types |
|---|---|---|---|
| direct calls missed | .380 | .212 | **.207** |
| share of the right tests returned (tests_for) | .759 | .929 | .934 |
| returned tests that run the function | .211 | .147 | .145 |

Missed calls fall by **45%; at least 50% was required.** Missed on all seven packages, so `record_calls` stays off by default. The gain
in tests found is real (76% to 93%), paid for with more needless tests; it is reported as an exploratory finding, not as a pass.
Observed types add almost nothing beyond recorded calls (.212 to .207).
Static engine here: RESOLVER edges 97.9% right (3,753 of 3,835 judged), HEURISTIC edges 21% (741 of 3,566).
Limits: files that took over 540 s with tracing are not in the sample, freeze 1 did not finish, limits were reached in half of the files.
The whole-package run crashed in the measuring script (Python's code printer, nesting limit) after the calls were measured and before
anything was printed. The script was repaired, gives the same change-detection figures on referencing, and the run is repeated.

### sympy, whole sample: the static engine on a package it was not tuned on (2026-12-27, freeze 2)

1,532 Python files, 753,362 lines, 16 fixed test files, none lost. First snapshot 137 s.
- Direct calls missed: **38.8%** of 7,047. For comparison, first sight of pint 48.9% and mpmath 54.1% with the older version.
- RESOLVER edges right: 97.4% (4,863 of 4,995). HEURISTIC: 20.9% (1,076 of 5,140).
- tests_for returns 74.6% of the right pairs; 15% of the returned tests run the function.
- Changes: 104 of 82,718 not reported for their function (0.13%). Recounted: five files are skipped as "minified or generated"
  (over 20 kB with more than 400 bytes per line), and they hold at least as many mutants of every kind as were missed. A change there is reported
  for the file, and the choice of tests is marked incomplete (tried on a made-up case), so it is coarse but not silent.
- Reformatting alone: 132 false changes in 29,692 symbols; the ten listed are all "became a property", cause not yet known.
- Signatures were not compared: the script's helper returned nothing for sympy, so there is no figure.
sympy is development data from now on.

### W7 pilot: stopped, no natural conflict confirmed (2026-12-27)

2,645 commits of 20 projects and 257 merges, 9.6 machine hours, 5 tests and 13 merges as candidates, all refused on re-running. 0 per 9.6 h is
below the mark of 1 per 3 h, so this search is not scaled up. The zero is weak evidence: 771 commits gave no usable run with today's
packages, and conflicts repaired inside the merge commit or without a test cannot be found this way. Under the written rule (first parents
only) even Tabulate `34dec68b` would be missed.

### W8, conflicts repaired inside the merge commit: rules written before the count is known

Idea: when Git merges two sides without a textual conflict, the recorded tree normally equals the automatic one. Where it **differs in program code**,
a person changed something by hand while merging. Comparing trees needs no test run, so thousands of merges can be
sifted for almost nothing, and only the few that differ are executed.
- Stage 1, Git only: for every two-parent merge, compute the automatic merge. Keep those that are clean and whose recorded tree differs in
  a Python source file, beyond comments, blank lines, version strings and change logs. Projects from the ranked frame in its order,
  only those with at least 50 merges. Report all counts.
- Stage 2, execution: tests are those of the recorded merge. A natural conflict is confirmed if a test fails on the automatic merge and passes on the
  recorded one, three runs of three, and fails on neither parent: it passes on at least one, and on the other it passes or does not apply.
  "Does not apply" means that a name **or file** the test needs is absent on that side and present in the merge. Packages as of the merge's
  date where today's do not work.
- The case of generated data in Pygments was known when this rule was relaxed, so it is shown apart and does not count towards the mark.
- Limits, fixed now: stage 1 at most 3 hours, stage 2 at most 8 machine hours. **At least 8 distinct causes from at least 4 projects** are needed
  for the paid comparison of W7 (three arms, same rules and marks). Otherwise the collection is reported and the search for natural cases ends.
- Bias to be stated: these conflicts were noticed by the person who merged, so they may be easier than those that slipped through. A model may
  know the public repair. The material given to a model holds the two sides only, never the recorded merge.

### W8, stage 1 and choices for stage 2 (2026-12-27, before any candidate outside the known Pygments controls was run)

320 projects, 155,146 merges, 143,997 clean, **224 with different program code** (152 outside Pygments, 47 projects); about 1 in 940 clean
merges outside Pygments, an upper limit for repairs. Of ten drawn at random, none outside Pygments is an obvious repair, so 8 causes are doubtful.
Accepted for stage 2: one merge per project in turn, by rank, newest first, until 8 machine hours are used; merges before 2021-04-03 also
try packages of that day under Python 3.9; a set of packages works if at least 20 tests and 90% of those that ran pass on the
recorded merge. Merges where one parent contains the other are not run: the automatic merge then equals a parent, so no case can be confirmed.

### Corrections to earlier entries (2026-12-27)

- R4: 380 usable merges and 12 with interference are right (the first entry says 381). Harmless merges that could be scored: 364 with the
  first detector version, 368 with freeze 1 (the first entry says 365).
- The table's "risk at least 0.5" is a threshold of the study; the product announces from 0.45.
- "Missed on all seven packages" (E1): pint and mpmath had no complete official run then. Both are run again with the frozen version 2.

### E1, complete runs of pint and mpmath (2026-12-27, freeze 2, development data)

16 files each, none lost. Missed calls fall by **38.4%** on pint (.159 to .098) and **38.8%** on mpmath (.256 to .157); 50% was required. Share of
the right tests returned: .748 to .978 and .868 to .961. With sympy (45%) and the four other packages the criterion is now missed on all
seven with complete runs. Files: `research/results/engine_accuracy_split_{pint,mpmath}.json`; they replace the earlier incomplete ones.

### W8, stage 2, result: 2 causes from 2 projects, the search for natural cases ends (2026-12-27, no paid request)

All 224 candidates settled in 3.0 of 8 machine hours. Outside Pygments (152 in 47 projects): 42 have the tree of a parent, 73 could not be run,
30 ran without a failing test, 5 were refused, **2 are confirmed**: jsonpatch `30311c16` and parsedatetime `968646f1`. Pygments, apart: 47 confirmed
with the one known cause. The mark was 8 causes from 4 projects, so it is **missed**, and by the rule above the search ends and the paid
comparison of three arms on natural conflicts is **not run**. Whether a model catches natural conflicts stays an open question.
- Changed during the run, after 21 merges: a top-level `tests.py` was not recognised as a test file, so a parent did not get the merge's tests.
  The jsonpatch case was first refused for that reason and is confirmed only after the repair. Its first result is kept in
  `runs-superseded.jsonl`. The 20 earlier merges were not repeated.
- This is no rate of conflicts: most candidates from before 2021 do not run, only conflicts noticed while merging can appear, and a repair without a
  test stays unseen. Files named `*_tests.py` (mkdocs) were still not collected.
- Details: `research/realmerges.md` 6.5; the counts were recomputed from `data/w8/runs.jsonl`.

### M1, testing a merge without repeating what is already known: rules written before any measurement (2026-12-27)

Why: static prediction failed on unseen cases, natural conflicts are too rare to compare models on, and what did find conflicts was testing the
combination. The remaining practical question is what that testing costs. Free: no model is used.
Idea: each side's suite has already run on its own branch. A test's result is **carried over** to the merge if nothing the test used on that branch
differs between the branch and the merge. Only the other tests run. "Used" means functions, module-level code, the test itself and its fixtures,
taken from a recorded run. What cannot be traced (data files, configuration, native code, child processes, changed sets of names or
base classes, new or removed files that an import could find) makes the affected tests, or if unclear all tests, run.
**Not new as a method:** regression test selection is an old field, and Gligoric et al. (CAV 2014, to be checked) treat merges and branches. What may
be reported is a measurement on real Python merges and whether tracking functions is worth more than tracking files.
- Data: the usable merges of R4 (20 projects). Five projects drawn with seed 0 are for development; the other 15 are scored once with frozen code.
  The confirmed merges of W8 and the 32 blind and held-out conflicts are a separate check for missed conflicts; causes are counted once.
- Arms: full suite on the merge; file-level carrying (the strong baseline); function-level carrying (ours).
- Measures: test time on the merge as a share of the full suite, summed and as the median per merge, with intervals by project; the extra time of
  recording on the branches and of the analysis, reported beside it and in one total; tests whose carried result is wrong, after three
  runs to separate flaky ones; conflicts missed.
- **Mark, on the 15 projects:** function-level saves at least 50% of the summed test time, analysis included; at least 20% less time than file-level;
  **no conflict missed**, and at most 1 wrong carried result per 10,000, each one explained. If file-level is as good, the simpler one is
  adopted and we say so. If a conflict is missed, the feature is not offered as a replacement for the full suite.
- Limits: at most 8 machine hours; projects that lose their environment are listed, not replaced. Suites here take under a few minutes, so savings in
  minutes are small; only the share is claimed.

### Correction: E1 on "all seven with complete runs" (2026-12-27)

Only sympy, pint and mpmath have runs that are known to be complete, all with freeze 2. joblib, jsonschema, networkx and referencing were measured
with an older engine (`36e0a342`). None of their measured halves lost a test file, but for the recorded halves that was not stored. The decision does not change: the criterion was set
for sympy, and sympy misses it. The count of 1,561 for sympy includes files of every type; 1,532 are Python.

### M1, result: mark missed, not built into the product (2026-12-27)

283 of 285 merges of 15 projects, scored once with frozen code. Function-level carrying saves **41.8%** of the summed test time (interval by project
4 to 73); 50% was required. It takes 37% less time than file-level (5 to 72). 0 of 86,768 carried results wrong; none of the 4 failing tests in the one merge
with a conflict and none of 34 known conflicts missed.
- **About 35% is the fairer figure:** in the 11 importlib-metadata merges both arms silently dropped one plugin item, found after the freeze.
- One project, more-itertools, carries the result. The median merge is 4% slower, and with recording on the branches nothing is saved in total.
- Decision: not built in. The method is known (Gligoric et al., CAV 2014). Details and the two laptop sleeps: `research/realmerges.md` section 7.
- The last study. The user has since chosen a GitHub project as the goal instead of a paper; no further study is planned.
