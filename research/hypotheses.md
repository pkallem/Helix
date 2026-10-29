# Hypotheses tried, with criteria and outcomes

Status 2026-12-27, morning. The governing text is [../docs/RESEARCH_AGENDA.md](../docs/RESEARCH_AGENDA.md); this is the overview for the paper. The first table is **development data** unless a row says otherwise; the second holds unseen cases and real merges.
"Pending" means that no result existed when this was written. No cell holds an expected value.

All of this happened within two days, in one project, with one small model. Eleven ideas were tried on largely the same 44 development cases. The one that met its mark there (W3) was tested on unseen cases (W4) and met it again, with the limits given below.

**In short:** static detection does not generalise. No advantage over a merge queue was found. A model finds constructed conflicts when tests are missing, but running its tests showed no benefit over asking it. Real merges gave one executed failure and, outside one episode in Pygments, two confirmed conflicts that had been repaired while merging: too few to compare anything on them.

**Versions.** *Freeze 1* is source hash `922b62282299094f`, archived in `benchmark/results/`. *Freeze 2* is `43e79098d3c274f5`; it differs only in `genome/engine.py` and `genome/linker.py` and was needed because freeze 1 did not finish sympy (stopped after 1 h 52 min, with a limit reached in 766 of 1,561 files; the sample counts 1,532 Python files).
Everything in the first table is older than freeze 1.

## Development data, and studies before the freeze

| | Hypothesis | Criterion, and when it was written | Result | Decision |
|---|---|---|---|---|
| Pilot | C7 completes more pairs than C8 | none (cost pilot, 8 cases, one seed) | tie at 0.88; 2.13 times the tokens, 1.42 times the USD. Each side's one failure was an artefact | no sign of an advantage |
| R6 | A suspicion should stay open until a test has run the interaction | Among six rules with at most 0.30 of the suspected controls left open, take the one that clears fewest suspected conflicts. Before the full table | original rule cleared 3 of 3 traceable true conflicts; only "always clear" kept the limit, and it clears 19 of 19 | failed; no coverage rule adopted |
| Refit | Shrunken weights rank better | AUROC and twin score no worse, leaving one repository out. Before scoring | met: 0.875 against 0.861 | **not adopted, against the written rule**, because false alarms rose from 8 to 13 of 22. Decided after seeing it |
| I1 | Lean C7 costs no more than C8 and loses no more | Tokens and USD at most 1.10 of C8, no more failed pairs. Before the variant was written | 0.88 (0.76 to 1.02), 0.93 (0.88 to 0.99), **10 against 6 failed of 48** | failed |
| W-b, step 1 | Agents leave conflicts that no visible test shows | C8 lands at least 3 of 30 conflict runs unnoticed, from 2 cases. Before the runs | 1 of 30 | not met |
| I2 | Replaying recorded inputs exposes hidden conflicts | Headroom first | 0 of 1 hidden conflict reachable; 21 of 22 conflicts already fail with both sides' tests | dropped |
| I3 | Suspicion-guided batching saves tests | At least 25% less test time than the best baseline at 16 changes, no more bad changes landed. Before the prototype | 8.7% (-2.5 to 19.7); a perfect detector gives 24% before analysis time | failed |
| S1 | Each author judges the merge | Balanced accuracy at least 0.10 above the better baseline; false alarms at most 0.20. Before any call | 0.70 against 0.95 and 0.95; 12 of 22 | failed |
| W1, W2 | The detector makes a test-writing model cheaper | See amendment. Before any call without a pair | the model needs no pair (0.98 against 0.91); one prompt 16/19 at 0.0018 USD, detector pairs 15/19 at 0.0042 | failed; one prompt over all changes adopted |
| T1 | A rewritten test signals a wrong landing | Fires on 2 further wrong landings from 2 cases, *or none exists to be found*; at most 10% of right ones. Before looking | 0 of 10 wrong, 7 of 80 right, all false alarms | stopped. By its second half the first part could be read as met |
| Replay | The product's acceptance rule keeps the study's finds | none | 13 of 19, 0 false alarms | led to W3 |
| W3 | The product's witness check works | At least 15 of 19 pairs, at most 1 false alarm in all streams. Before the run | **16 of 19, 0 in 1,541 pairs**; 15 of 19 without guards | met, on streams that had shaped the prompt idea and the rule |
| R4 | How often do real merges interfere? (real data) | none; no ranking below 3 projects with positives. Before any clone | 12 of 380 (3.2%; project bootstrap 0.0 to 9.0%), 11 from one project; recorded merges would show none of these 11 | rate reported, no ranking claim |
| Engine | How complete is the graph? (packages not seen before) | none | direct calls missed: pint 48.9%, mpmath 54.1%; resolver links 98.9% and 98.7% right; 0 of 13,697 changed functions missed | selection by static links alone is not called safe |

## Unseen cases and real merges

