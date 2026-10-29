# Novelty check for the research agenda

Date: 2026-12-26. Covers R1 to R4, R6, the improvement round I1 to I3, and direction W in [../docs/RESEARCH_AGENDA.md](../docs/RESEARCH_AGENDA.md). Search method and limits: [literature-review.md](literature-review.md), section 1.
"No prior work found" means that these searches did not find any. It is not evidence of absence.

**Outcomes since then are in [hypotheses.md](hypotheses.md).** The sections below are kept as they were written, with notes where a result has overtaken them. The last section, on W7 and W8, is the newest.

R5 was proposed here. **[O]** = primary text opened (abstract and relevant passages at least). **[N]** = not opened; seen only as a search result, registry record or citation in another paper.

| | Verdict | In one line |
|---|---|---|
| R1 group testing | **Reshape** | The theory is solved and guided bisection exists; only an evaluation with real semantic priors is open |
| R2 capture-recapture | **Pursue as a cheap pilot** | No direct prior found, but the method's main assumption is false here |
| R3 isolation anomalies | **Drop as a headline; keep as an analysis** | Named, formalised and partly verified by others in 2026 |
| R4 conflicts from history | **Done as a rate study**: 12 of 380, 11 from one project | Done for Java before; not found for Python; recorded merges hide repaired conflicts |
| **R6** interaction coverage | **Pursue as a measurement only; no rule adopted** | On development data the written criterion kept "always clear"; every criterion compared is known; how often each one clears a true cross-change conflict appears to be open |
| **R5 (new)** generated notices | **Was first; no result on file.** The lean comparison gives no sign that notices beat a queue | Named as open by the closest benchmark paper, with negative evidence to confront |
| **I2** witnesses | **Replay dropped after the headroom count**; the witness as a message lives on in W-b | SMAT already replayed objects from project tests on all four versions, and it did not help; only the witness as a *message* is open |
| **I3** scale | **Simulated, failed, dropped** (8.7% saved, 25% needed) | Batching, speculation and culprit finding are mature |
| **I1** cost | **Done: cost now at the queue's level, completion worse (10 against 6 failed of 48)** | Coordination cost is already measured by others |
| **S1** both authors as oracle | **Tried, failed, dropped** | 0.70 balanced accuracy against 0.95 for a plain judge; 12 of 22 controls flagged |
| **W-a** static suspicion as a filter | **Tried, failed, dropped** | One prompt over all changes was cheaper and found one pair more |
| **W-b** failing witness returned at validation | **Not pursued**: its threshold was not met (1 of 30). W4 met its mark but showed no benefit of running tests; W5 confirmed nothing | Parts known; the combination and its effect on conflicts no test reveals were not found |
| **W7** later tests as witnesses for old merges | **Tried, nothing confirmed, stopped** | Known: this is how regressions are mined (last section) |
| **W8** clean merges recorded differently from Git's result | **Done, mark missed** (2 causes from 2 projects, 8 from 4 needed); paid comparison not run | The comparison is known and built into Git; the count for Python was not found |
| **W-c** when static analysis still helps | **Not started** | Not found for this task; needs real repositories of different sizes |
| **S2 (new)** message content and timing | **Pursue as the extended form of R5** | Named as future work by Xia et al. |

## R1. Risk-guided group testing for N patches

**Closest prior work**

- Zeller, *Yesterday, my program worked. Today, it does not. Why?*, ESEC/FSE 1999 **[O]**. Delta debugging over a set of changes. It handles **interference**, where changes are harmless alone and fail together, in linear time. This is
  R1's problem for a single failure.
- D'yachkov et al., *Adaptive Learning a Hidden Hypergraph*, arXiv 1607.00507 **[O]**. Finds all interacting sets, at most *s* of size at most *ℓ* among *t* items, with at most *sℓ* log₂ *t* (1+o(1)) tests, matching the information bound. **This is R1's formal
  problem, solved for noiseless monotone tests.** Also Abasi and Bshouty, arXiv 1803.10639 **[O]**, and Balkanski et al., arXiv 2202.09989 **[O]**. Error-tolerant variants exist **[N]** (cited in Balkanski et al.).
- Najafi, Rigby and Shang, *Bisecting Commits and Modeling Commit Risk during Testing*, ESEC/FSE 2019 **[O]**. Batching saves 72% of test executions, or 42% with flaky tests. **Guiding bisection by predicted risk adds up to 9%.**
- Henderson et al., *Flake Aware Culprit Finding*, ICST 2023 **[O]**. Bayesian priors with noisy binary search. An et al., *Fonte*, arXiv 2212.06376 **[O]**. Weighted bisection.
- Ji et al., *BayesFLo*, arXiv 2403.08079 **[O]**. Bayesian posterior over failure-inducing **combinations** with structural priors, for combinatorial testing.
- Ananthanarayanan et al., SubmitQueue, EuroSys 2019 **[O]**. Learned success probabilities choose which combinations of pending changes to build.
- Locating and detecting arrays (Colbourn and McClary) and minimal failure-causing schemas (Nie and Leung) **[N]**.

**Known.** Optimal test counts for sparse interactions; that priors help find single culprits; that the measured gain from risk guidance was small.

**Open.** Whether a prior from *semantic dependencies between patches* finds *interacting subsets* faster on real code, where (a) a merge may not exist, so a test has no outcome; (b) a third patch may hide a failure, so outcomes are not
monotone; and (c) one suite run returns many test results, not one bit. Xia et al. name failures that need three or more changes as open.

**A baseline the agenda lacks.** A **merge queue** needs *N* runs to land *N* patches one at a time, and it already names the patch at which a failure appears. A binary search then finds its partners. For *N* = 10 and two interacting pairs, all pairs cost
45 runs, the hypergraph bound is about 2·2·log₂10 ≈ 13, and the queue costs 10 plus the searches. **At realistic *N*, there is little left to save.**

**Narrowest claim.** "On real repositories with planted pairs and triples, a semantic prior reduced the test executions needed to isolate all interactions by X against an adaptive hypergraph algorithm, dd+ and a merge queue, for detector noise as measured."

**Verdict: reshape.** Add these baselines: merge queue with search, an adaptive hypergraph learner, dd+, and Bayesian bisection. Include cases that are not monotone. Report by *N* and by number of interactions.
**Drop if** the interval for the saving over the *best* baseline includes zero at *N* ≤ 20, or the saving exists only with an oracle prior.

## R2. Capture-recapture for unobserved dependencies

**Closest prior work**

- Böhme, *STADS: Software Testing as Species Discovery*, arXiv 1803.02130 **[O]**. Species-richness estimators (Chao1, jackknife) applied to fuzzing. It notes that Chao1-type estimators give a **lower bound** and not a point estimate.
- Capture-recapture for defects left after inspections: Briand et al., TSE 2000 **[N]**; Duran and Wiorkowski, TSE 1981 **[N]**.
- Measured call-graph gaps: DyPyBench, arXiv 2403.00539 **[O]** (49% of dynamic edges found statically); PyCG, arXiv 2103.00587 **[O]** (recall about 69.9% on its benchmark); Samhi et al., ISSTA 2024 **[O]** (61% of executed methods missed on average); Helm et al., ISSTA 2024 **[O]**;
  Chakraborty et al., arXiv 2205.06780 **[O]** (root causes of missing edges).
- Khan, *S-Bus*, arXiv 2605.17076 **[O]**. Separates observable from hidden reads of agents and reports an observable share of 26.1%.

**Known.** Static dependency graphs miss much; the estimators are standard; they have been carried into software testing.

**Open.** We found no use of capture-recapture to estimate missing *dependencies*, and none that links such an estimate to missed conflicts.