| | Hypothesis | Criterion, and when it was written | Result | Decision | Version |
|---|---|---|---|---|---|
| H1 to H4 | C7 completes more than C5 and C8, breaks less than C1, is faster than C6 | paired intervals; protocol, before any comparison | **not run**: the paid comparison on blind was given up after the free replay | **untested**, not refuted | none |
| H5 | Detection ranks conflicts first; execution removes false alarms and loses no conflict | AUROC interval above 0.5, false alarms fall, no conflict lost. Protocol, before any score | Blind (13 conflicts, 11 controls, 8 repositories): 9 and 8 reported, AUROC 0.45 (0.23 to 0.70), 5 lost. Held-out (19, 17, 6): 14 and 12, 0.60 (0.55 to 0.87), 3 lost | **refuted on both**; no claim that static analysis predicts conflicts | freeze 1 |
| R6, final score (D1) | Rule 3 asks for a run of the pair | dropped if it clears most true conflicts, or not fewer than rule 2 | clears 4 of 23, rule 2 clears 2; both leave 5 of 20 controls open | **dropped**; "always clear" stays, and clears all 23 | freeze 1 |
| W4, mark | The witness check works on unseen repositories | Blind: at least 60% of the pairs with guards removed, at most 1 false alarm in all. Before the seal was opened | **14 of 15** (0.68 to 1.00), 0 false. Without `clinicq` and `tidewatch` 8 of 9 (0.52 to 1.00). One common cause counted once: 12 of 13 (from 0.64). Held-out 18 of 21 (0.64 to 0.97), 2 false | **met**. "At least 60% on unseen code" may be said only together with the second figure, for which it does not hold | freeze 1 |
| W4, against asking | Running tests beats the model's bare word | Both splits: fewer false alarms, at most 10 points less recall. Before the seal was opened | 32 against 35 of 36, 3 false alarms each | **no benefit shown**; undecided, not equality | freeze 1 |
| W5 | Real merges hide conflicts that no test shows | No mark. The claim needs 3 real defects from 2 projects, confirmed by a person. Before any request | 0 of 100 accepted (99 could give one; upper limit 3.7%, too narrow). Asking named one pair, Tabulate `34dec68b`, which fails when executed; the product's check missed it | **claim not made**; running against asking "not shown" | freeze 1 |
| W6 | The check sees conflicts in merges of real size (positive control) | At least 12 of 20 planted. Before planting | 20 of 20 in both arms (0.83 to 1.00), 0 of 10 twins; 18 of 20 without guards. **Natural ones: 0 of 12 in both arms** (0 to 0.26) | **met for the planted kind only**. The bound of 4.4% must not be used for natural conflicts | freeze 1 |
| R4, second detector version | Fewer false alarms on real merges | none; both versions are reported. Not fully blind | any finding (the product announces from a risk of 0.45; 0.5 is a threshold of the study) 33.2% of 368 (19.3 to 50.6) against 33.8% of 364; crashes 0 against 5 of 437; false *detected* 0 against 1; the positives unchanged | no evidence that it predicts interference | freeze 1 |
| E1 (agenda) | Links from recorded runs repair the graph | On sympy, missed calls on the unseen half fall by at least half, and four further conditions | 38.0 to 20.7%, a fall of **45%**; the right tests returned rose from 76 to 93% (exploratory). Development data, complete runs of 16 files each: pint 38% (.159 to .098), mpmath 39% (.256 to .157). Four more packages, measured with an earlier version, are lower | **failed** on all seven packages; off by default | freeze 2 |
| Engine, third package | How complete is the graph on sympy? | none | direct calls missed 38.8% of 7,047; resolver links 97.4% right, guessed ones 20.9%; 104 of 82,718 changes not reported for their function, by recount all in five files skipped as machine-written; signatures not compared | sympy is development data now | freeze 2 |
| W7, pilot | Natural conflicts can be collected with later tests | at least 1 confirmed per 3 machine hours. Before any was collected | 0 in 9.6 h (2,645 commits, 257 merges; 5 tests and 13 merges refused; 771 commits without a usable run) | **stopped**; weak evidence of absence | none |
| W8, stage 1 | People repair conflicts inside the merge commit | none for the count. Before the count was known | 143,997 clean merges in 320 projects, 224 with different program code; 72 are Pygments, 152 in 47 others, about 1 in 940, an upper limit for repairs | led to stage 2 | none |
| W8, stage 2 | Tests confirm enough of these merges as natural conflicts to compare the arms on them | at least 8 distinct causes from at least 4 projects, Pygments apart. Before the count was known | all 224 settled in 3.0 of 8 machine hours. Of 152 outside Pygments: 42 have the tree of a parent, 73 not runnable, 30 without a failing test, 5 refused, **2 confirmed** (jsonpatch `30311c16`, parsedatetime `968646f1`). Pygments, apart: 47 with one known cause | **failed**: 2 causes from 2 projects. The search ends and the paid comparison on natural conflicts was **not run**; whether a model catches them stays open. No rate of conflicts | none |

## Pending