**Main risk.** The estimators need sources that are roughly independent. Static and declared signals fail on the same dynamic code, which is positive dependence, so they **underestimate** what is missing. That is the unsafe direction for a safety claim. Some edges cannot be
seen by any source, and no estimator recovers those without assumptions. Traces cover only what tests execute, so "ground truth" is partial too.

**Narrowest claim.** "A dependence-adjusted estimate gives a useful *lower bound* on missing dependencies and ranks modules by missed conflicts better than observed counts do."

**Verdict: pursue as a cheap pilot.** Hold out one source, estimate from the others, and compare with what the held-out source adds. Stop there if it fails.
**Drop if** held-out calibration is no better than a constant miss rate, or if module size predicts missed conflicts as well.

## R3. Isolation levels and anomalies for code

**Closest prior work**

- Mraz et al., *Tracking State Footprints: How Agents Can Transact*, PVLDB 20(1), arXiv 2610.03140 **[O]**. A coding **write skew** in which a clean merge breaks; searches as predicate reads; asks which agent-centric isolation levels are needed.
- Khan, *Verified Detection and Prevention of Concurrency Anomalies in Multi-Agent LLM Systems*, arXiv 2606.17182 **[O]**. Four anomalies in TLA+, including a phantom, with a **strict hierarchy of levels** and machine-checked proofs.
- Khan, *S-Bus* **[O]**. States which anomalies its isolation property prevents and which it permits.
- Lyu et al., *CoAgent*, arXiv 2606.15376 **[O]**. The "canary anomaly": two agents, a scan and an insertion, and an outcome that no serial order produces. It is a phantom-type write skew.
- Jaffray, *Git Workflow is Snapshot-Isolated*, blog, 2024 **[O]**. Names "merge skew".
- Berenson et al., SIGMOD 1995 **[O]**. The method: define levels by the anomalies they admit.
- Kleppmann, *Hermitage*, GitHub **[O, README]**. Tests which anomalies real databases admit. R3's experiment has the same form.

**Known.** All four names in the agenda have a published counterpart for agents or an obvious database one.

**Open.** An empirical table of which *coding* protocols (file locks, file-level optimistic control, merge queue, contracts) admit which anomaly **on executable repositories**.

**Narrowest claim.** "A Hermitage-style executable test suite for coordination of coding agents." That is a useful artifact and a modest contribution.

**Verdict: drop as a headline result.** Keep one table in the evaluation, and cite the works above. Do not call the taxonomy new.
**Drop the table too if** two independent labellers cannot assign cases to classes consistently, or if two protocols that differ in design admit the same classes.

## R4. Real conflicts from open-source history

**Closest prior work**

- Shen et al., TOSEM 2023 **[O]**. 208 Java repositories, 117,218 merge scenarios, 79 with build conflicts and **33 with test conflicts**, labelled only when both parents build and pass. **This is R4's design, in Java.**
- Da Silva, Borba and Pires, *Build conflicts in the wild*, JSEP 2022 **[O]**. 65 of 4,252 classified scenarios have build conflicts.
- Brun et al. (Crystal) **[O]** and Kasi and Sarma (Cassandra) **[O]**. Much higher rates, with looser denominators and few projects.
- Xia et al. (STALE), arXiv 2609.25396 **[O]**. **1 interfering run in 834** on 417 mined Django pairs. Only 417 of 4,262 candidates were usable.
- Towqir et al. (Bucond), ASE 2022 **[O]**. Static detection evaluated on real build conflicts.
- AgenticFlict **[O]** and MergeGym **[O]**. Agent pull requests at scale, textual conflicts only.
- ConflictBench **[N]**.

**Known.** Test conflicts in reviewed Java and Django history are rare. Developers usually fix them before the merge commit is recorded.

**Open.** A rate for **Python**, on **textually clean** merges where **both parents pass**, with every exclusion counted, and whether a detector ranks the positives.

**Expected yield.** If no conflict appears in *n* usable merges, the 95% upper bound on the rate is about 3/*n*: 1% needs about 300 merges and 0.1% about 3,000. At rates like those above, **expect too few positives to evaluate ranking**. A recorded merge commit can contain
manual fixes, so replay the automatic merge and not the recorded tree.

**Narrowest claim.** "Among *n* replayed, textually clean Python merges in *k* projects with passing parents, *x* failed (exact interval)." The ranking claim should be dropped unless there are at least about 20 positives.

**Verdict: reshape.** Run a time-boxed yield pilot on 3 to 5 projects with fast suites. If yield allows, report the rate with its interval; that is worth publishing even at zero.
**Drop if** the pilot gives fewer than about 300 usable merges for the available CPU time.

**A better source, if it can be had:** unreviewed parallel agent branches. STALE says that such records are what is missing.

## R5 (proposed). Do generated notices recover semantic conflicts?

**Question.** When an agent's work becomes semantically stale, does a notice generated from the *detected* change let it recover as often as an oracle description does, and more often than a merge queue that simply returns the failing test?

**Why it is stronger than R1 to R4.** It is about the system's main feature. The closest benchmark names it as future work: messages that agents can generate during execution, compared with affected-symbol lists at the same token budget (Xia et al., section 5 **[O]**). And the existing evidence disagrees, so either answer is informative:

| Evidence | Result |
|---|---|
| Xia et al. **[O]** | an oracle message recovered 82% of constructed failures |
| Chacón Sartori, arXiv 2603.24284 **[O]** | conflict reports added 0 points; the full specification recovered the ceiling |
| Muku (NP-Bench), arXiv 2610.07261 **[O]** | a reactive warning did no better than nothing with live agents; an explicit plan worked |
| Lyu et al. (CoAgent) **[O]** | prompt warnings 29% to 32%; run-time notification with repair did much better |
| Mediratta et al. (ParallACT) **[O]** | a communication channel recovered a small part, at extra token cost |

A plausible reading is that **content** decides the outcome: a notice has to carry the new contract and not only the fact of a change. That reading is our inference, and R5 would test it.

**Design.** Arms at one token budget: none, vague, symbols only, generated, oracle, and merge queue with the failing test returned. Cross content with **timing** (while working or at commit). Same cases, seeds and graders; details in [protocol.md](protocol.md), section 5b, where it is an exploratory experiment (E1).

**Baselines to beat:** the vague notice and the merge queue. **Upper bound:** the oracle.

**Drop if** the paired interval for *generated minus merge queue* includes zero at the planned sample size, for both recovery and tokens. The finding is then that combined testing at commit is sufficient.

**Cost warning.** The live budget is 4 USD. Six arms, two timings, 20 cases and 3 seeds are 720 agent runs, or about **half a cent per run**. That is not enough for real coding sessions. Options: run three arms (generated, vague, merge queue) with one timing as a pilot and report it as exploratory; or ask
the user for a larger budget. A confirmatory result is not possible within 4 USD.

## R6. Interaction coverage as the condition for clearing a suspicion

**Question.** A static detector names pairs (changed symbol, reader) across two concurrent changes. May a green run of the merge clear such a suspicion if no passing test ran the reader into the changed symbol?

**Blunt answer.** Coverage of change interactions, run-time detection of them, static suspicion followed by a targeted test, and commit rules that refuse uncovered changes **all exist**. What we did not find is a commit rule for a **suspected pair across two concurrent changes**, or a measurement of how often a green merge clears such a pair falsely.

**Update, same day: the original rule failed.** "A passing test executed the pair" cleared 3 of the 3 true conflicts in the development data that could be traced. Six rules were then compared; rules 4 and 5 are assessed at the end of this section. **On development data the criterion written beforehand kept "always clear"**, so no coverage-based rule is adopted, requests for tests are not built, and the live comparison is withdrawn ([protocol.md](protocol.md), section 5c). The baselines and the weaknesses below are kept as the record of the check. Only the six rules on blind and held-out cases will be measured.

**Closest prior work**

- **Sun et al., *ConflictLens*, SEKE 2025 [O]. The closest method.** An LLM localises potential semantic conflicts in a merge, then writes *targeted* tests and refines them for up to 7 rounds. Precision 0.91 and recall 0.76 on 85 Java scenarios. Two points decide our novelty:
  - Its ablation already compares targeted with untargeted tests: without localisation, recall is 0.58 and precision 0.85. **"Targeted beats blanket" is therefore not a new finding.**
  - If no valid test results, "the conflict hypothesis is rejected". Failure to find a test counts as clearance. The text describes no check that a test executed the interaction. **This is the step R6 changes.**
- **Böhme, Oliveira and Roychoudhury, *Regression Tests to Expose Change Interaction Errors*, ESEC/FSE 2013 [O]. The closest criterion.** Defines potential interaction between changes through data and control dependence and generates tests that run sequences of interacting changes. Tests that stress
  changes in isolation exposed 57% of the interaction errors. Of the tests that ran a critical sequence, 50% exposed an error, against 3.2% for other sequences. **Running the interaction helps a lot and is far from sufficient.** Setting: one program version with several changes, in C; not two branches.
- **Santelices, *Change-Effects Analysis for Effective Testing and Validation of Evolving Software*, PhD thesis, Georgia Tech, 2012 [O, sections 3.1.4, 5.2 and 7.2]. The earliest definition we found.** Section 7.2 presents the technique of Santelices, Harrold and Orso, ICST 2010 (the paper itself **[N]**; no open copy found). Three points count against us:
  - Definition 27: two changes interact in an execution if the effect of one differs depending on whether the other is present. This needs runs of several program versions and is **more precise than our trace**.
  - The thesis states the purpose too: the technique "lets developers decide whether to merge changes and shows which interactions are tested".
  - In its study (24 pairs of seeded changes, four small Java subjects) covering both changes of a pair was "often, too imprecise and also unsafe" as evidence that they interact. **"Exercised" must not be called "interacted".**
- **Wloka et al., *Safe-commit Analysis to Facilitate Team Software Development*, ICSE 2009 [O]. The closest commit rule.** Its Restrictive and Moderate policies release a change only if tests **cover** it; the Permissive policy also releases untested changes. **Refusing to release what no test exercised is therefore not new.** It works on the changes in one developer's
  workspace, and not on suspected pairs across concurrent changes.
- **Ji et al., *TOM*, arXiv 2003.00154 [O].** States our motivation: a path that includes the changes of both branches is often not covered by either suite, so rerunning the suite misses the conflict. Generates tests under a **changed-line coverage** criterion, and warns that higher coverage does not always find the conflict.
- SMAT (Da Silva et al., JSS 2024) **[O]** and its LLM extension (arXiv 2507.06762) **[O]**. Generated tests, no per-suspicion evidence.
- Moraes, Borba and Da Silva, dynamic detection of overriding assignments on the merged code, 2024 **[O, slides only]**. Traces the merge for one kind of interference. Barros Filho and Borba, arXiv 2404.08619 **[O]**. Information flow between contributions.
- Accioly et al., MSR 2018 **[O]**. Edits to the same or directly dependent methods predict conflicts with precision 57.99% and recall 82.67%. This is our (changed symbol, reader) pair as a predictor.
- Zhou et al., *Change And Cover*, ICSE 2026, arXiv 2601.10942 **[O]**. An LLM writes tests for the lines of **one** pull request that remain uncovered; 30% of 145 requests reached full patch coverage, at 0.11 USD each. The request loop of R6, without the second change.
- Hejderup and Gousios, JSS 2022, arXiv 2109.11921 **[O]**. In 521 Java projects tests cover 58% of direct dependency calls and detect 47% of simple faults placed in direct dependencies. **Execution overstates protection.**
- Schuler and Zeller, *checked coverage*, ICST 2011 **[O]**. Counts only code that influences an oracle; the known answer to "the test asserts nothing".
- Call-pair and coupling-based integration criteria (Jin and Offutt; Harrold and Soffa) and test-suite augmentation for changes (MATRIX) **[N]**. Santelices and Harrold on propagation-based strategies **[O]**. "Reader calls symbol" is classic call-pair coverage, restricted to pairs that cross two changes.
- Wuensche et al., ICST 2020 **[N]**. Call-graph detection at SAP. The abstract reports **no** test-failing conflict in two months, which is a warning about base rates.
- Industry: Bernstein's documented merge gate blocks on certain cross-task pairs and on an inconclusive result **[O, documentation]**. It describes no check of test coverage for the pair. The Foremerge benchmark post **[O, vendor blog]** describes no such check either.

We found no merge queue documented as gating on interaction coverage, and no 2025-2026 paper in which coding agents are asked for a test of a named, *unexercised* cross-change interaction. The searches were short; a paper using other words may exist.

**What is known.** Tests written on each branch miss cross-branch paths. A commit policy can refuse changes that no test covers. Targeting the interaction finds more errors. Executing it does not guarantee detection.

**What remains open.** How often a green merge run **falsely clears** a correct suspicion because nothing exercised it; whether an execution requirement lowers that rate; and at what cost in needless requests.

**The version that would still be new**

> When a static detector suspects a pair of concurrent changes and the merged suite is green, which evidence from the tests justifies dropping the suspicion? We compare six rules, from "always" to "never", by how many true conflicts each one clears and how many harmless pairs each one leaves open.

That is a **measurement**. None of the rules is a new criterion, and the paper must not present one as such. A result such as "executing the interaction is not enough" is expected from earlier work; the numbers for cross-change pairs are what is missing.

**Four weaknesses to settle first**

1. **Executed is not checked.** The pair in our own cents case shows it. With a free-shipping limit of 50 dollars, a test with a 100 dollar order runs the reader into the changed function and passes both before and after the switch to cents (100 ≥ 50 and 10000 ≥ 50), while a 5 dollar order now ships free. If the large-order test were the only one, the rule would clear this conflict. (The case as shipped also tests a 5 dollar order, which fails on the merge.)
2. **The test can bless the bug.** An agent that sees the merged code can assert what it does now. The requested test must **pass on the reader's branch alone first**, and only then run on the merge.
3. **The request is also a notice.** Naming the pair may make the agent fix its code without any test. Without a notice-only arm, an effect cannot be credited to coverage.
4. **It only covers what was suspected and can be traced.** Undetected pairs are never asked about. Configuration files, SQL and other processes cannot be traced; they must be shown as *undecided* and not as covered.

**Fairest baselines**, with the same visible tests, model and token budget:

| | Baseline | Isolates |
|---|---|---|
| B1 | Merge queue | the whole mechanism |
| B2 | Same protocol, suspicion dropped after a compatible run | **the clearing rule; main comparison** |
| B3 | Notice that names the pair, with no test requested | information against evidence |
| B4 | One extra test requested for every pair of tasks, no names | targeting |
| B5 | Changed-line coverage on the merge, as in TOM and Change And Cover | pair coverage against the simpler criterion |
| B6 | ConflictLens-style: generate a targeted test, reject the suspicion if none is valid | **the closest published method** |

B6 would be our re-implementation of the idea and must be labelled so.

**Measures.** *False-clear rate*: among true conflicts that were suspected and that all visible tests pass on the merge, the share a rule clears. *Needless requests*: requests on controls, per control. Also extra conflicts caught, tokens, time, and the share of suspicions that cannot be observed.
B2 has a false-clear rate of 100% on this set **by construction**, so beating it proves little alone; the needless requests and the comparisons with B3 to B6 carry the result.

**A cheap test first, without agents.** On the development cases, compute for each suspected pair whether the visible tests exercise it on the merge, and compare the false-clear rate for "executed" and for changed-line coverage. To get beyond a handful of cases, plant faults in changed symbols that have a cross-change reader, and report them as artificial. If most true conflicts that visible tests miss *are* executed, the rule has no value.

The studies and the fixed drop conditions are in [protocol.md](protocol.md), section 5c. They use suites weakened by removing the revealing tests, in place of planted faults.

**Independence.** The idea came from one development conflict. That case must not count as evidence for it.

### Rules 4 and 5

**The model behind them.** In Voas's PIE model a fault shows in the output only if it is **e**xecuted, **i**nfects the state, and the infection **p**ropagates. (PIE, IEEE TSE 1992 **[N]**; used here as described in the Santelices thesis and in DiffGen, both opened. Voas's dissertation could not be opened either.) Rules 2 to 5 ask for successive parts of this chain:

| Rule | Execution | Infection | Propagation to the assertion |
|---|---|---|---|
| 2 lines | of the changed lines, anywhere | no | no |
| 3 pair | of the changed symbol, from the reader | no | no |
| 4 within | of the changed lines, from the reader | no | no |
| 5 exposed | yes | yes, seen where the changed symbol returns to its caller | **no** |

**Prior work on comparing versions**

- **Santelices thesis, section 5.2 [O].** Test requirements for one change that ask for execution, infection and propagation, because covering the changed code alone does not guarantee that the state is infected. **This is the argument for moving from rule 4 to rule 5, made for a single change.**
- **Xie and Notkin, *Checking Inside the Black Box*, ICSM 2004 [O].** Runs the same tests on two versions and compares states at function entry and exit (return value, arguments). It exposes differences "even when their program outputs are the same". **This is the mechanism of rule 5.**
- **Jin, Orso and Xie, *BERT*, ICST 2010 [O]**, and **Taneja and Xie, *DiffGen*, ASE 2008 [O].** Generate tests and compare return values and object states between two versions. DiffGen cites Voas for the point that executing the change is not enough.
- **SMAT, JSS 2024 [O].** Runs tests on base, both branches and the merge, and explains missed conflicts in the same terms: in some, the state was infected and the assertions did not check it. **Cross-branch use of the model as an explanation is therefore known.**
- Lahiri et al., *Differential Assertion Checking*, ESEC/FSE 2013 **[N]**. Static: can an assertion that holds in one version fail in the other? A different question.
- Niedermayr et al. 2016 (arXiv 1611.07163) and Vera-Pérez et al. 2018 (arXiv 1807.05030) **[O, abstracts]**. *Pseudo-tested* methods are covered, yet no test fails when their body is removed. They are the known form of what rule 5 still misses.
- 2025-2026: ORION (arXiv 2610.35223) and DiffTestGen (arXiv 2607.16024) **[O, abstracts]** compare the versions before and after **one** pull request.

**Rule 4: not new, and no claim should rest on it.** It is changed-line coverage restricted to one calling context. We did not find that exact combination, but it is an obvious refinement and asks only for execution.

**Rule 5: criterion and mechanism are known; the use may be new.** It compares the reader's branch with the merge, that is, the program without and with the other side's change. That is a cheap one-sided approximation of Definition 27 in the thesis, observed at one function boundary as in value spectra.
**We did not find** it used to decide whether a statically suspected pair of concurrent changes may be dropped after a green merge. These searches were short as well.

**What to say about rule 5 in any case**

1. **It still clears true conflicts.** A 100 dollar order exposes the switch from dollars to cents, and the test passes. Only the assertion can settle that.
2. **It never clears a harmless refactoring**, because nothing differs. Its cost on controls may disqualify it.
3. It was designed after the failure of rule 3 on development cases. Only blind and held-out scores count.
4. "Exposed" is a better word than "tested" or "verified".

**Verdict: pursue as a measurement, with no claim to a new rule.** Rule 4: not novel. Rule 5: known parts, a possibly new use. It is cheap to test and explains a real failure of the system, but it is a component result and not enough for a paper alone.
**Drop conditions** are fixed in the protocol, section 5c (D1 to D4). In short, drop if any of these holds: the rule's false-clear rate is no lower than that of changed-line coverage (B5); a plain notice (B3) or a blanket request (B4) catches as many conflicts at equal cost; or requests are as frequent on controls as on conflicts.

**How the sources were read.** ConflictLens, Böhme et al., TOM and Hejderup and Gousios were read in the parts that define the method and report results, not in full. The same holds for the Santelices thesis, Wloka et al., Xie and Notkin, BERT, DiffGen and SMAT. For Accioly et al., Schuler and Zeller, Change And Cover, and Santelices and Harrold (ICST 2011), the abstract and introduction only.

A proposed definition is in [formal-model.md](formal-model.md), section 10.

## Improvement round: I1, I2, I3

Added 2026-12-26, before any of the three was built. "Abstract" after **[O]** means that only the abstract, and in some cases a few passages found by keyword, was read.

### I2. Witnesses from recorded test inputs

**Closest prior work**

- **SMAT, Da Silva et al., JSS 2024, arXiv 2310.02395 [O]. The nearest precedent, and closer than earlier sections of this file say.** It builds base, left, right and merge. It records objects while the *existing project tests* run and gives them to test
  generators. It reports a conflict when a test (1) fails on base, passes on one parent and fails on the merge, or (2) passes on base and both parents and fails on the merge. **Its result is a warning for I2:** eight of nine conflicts in that
  subsample had strong project suites, with more than 100 recorded objects each, but the objects "were not diverse enough to reach the infection state". The authors report no evidence that recording helped detection.
- **SafeMerge, Sousa et al., 2018 [O].** Definition 4.4 is I2's oracle: where a variant's output differs from base, the merge must agree with that variant; otherwise all four must agree. It is verified statically there. I2 tests it on a few inputs.
- **ConflictLens [O].** A suspected location, then a targeted test written by an LLM and refined by execution. 0.91 precision and 0.76 recall on 85 merges. Barbosa et al., arXiv 2507.06762 **[O, abstract]**, adds LLM-written tests to SMAT.
- **Carving and replay.** Kampmann and Zeller, arXiv 1812.07932 **[O, abstract]**; TestGen at Meta, arXiv 2402.06111 **[O, abstract]**, carves unit tests from observed objects at industrial scale. Elbaum et al., TSE 2009 **[N]**, is the usual source for
  *differential* carved tests.
- **Comparing versions.** Value spectra, BERT and DiffGen **[O]** (see R6). Testora, arXiv 2503.18597 **[O, abstract]**, runs LLM-written tests before and after one pull request and asks an LLM whether each difference was *intended*.
- **Behavioural evidence given to agents**
  - *Validation Evidence in LLM Repair Agents*, arXiv 2607.28871 **[O]**. Replays an agent's validation on the buggy code and returns the outcome, against a **reminder of the same form without the content**. Poorly supported endings fell by 7.8 points, with no
    detectable change in repair success. The replayed content added something on one of two models only.
  - *On the Limits of Execution Traces*, arXiv 2611.09212 **[O, abstract]**. Run-time values help only when the test exposes a failing input and the fault is an implementation slip.
  - ParallACT, arXiv 2611.00314 **[O]**. Even gold tests raise parallel agents only from 16% to 38% on contradictory pairs, against 98% for one agent that sees both requirements.
  - EffiPair, arXiv 2604.05137 **[O, abstract]**. Feeds execution differences between programs to an LLM, for speed and not for correctness.

**Known.** The four-version comparison, the oracle, recording inputs from existing tests, targeting by suspicion, and feeding execution differences to a model.

**Headroom in our own records (development data, not a result).** Computed from `benchmark/results/clearing-dev.jsonl` and `clearing-dev2.jsonl`.

| 22 conflicts, 22 controls | Conflicts | Controls |
|---|---|---|
| At least one recorded test fails on the merge, so a merge queue already has a signal | 21 | 0 |
| A *passing* test runs a suspected pair | 4 | 3 |
| ... and the changed symbol visibly behaves differently for the reader | **2** | **1** |

The one conflict that no recorded test catches is `ledger-filed-periods`. There two passing tests run the pair, but the outcomes were "not comparable". So replaying recorded inputs *unchanged* has very little to find here, and it already fires on a control.
The table looks at the changed symbol's outcome as seen by the reader, not at the reader's own output, so it is an estimate and not a strict bound.

**Two problems of definition**

1. **"Behaviour that neither side has alone" is empty for a new reader.** If B adds the reader, it does not exist on base or on A. SafeMerge's condition then reduces to "the merge must agree with B", which is rule 5 of R6. This applies to every conflict in which the reader is new.
2. **A difference is not a conflict.** Two compatible changes to the same output also produce a value that neither side has. Without a judgement of intent, the false alarm is part of the definition.

**Narrowest open claim.** "Before integration, giving concurrent coding agents a concrete input with its outcomes on base, both sides and the merge raised recovery from semantic conflicts by X points over a notice of equal length that names only the symbols,
on conflicts that no visible test catches." We found no study of this. **Do not claim** the detection method.

**Baselines a reviewer would demand**

- merge queue returning its failing test (C8);
- a test-generation arm in the style of SMAT or ConflictLens at equal cost, because it can make *new* inputs;
- a notice with symbols only, and a reminder of equal length with no content;
- changed-line coverage, and rule 5 alone, as detectors;
- false alarms on controls, reported next to recovery.

**Verdict: pursue narrowly, behind a gate.** First count, without a model, the development conflicts that no visible test catches and for which replay gives a witness. By the table that count is at most one case today, so **replay of unchanged inputs should be dropped unless
new development cases change it.** What may survive is to *vary* the recorded inputs, or ask the reader's author for inputs, and to study the witness as a **message**.
**Drop if** fewer than about a quarter of such conflicts yield a witness, or controls yield witnesses as often as conflicts. The quarter is our suggestion and has no source.

### I3. Scheduling and verification for many agents

**Closest prior work**

- SubmitQueue, EuroSys 2019 **[O]**, and *CI at Scale: Lean, Green, and Fast*, arXiv 2501.03440 **[O, abstract]**. Speculative builds chosen by predicted success, using a conflict analysis. The follow-up reports about 53% less CI resource use and 37% lower P95 waiting time
  on Uber's production repositories.
- Najafi et al., ESEC/FSE 2019 **[O]**, see R1. Fallahzadeh et al., *Accelerating CI with Parallel Batch Testing*, arXiv 2308.13129 **[O]**: batches of 4 save up to 75% of executions, adaptive batches up to 99%, on Ericsson and Chrome data.
- *Risk-Aware Batch Testing*, arXiv 2604.00222 **[O]**. **Reports I3's own two measures**: 32.4% fewer test executions, and mean time to culprit about unchanged with the maximum down 26.2%, on Firefox.
- Henderson et al., Fonte, delta debugging and hypergraph learning **[O]**, see R1.
- MergeGym, arXiv 2610.04779 **[O, abstract]**. Predicts conflicts between agents' pull requests and schedules under a replay budget. Its own conclusion: when exact replay is cheap, "verify everything".
- NP-Bench, arXiv 2610.07261 **[O]**. Planning from declared scopes; its advantage grows with the number of agents. CAID, arXiv 2603.21489, and STORM, arXiv 2605.20563 **[O, abstracts]**: several agents on one repository, integrated with tests or with checks at write time.
- Products (Mergify, Trunk) document batching with bisection **[N]**. A practitioner's cost model (theopnv.com, August 2026) **[O, page read through a summary]** gives 2.35 expected runs for a batch of 8 at a 5% failure rate.

**Known.** Fewer test runs through batching, prediction and speculation; faster naming of one culprit; scheduling agents by scope.

**Open.** Naming the *pair* that fails only together, among patches written at the same time by agents, with a semantic prior. This is R1 again. Xia et al. (arXiv 2609.25396) name failures that need three or more changes as open.

**Baseline.** Not "test every merge", which no large project does. A reviewer will ask for a batching queue with bisection, an adaptive batch size, changed-file test selection, and dd or an adaptive hypergraph learner for interacting pairs.

**Verdict: drop as a contribution.** Keep one small simulation as a systems measurement: runs and time to culprit against *N*, with those baselines, reported even if Helix loses. Our suites run in seconds, so savings in test runs would have to be modelled, not shown.
**Reopen only if** real batches of 20 or more concurrent patches with slow suites become available.

### I1. Token cost of coordination

**Closest prior work**

- Destefanis and Aste, *When Agents Coordinate*, arXiv 2608.16801 **[O]**. 1,902 runs. Shared files instead of messages cut output tokens by about 42% at eight agents on one task and *raised* them on another. **Most throughput is cached context, read again on every turn.** At sixteen agents a
  mandatory rule cost 578k tokens against 333k for the same success.
- CoAgent, arXiv 2606.15376 **[O]**. Concurrency control for agents, at 5 to 10% more *priced* tokens than serial execution, against 28 to 48% for optimistic control with restarts. **This is the number a reviewer will hold against twice the tokens.**
- ParallACT **[O]**. Messages raise effective cost from 1.17 to 1.42 on contradictory pairs, while the pass rate goes from 16% to 20%. It weights output 5 times and cache reads 0.1 times.
- *Token Reduction Is Not Cost Reduction*, arXiv 2607.12161 **[O, abstract]**. Compression cut tool output by 38.4% and *raised* the billed cost by 6.8%.
- STORM **[O, abstract and cost tables]**, Librarian (arXiv 2605.27787), PSMAS (2604.17400), Tokenomics (2601.14470), PACE (2611.17610) **[O, abstracts]**: cost per score, removing repeated exploration, activating fewer agents, cost by phase, and comparison at equal compute.

**Known.** That coordination costs tokens, how much in several designs, that cached reads dominate, and most ways to save.

**What our pilot shows (development data, 8 cases, one seed, not a result).** Summed from `benchmark/live/cost-pilot.jsonl`.

| | C7 Helix | C8 merge queue | Ratio |
|---|---|---|---|
| All tokens | 973,021 | 457,594 | 2.13 |
| of which cache reads | 778,410 | 324,682 | 2.40 |
| Cache writes | 154,789 | 97,606 | 1.59 |
| Output | 39,526 | 35,076 | 1.13 |
| Requests | 120 | 96 | 1.25 |
| **USD** | **0.0469** | **0.0330** | **1.42** |
| Tokens up to each agent's first finish | 746,240 | 372,088 | 2.01 |

- **88% of the extra tokens are cache reads**, and 73% of them arise *before* the agent first finishes. So they come mostly from a longer context and more turns while working, and less from repairs after a conflict.
- The mean context per request (input, cache writes and cache reads) is about 7,800 tokens against 4,400. The first things to examine are the fixed text C7 adds to every request (tool definitions, instructions, context package) and the 17 extra plan declarations.
- "Twice the tokens" is true, but 1.42 times the money is the fairer figure. Report both.

**Open.** We found no measurement of what one mid-task notice costs a coding agent in cache rewrites and extra turns, by time of delivery. AgentRadio (arXiv 2607.28430) **[O]** delivers messages passively and argues that this adds no model calls. This is a minor result.

**Baseline.** C8 at equal completion, in USD and in uncached tokens; C7 with each part removed in turn; one agent doing both tasks one after the other.

**Verdict: do it as engineering, make no novelty claim.** Without it, any gain in completion can be explained by the larger budget (PACE's argument).

### Two stronger directions

**S1. Ask both authors what the concrete input should give.** *Tried on 2026-12-26 and dropped; the proposal below is kept as it was written.*

> **Negative result (development data, [s1-pilot.md](s1-pilot.md)).** S1 failed both parts of a pass mark fixed before the runs. On 19 suspected conflicts and 22 controls its balanced accuracy was **0.70**, against **0.95** for one judge that sees both patches and 0.95 for a writer in the style of
> ConflictLens. It flagged **12 of 22 controls**, where at most 0.20 was allowed.
>
> **Reason: an author who does not know of the other change cannot judge it.** Both authors had an answer for only 26 of 96 probe functions. Otherwise one author judged alone, from its own code, and took the other's intended change for a fault.
> The risk named below, two authors making the same mistake, occurred 0 times. Telling the authors about the other change turns S1 into the plain judge at a higher price.
>
> Two cautions. With baselines at 0.95 the required lead of 0.10 could not have been reached by any method; the false alarms fail on their own. And the cases are small and show the judge everything, so 0.95 is no estimate for real repositories. **The gap in the literature was real, but the idea does not work in this form.**

 Take one input to the reader and ask each agent *separately*, from its own task and patch, what the merged program should return. Three outcomes follow: both agree with the merge (clear it), both agree with each other
but not with the merge (conflict, and the agreed value is the missing assertion), or they disagree (the tasks contradict each other, so escalate).

- *Why it fits.* It supplies the oracle that I2 lacks, needs both authors alive with their intent, and leaves a regression test behind. It also handles new readers, for which I2's comparison is empty.
- *Prior work.* TiCoder, arXiv 2208.05950 **[N]**, asks a *user* to confirm tests. CONTRA, arXiv 2610.01769 **[O, abstract]**, finds questions by comparing programs on shared inputs. Testora judges the intent of *one* change. **We did not find the two authors of concurrent changes used as each
  other's oracle.** This is the direction with the largest apparent gap.
- *Baselines.* One LLM judge that sees both patches (Testora's design), a targeted LLM test (ConflictLens), and C8.
- *Main risks.* Both agents may be wrong in the same way, because they share a model; an agent may defend its patch; and it needs an input that reaches the difference. Pilot it on development conflicts *and* controls. **Drop if** a single judge does as well at lower cost.

**S2. What must a message contain, and when must it arrive?** Extend R5 to a controlled comparison at an **equal token budget**: nothing, a reminder without content, affected symbols, the other side's diff, a witness, a failing test; each delivered during work or after the merge.

- *Why.* Xia et al. name this experiment as future work: affected-symbol lists against completed edits "using the same token budget, would show how message content and timing affect recovery". Existing evidence points both ways: 82% recovery with a perfect message,
  but +0 points from conflict reports (arXiv 2603.24284).
- *Fit.* The system can already produce most of these messages, and a negative result is still informative. It gives I2 a place even if replay detects little.
- *Baselines.* The arms themselves; C8 is the failing-test arm. *Risk:* others are likely to be running it, and the number of runs needed may exceed the budget. Fix the primary contrast first: **witness against symbols only**.

### Limits of this search

- Three rounds of arXiv queries, about ten web searches and some 40 downloaded papers, in one day. **Not searched:** ACM, IEEE Xplore and Scopus full text, patents, and non-English venues. Citations were not followed systematically.
- Many arXiv phrase queries returned nothing, including those for semantic merges by parallel agents. That is weak evidence, because the queries matched exact words in abstracts.
- Most 2026 sources are preprints. Their numbers are the authors' own and come from different models and tasks, so they must not be compared with each other or with ours.
- Not opened: Elbaum et al. (TSE 2009), Semex (ESEC/FSE 2015), TiCoder, the SBES 2026 study of agents resolving merge conflicts, and the documentation of bors, Zuul, GitHub and GitLab merge queues.

## Direction W: suspicion-guided witness tests

Added 2026-12-26, before the agenda's studies W1 and W2 ran. The three questions are called W-a, W-b and W-c here, so as not to confuse them with those studies. The writer is ConflictLens's second stage and **no claim is made for it**.

**The closest work, for all three questions: ConflictLens, SEKE 2025 [O].** On 85 Java merges:

| Method | Precision | Recall |
|---|---|---|
| Rule-based static analysis (DSC) | 0.43 | 0.61 |
| Plain LLM without the pipeline | 0.44 | 0.41 |
| LLM locates the conflict, no test | 0.64 | 0.86 |
| LLM writes tests, no location given | 0.85 | 0.58 |
| Both stages | 0.91 | 0.76 |

- Naming the place raised the writer's recall from 0.58 to 0.76, and the authors say it cut the search space by 63%. **So "a pair helps the writer" is known.**
- **The stage it calls static analysis is an LLM prompt, not a program analysis.** It handles one merge of two branches, and does not report cost against the number of changes.
- Its plain LLM did far worse (0.41 recall) than our judge (18 of 19). Our cases are therefore probably easier, or our prompt gives more away. A reviewer will see this at once.

### W-a. Static suspicion as a filter among N changes

> **Outcome (development data, [w-study.md](w-study.md)).** Failed. One prompt with all patches: 16 of 19 pairs, 0.0018 USD per stream. The filter: 15 of 19, 0.0042 USD. The per-landing arm that this section asked for cost 0.0141 USD. The baseline that decided it, one prompt, is the second in the list below. The product uses it.

**Closest prior work**

- **TOM, Ji et al., *Automated Regression Unit Test Generation for Program Merges*, arXiv 2003.00154 [O].** Uses *dependency analysis* to find methods affected by every branch and generates tests only for those. It covers merges of **more than two parents**. This is the static filter before test generation, without an LLM.
- ConE, Microsoft, arXiv 2101.06542 **[O, abstract]**. A cheap overlap filter over open pull requests: 775 recommendations from 26,000 pull requests, over 70% rated useful.
- MergeGym, arXiv 2610.04779 **[O]**. Ranks pairs of agent pull requests: 33% of the replay budget finds about 81% of conflicts. The same shape of claim, **for textual conflicts only**; it says that build and semantic conflicts were not evaluated.
- SubmitQueue **[O]**. A build-target conflict analyser that spares independent changes from each other's queue.
- LineBreaker, arXiv 2405.01668 **[O, abstract]**. A small model filters before a costly one. **So the filter need not be static analysis.** Tencent study, arXiv 2601.18844 **[O, abstract]**: static analysis followed by an LLM removes 94 to 98% of false alarms, at 0.0011 to 0.12 USD an alarm.
- `pr-conflict-radar` (GitHub) **[O, page read through a summary]** simulates all pairs of open pull requests, without a model or tests.

**Known.** A cheap filter before an expensive check; dependency analysis to choose where merge tests go; ranking pairs under a budget.

**A flaw in the argument: the checks need not grow with N squared.** A queue lands changes one at a time. One call per landing, "this change against everything landed since its base", is **N calls, not N(N-1)/2**. At N = 16 that is 16 calls against 120.
At the pilot's 0.0011 USD a call, all pairs cost about 0.13 USD, one call per landing about 0.02 plus longer prompts. For scale, 16 agent tasks cost about 0.033 USD in the C8 pilot runs. All pairs would be absurd, but it is not the baseline to beat.

**Narrowest open claim.** "In streams of N concurrent changes, program dependencies between changes reduced the cost per *semantic* conflict found by X against one check per landing, at no lower recall." We did not find this measured.

**Baselines a reviewer would demand**

- **one writer call per landing against all changes landed since the base (missing from study W2, and probably the strongest)**;
- one prompt with all patches; the writer on every pair;
- trivial filters: same file, a shared identifier, import distance;
- a small model as the filter; a random filter with the same number of calls;
- prompt caching switched on for every arm.

**Two changes we advise before study W2 runs**

1. Add the per-landing arm and the shared-identifier filter.
2. The pass mark compares cost only with arms "that reach the recall of (c)". A detector with poor recall could pass. Add a floor: recall of (c) no more than 0.05 below the *best* arm.

**Verdict: pursue as a measurement only, expect a small effect.** The idea of the filter is not new. **Drop if** the per-landing arm is as cheap at equal recall.

### W-b. The failing witness as the validation step, returned to the agent

> **Outcome so far.** The queue landed 1 of 30 conflict runs unnoticed; 3 from 2 cases were needed, so there is no study with agents. The product's check met its mark on development streams (W3: 16 of 19, 15 without guards). On unseen repositories it met its mark (W4: 14 of 15) without a benefit over asking only, and on 100 real merges it accepted nothing (W5). Agents have not been shown to benefit from a witness.

**Closest prior work**

- *Authority at Commit Time*, arXiv 2609.31490 **[O]**. **Optimistic concurrency control, a semantic verifier at commit, and reject-and-rerun**, for the effects of agents in organisations, not for merging code. We saw no generated tests in it.
- *From Version Conflicts to Decision Conflicts* (ATR), arXiv 2609.08015 **[O, abstract]**. Rechecks the executable conditions that a change affects. The developer has to write them.
- CoAgent, arXiv 2606.15376 **[O]**. The run-time system informs, the agent repairs. REVISE, arXiv 2609.00643 **[O, abstract]**: recovery after a revision through dependencies. Assay, arXiv 2609.36170 **[O, abstract]**: evidence goes stale when its dependency cone changes.
- *Just-in-Time Catching Test Generation at Meta*, arXiv 2601.22832 **[O]**. **Tests written to fail, before a change lands.** 22,126 tests were analysed; of 41 catches reported to engineers, **8 were confirmed**. It concerns one change at a time and reports to people.
- ExecCritic, arXiv 2609.09133 **[O, abstract]**. One agent writes and freezes tests, another revises the code from their failures. Again one change.
- CAID, arXiv 2603.21489 **[O, abstract]**: several agents, integration checked by existing tests. Shepherd, arXiv 2605.10913 **[O]**: a supervising model that steps in while two agents work raises CooperBench from 28.8% to 54.7%.
- MergeGym, Claim Plane and ATM (arXiv 2607.00041) decide by scope before or at the merge, and not by behaviour.

**Known.** Each part: semantic validation at commit, informing instead of aborting, tests written to fail, and repair from generated tests.

**Narrowest open claim.** "For conflicts between concurrent coding agents that **no existing test reveals**, a generated failing test returned at validation raised combined completion by X points over a merge queue, and by Y over the judge's written reason alone." **We did not find this combination or its measurement.**

**Baselines a reviewer would demand**

- the merge queue with existing tests only (C8);
- **the judge's reason as text, without a test.** It costs about half as much and separates "being told" from "being shown";
- a request to the second agent to test its change against the landed one (the earlier `merge_queue_tests` arm);
- a supervising agent that sees both patches;
- one agent that does both tasks in turn.

**Risks to measure**

- **A wrong test is a wrong abort, and worse:** the agent may change correct code to satisfy it. Of LLM-written regression tests on 145 pull requests, 8 to 17% asserted *faulty* behaviour (arXiv 2610.11835 **[O, abstract]**). Report harm on controls, and grade with hidden tests, never with the witness.
- The witness must be sound before use: run twice, and, where both exist, pass on the reader's own branch.
- Headroom: with both sides' own tests present, 21 of 22 development conflicts already fail on the merge. The claim lives only on the rest, so **how often real agents leave such gaps must be known first**. Without that number the result is about constructed cases.
- The content may not matter (arXiv 2607.28871, see I2).

**Verdict: pursue. The best candidate for a system claim**, as a measured combination and not as a new mechanism. **Drop if** the judge's text does as well, or controls lose completion.

### W-c. When does static analysis still help?

**Closest prior work**

- ConflictLens's own table **[O]** compares static, LLM and combined detection, at one size and for two branches.
- *How Much Static Structure Do Code Agents Need?*, arXiv 2606.26979 **[O]**. Call and inheritance links given to an agent add 2.2 points in locating functions, and halve the variation between runs. The effect **depends on repository size** and is most reliable at 10,000 to 50,000 lines. **The nearest study in design, for finding code and not for conflicts.**
- Co-Coder, arXiv 2606.00953 **[O, abstract]**. Static dependencies used to divide work: up to 14 points more passes and 35% lower cost, most on projects with dense dependencies.
- The Tencent study and LineBreaker, as above. *The Effect of Pointer Analysis on Semantic Conflict Detection*, arXiv 2507.20081, and RefFilter, arXiv 2510.01960 **[RefFilter: O, abstract; the other: N]** improve static detectors without comparing them with an LLM.

**Known.** That combinations beat either part on single merges, and that the value of static structure for agents varies with size.

**Narrowest open claim.** "For semantic conflicts between concurrent changes, static suspicion improved recall or cost over a model that sees all patches only beyond S lines or N changes." **We found no study that varies repository size, number of changes and hidden tests for this task.** The negative form is as useful:
"up to S and N, no benefit larger than a margin fixed beforehand".

**What we have (development data, not a result).** The detector alone reaches 0.77 balanced accuracy, the judge 0.95. But **the judge was given the pair**, for 16 cases chosen by hand. How it does without a pair is study W1 and has to come first.

**Baselines a reviewer would demand**

- the model with all patches and no pair;
- **an agent with search tools in the repository.** On a large repository a single prompt cannot hold the code, so comparing with it alone would favour static analysis unfairly;
- shared-identifier retrieval, and DSC-style rules; at least two models, one of them strong;
- the detector's pair, *and a wrong pair*, to see whether the hint or its correctness helps.

**Risks.** Planting the same conflict in repositories of different size changes more than size. A negative answer needs an equivalence margin and enough cases, not just a difference that is not significant. Only one small model and small synthetic cases exist so far. The 4 USD cap probably allows an exploratory
study and not a confirmatory one.

**Verdict: pursue. The best candidate for a paper that stands whatever the outcome**, provided that it uses real repositories of clearly different sizes. **Reduce to a paragraph** if only the small development repositories can be used.

### Order and limits

*(Overtaken: W1 showed that the model needs no pair on these cases, and the simple design was taken.)* **Order:** study W1, the comparison without a pair, decides the rest. If the model needs no pair, report W-c as a negative result on these small cases, use the simple design in the product and carry on with W-b, which does not need the detector. If it does, run study W2 with the added arms.
**No part is a new method.** The contribution, if any, is measurement.

**Limits of this search.** 44 arXiv queries and six web searches in one day, and 33 further papers downloaded, most read as an abstract with selected passages. Many exact-phrase queries returned nothing, among them those on interacting changes and on validation for coding agents. Not searched: ACM and IEEE full text, patents, and closed products,
where checks of concurrent pull requests by a model may well exist. **[N]**: the Barbosa et al. journal version, JSERD 2026, was not re-read for this section.

## Update: queues, rates and generated tests

Added 2026-12-26, late evening, when the paper's question became: *when does coordination above Git help, and when is a merge queue that tests the merge enough?* Seven web searches and seven more documents; the figures of the older ones were checked again.

**Rates of semantic conflicts in real merges**

| Study | What it counts | Result | Fit with our R4 |
|---|---|---|---|
| Brun et al. 2011 **[O]** | tests fail on a clean merge, three projects | 6% of merges, build failures 1% | We found no condition that both parents pass |
| Kasi and Sarma 2013 **[O]** | the same, four projects | 5.6 to 35% | as above |
| Shen et al. 2023 **[O]** | automatic merge, both parents pass, Java | 33 of 117,218 scenarios | Same rule as ours. The denominator includes scenarios that were never tested, so it is a lower bound and no rate |
| Muylaert and De Roover, MSR 2017 **[O]** | **recorded** merge commits that break a passing build, 348 Java and Ruby projects | median 2.34%, against 6.90% for regular commits | Recorded commits hide what was repaired before committing, as in our 11 Pygments merges |
| SubmitQueue 2019 **[O]** | changes that are fine alone and break together, among *potentially conflicting* ones in two monorepos | 5% for two, 40% for 16 | A different population: overlapping, not yet integrated changes. **The strongest evidence against "rare"** |
| Xia et al. 2026 **[O]** | mined pairs run by agents | 1 of 834 | |

Barros Filho and Borba, arXiv 2404.08619 **[O, introduction]**, summarise earlier rates as 3 to 28% and call them imprecise. **We found no study from 2024 to 2026 that measures the rate, and none for Python.** Studies of agents' pull requests count textual conflicts only (arXiv 2604.03551, 2607.04697, 2610.04779).
The observation that recorded merges hide repaired conflicts seems obvious once stated. We did not see it measured, and did not search for it exhaustively.

**Queues and batching**

- GitHub's merge queue and GitLab's merge trains test each change together with the target branch and the changes ahead of it. A failing change is removed and the rest is rebuilt. **[O, documentation pages, read through a summary]** So "tests the merge" is a standard product. Neither page mentions bisection.
- *BulkPR-Bench*, arXiv 2608.02685 **[O, main parts]**. 581 written pull requests on 18 repositories; an agent picks and orders a safe subset. **Includes a merge queue as baseline**, and hidden checks that public tests miss. Three of six models beat the best sequential policy (53.1%) on its main score, and only 8 of 324 runs handled a queue exactly.
  **The closest work to our question that we had missed.** Difference: its agents choose among finished changes and do not repair them, and its relations are constructed.
- SubmitQueue, *CI at Scale*, Najafi et al., parallel batch testing and risk-aware batching **[O]**: see R1 and I3.

**Generated tests for merge conflicts**

- Barbosa et al., JSERD 2026 **[O]**, the journal version of arXiv 2507.06762: no single model beat the classical generators, several together did, with three additional conflicts. The abstract's "200%" refers to that small count.
- ConflictLens, SMAT, TOM and the Meta study **[O]**: see W above. Precision on *real* merges is known from ConflictLens (0.91 on 85 labelled merges). **We found no measurement on a sample of merges that pass their tests**, which is what W5 does.

**Limits of coordination for agents**

- *Decentralized Agent Swarms*, arXiv 2612.31265 **[O, abstract]**: more parallel activity does not reliably add up; restricting agents to pull requests cost less than 3% of the score.
- *When Are Parallel Subagents Effective for Coding?*, arXiv 2611.33893 **[O, abstract]**: 1 to 5 points at up to 3.8 times the cost.
- We found no paper that compares a coordination layer with a merge queue at equal cost and reports no advantage. That is weak evidence of a gap: such results are rarely published.

**Not opened [N]:** PRioritize (Jungwirth et al., 2025) and Olmedo et al., both on ordering queued pull requests and known only from BulkPR-Bench; MCon4J beyond TOM's preprint; the documentation of bors, Zuul and Mergify.

## Recommended order

**Done since:** freeze, W4, W5, and the free replay of the blind and held-out cases; the paid comparison was not run. **Next:** natural conflicts confirmed by people outside the project, then larger repositories with slow suites and a second model, because these are the conditions under which the main result could change.

**After S1 failed (earlier):** the judge and the writer *without* a pair (study W1); then W-b on conflicts that no existing test reveals; then W-c if real repositories of different sizes are available. The orders below are earlier still and kept for the record.

**For the improvement round:** I1 first, because it is needed for any fair comparison; then the I2 count without a model; then a small S1 pilot on development conflicts and controls; then S2 in place of the plain R5 pilot. I3 last, if at all. The earlier order follows.

1. **R5 pilot** on development cases, because it decides whether the main claim survives.
2. **R6 without agents** (false-clear rate on development cases and planted faults), which needs only CPU time. The live comparison is withdrawn.
3. **R4 yield pilot**, which needs only CPU time.
4. **R3 table**, from runs already made.
5. **R2 pilot**, once run-time traces are reliable.
6. **R1**, only if there are realistic batches of ten or more concurrent patches.

Publishability depends on R5, R6 or R4 producing a measured result. **The architecture alone would not support a novelty claim.**

## Update of 2026-12-27: finding conflicts in history (W7, W8)

Eight web searches, not systematic. **Neither idea is new, and no novelty is claimed for either.**

**Later tests as retrospective witnesses (W7).** Prior work exists.

- Song et al., *RegMiner*, ISSTA 2022, arXiv 2109.12389 **[O]**. Moves the test of a repairing commit back through the history until it finds the commit that introduced the regression. 1,035 regressions from 147 projects. The same mechanism, aimed at commits in general and not at merges.
- Maes-Bermejo et al., *Hunting bugs*, Empirical Software Engineering 29(3), 2024 **[O, abstract only]**; the publisher's page could not be opened. Transplants regression tests to past snapshots of Defects4J; of 809 bugs, 95 introducing changes identified precisely.
- Ji et al., *Evolutionary Conflict Checking*, arXiv 2009.10340 **[O]**. Runs a generated test on later versions and finds that a regression existed for a year.
- Shen et al., TOSEM 2023 **[O]**. For merges with failing builds or tests, checks the developers' version and up to three later commits, and compares Git's result with the first one that works.

What we did not find: this applied to merges with the condition that both parents pass. That is a narrow difference and gave no confirmed case.

**Clean merges whose recorded tree differs from Git's result (W8).** Prior work exists for the parts.

- Git itself: `--remerge-diff` repeats a two-parent merge and shows the difference from the recorded commit **[O, documentation]**.
- Shen et al., TOSEM 2023 **[O]**, as above: the recorded version as evidence of a repair, starting from failing merges and not from differing trees.
- Zhang et al., arXiv 2111.11904 **[O]**: later repairs as ground truth for merged code that does not compile.
- Isemoto et al., ICPC 2022, arXiv 2204.04423 **[O]**: merge commits with additional changes; co-changes from newly added changes in 6 of 40 sampled merges.
- Sousa et al., SafeMerge, 2018 **[O]**: in 235 of 1,998 merges where both sides modify a source file, one method is modified on both and the result differs from base and both sides. This is about combined edits and not about edits by hand.

What we did not find: a count of textually clean merges with different program code, or tests run on both trees to confirm conflicts from them. It may exist; Git's glossary defines an "evil merge" as one that introduces changes found in no parent **[O, documentation]**, and we found no study under that name.