| | Hypothesis | Criterion | Result |
|---|---|---|---|
| M1 | Tests whose code did not change between a branch and the merge need not run again on the merge | On the 15 projects not used for development: function-level carrying saves at least 50% of the summed test time, analysis included, and at least 20% against file-level carrying; no conflict missed; at most 1 wrong carried result per 10,000, each explained. Before any measurement. Known as a method (regression test selection); only the measurement is ours | pending |
| Tabulate `34dec68b` | The failure is a defect in the eyes of a person | a person confirms it | pending |

**No result on file:** R1 (group testing), R2 (missing reads), R3 (table of anomalies), R5 (generated notices against a merge queue; its arms are planned only for the final runs, as an exploratory experiment that the protocol also calls "E1").

## Criteria and designs that were changed

| | Change | When | What was known |
|---|---|---|---|
| R6 | Rule 5 defined exactly; two errors in the tracer corrected, which changed the winning rule; then the product's convention for suspicions known only from tests was adopted | 16:48 to 17:12 | Single cases, then **the full table**. When the convention was fixed it was already clear that only "always clear" could then stay within the limit. Without that group the criterion would take changed-line coverage. The criterion itself did not change |
| I1 | One seed became three | 18:50, before the first run | The spread of the pilot |
| C8 | The queue's gate was given new test files outside `testpaths` | 18:10, before these runs | C8's pilot failure. The stated reason, that C7 already ran them, was wrong; C7 lacked them, and three of its ten failures come from that. Without the case, chosen afterwards, it is 7 against 6 |
| W2 | Two baselines and a recall floor added; the criterion became stricter for our filter | 19:19, before any W2 call | Progress lines of W1, no verdicts |
| W2 | Two arms and streams of 8 not completed | during the runs | The money was gone |
| I3 | Fewer streams for several runners; analysis time counts child processes; two exploratory systems added, later changed | before and after partial results (i3-queue.md, 1.9) | The primary system and its mark stayed. RG-new (21.6%, 8.0 to 34.1) was designed on these streams and is a hypothesis only |
| Acceptance rule | A file that only the other change adds counts as missing | after a first replay | It gained one case, 12 to 13 |
| R4 | Test-selection options kept; limit on clone time; scoring from a frozen copy; crashes counted apart | 15:24 to 22:05 (realmerges.md, 1.10) | Early merges, no interference labels used for the choice. Sensitivity rows were added after seeing the data |
| R4 | One merge removed that could not interfere: 381 became 380 | while preparing W5 | All results. No conclusion changes |
| Engine | Each test file runs in its own process; pint repeated with all 16 files | after a 7-file pint run (21.7% missed), before any mpmath result | The new figure is worse (48.9%) and is the one to quote |
| W4 | False alarms: at most 1 per 100 changes became at most 1 in all blind streams. Comparison with names alone moved from blind to both splits. Streams hold every case once. Cap 0.25 to 0.35 USD | before the freeze, no sealed case opened, no request sent | W3; the number of labelled conflicts (13); a review of the design |
| W5 | Cap 0.45 to 0.60 USD; a person must confirm the claim; "cannot tell" allowed; prompt room shared between changes | before any request | A dry run with a scripted model |
| W5, second amendment | A second arm (asking only) on the same merges; cap 0.95 USD for both | 2026-12-27, before any W5 request | **W4's result** |
| W5, reading | The one claim was executed instead of rated by two readers. A second entry, without a test and saying that the changes do not interact, was not counted | after the run | **The claims.** Counting the entry would not change the decision |
| E1 | The sample of test files is fixed first; a result is refused if a file is lost | before any sympy figure | Slow files dropped out on a busy machine: one pint run showed a fall of 76% where all files give 38% |
| Freeze 2 | A bound in the engine | after freeze 1 did not finish sympy | No sympy accuracy figure; the blind and held-out scores of freeze 1 were known and were not repeated |
| E1, sympy | The first whole-package run crashed in the measuring script after the calls were measured and before anything was printed; repaired and repeated | 2026-12-27 | The split-half result, not the whole-package figures |
| Paid C7 against C8 on blind | Not run | after the free replay | **The blind and held-out scores** |
| W7 | A second search, from the merge, was added | during the pilot | No confirmed conflict from the first |
| W8 | "Does not apply" also covers a missing file; Pygments is shown apart for that reason | before the count | The generated-data case in Pygments |
| W8, stage 2 | Order, packages by date, 8 machine hours, and an early end after 4 hours with fewer than 2 confirmed merges outside Pygments | after stage 1, before any candidate outside the known controls ran | The count of 224, and ten merges read |
| W8, stage 2 | A top-level `tests.py` was not recognised as a test file; repaired after 21 merges. jsonpatch `30311c16` was run again, the other 20 were not. Its first result is kept in `runs-superseded.jsonl` | **during the run** | **The refusal of jsonpatch**, which is confirmed only after the repair. Without it the count is 1 cause; the mark is missed either way |

One mark was badly built: S1 had to beat baselines at 0.95 by 0.10, which nothing can. The other half of its mark failed on its own.

**Not unseen:** networkx (10.7% of calls missed) guided the engine's last corrections. Its figure must not be quoted for unseen code.
