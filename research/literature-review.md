# Literature review: semantic concurrency control for parallel coding agents

Search date: 2026-12-26. Novelty consequences are in [related-work-matrix.md](related-work-matrix.md) and
[novelty-check.md](novelty-check.md). Bibliographic records are in [paper/references.bib](paper/references.bib).

## 1. Method

**This is a scoping review, not a systematic review.** One reviewer, one day, no second screener and no
inter-rater check. Work that is absent here may exist.

**Search.** 63 general web-search queries, followed by backward reference chasing from the closest papers.
ACM, IEEE and Scopus were not queried through their own search interfaces, so paywalled work without a public
copy is under-represented. Queries by group (abridged; near-duplicates removed):

| Group | Queries |
|---|---|
| Agents: coordination | `ParallACT parallel coding agents paper arXiv`; `"Passes Alone, Fails Together" coding agents semantic conflicts arXiv`; `multi-agent software engineering merge conflicts parallel coding agents worktrees coordination benchmark arXiv 2026`; `merge queue parallel AI agents many concurrent patches group testing interacting subset "higher-order" conflicts integration N agents arXiv 2026` |
| Agents: transactions | `optimistic concurrency control LLM agents transactions shared state arXiv 2026`; `semantic transactions coding agents repository read set write set concurrency control parallel agents arXiv 2026`; `write skew coding agents git worktrees semantic conflict snapshot isolation LLM agents stale read assumption invalidation`; `isolation levels anomalies taxonomy multi-agent LLM coding stale read lost update write skew phantom ...`; `coding agent context read set completeness missed dependencies observed reads ...` |
| Merging | `SafeMerge verified three-way program merge OOPSLA 2018 ...`; `SMAT semantic merge conflict detection unit test generation behavior change`; `semistructured merge rethinking three-way merge Apel FSTMerge ...`; `static analysis semantic interference detection merge conflicts lightweight Borba ...`; `Horwitz Prins Reps integrating noninterfering versions of programs ...`; `LLM generate tests detect semantic merge conflicts Borba ...` |
| Conflict rates | `empirical study build conflicts test conflicts merge scenarios frequency Travis GitHub Java ...`; `dataset merges clean textual merge test failures large scale AI agent pull requests ...`; `Python projects merge semantic conflicts dataset replay tests both parents pass merge fails ...` |
| Awareness | `Palantir early detection of configuration management conflicts ...`; `Crystal proactive detection of collaboration conflicts ...`; `Kasi Sarma Cassandra proactive conflict minimization ICSE 2013 ...` |
| Testing, impact, history | `Ekstazi practical regression test selection ...`; `Rothermel Harrold safe efficient regression test selection ...`; `Chianti tool for change impact analysis ...`; `Zimmermann mining version histories to guide software changes ...`; `predictive test selection OR speculative merge queue "SubmitQueue" ...` |
| Fault isolation | `batch testing culprit finding continuous integration bisection ... risk group testing arXiv`; `group testing pairwise interactions "faulty interactions" locating arrays detecting arrays ...`; `learning hidden graph hypergraph edge-detecting queries ...`; `Zeller Hildebrandt ... "yesterday my program worked" interference of changes complexity`; `minimal failure-causing schema identification ... Bayesian hypergraph` |
| Completeness | `recall of static call graphs dynamic unsoundness study ...`; `capture-recapture software inspections defect content estimation ...`; `combining static and dynamic call graphs estimate missing edges capture-recapture OR "Lincoln-Petersen" OR "Chao" ...` |
| Architecture, memory, benchmarks | `architecture recovery techniques comparison ...`; `Understanding software architecture erosion ...`; `repository memory for coding agents ...`; `SWE-bench variants: ...` |
| Databases, CRDTs | `Kung Robinson On optimistic methods for concurrency control pdf forward backward validation Härder ...`; `Berenson critique of ANSI SQL isolation levels write skew; Cahill ...; Fekete ...`; `Weihl "Commutativity-based concurrency control ..." ...; Garcia-Molina ...`; `Shapiro ... "Conflict-free replicated data types" SSS 2011` |

**Inclusion.** (a) It defines, detects, prevents or measures non-textual interference between concurrent changes;
or (b) applies concurrency control to LLM agents; or (c) is a foundational source for a concept our model uses;
or (d) is a benchmark or method that our evaluation depends on. **Exclusion.** Vendor blogs and secondary
summaries, unless they are the only statement of an idea (one blog post and one repository qualify, and are
labelled).

**Opened means opened.** Sources in sections 2 to 11 were opened as full text, and at least the abstract and the
passages behind the statement were read; most were not read cover to cover. Numbers come from that text, not from
search summaries. Section 12 lists relevant work that could **not** be opened; nothing here relies on it. Many
2026 items are arXiv preprints, some by a single author and without peer review that we could confirm. Their
numbers are the authors' claims.

## 2. Does the problem exist?

**Passes Alone, Fails Together** (Xia, Wu and Park; STALE benchmark; arXiv 2609.25396, doi 10.1145/3842650.3843171)
is the closest statement of our problem. It counts tests that pass with each patch alone and fail with both, on
one common test suite. Findings that bind our design:

- *Constructed* tasks (12 Django helpers, 3 mechanisms): 105 of 108 runs (97%) interfered. An oracle message
  describing the other change recovered 89 of 108 (82%).
- *Mined* tasks: after a grading error was corrected, only 1 of 834 runs on 417 real Django pull-request pairs
  interfered. Reviewed history rarely retains the failure.
- The grading error is instructive: grading solo and merged patches with different test sets creates false
  interference. The same combined suite must run in every condition, with agent edits to tests discarded.
- Left open by the authors: messages that agents can generate during execution, a comparison with
  affected-symbol lists at the same token budget, and more than two tasks, where a failure may need three changes
  "even if every pair works correctly".

**ParallACT** (Mediratta et al., arXiv 2611.00314) has 155 instances, 85 contradictory and 70 complementary, built
from SWE-Bench Pro. With Opus 4.8, unaware parallel agents reach 16% / 57% where a single informed agent
reaches 62% / 86%. A communication channel recovers only a small part, at extra token cost. A plain sequential
hand-off recovers much more (54% / 77%) at similar token cost, so *sequential work is a strong baseline*. The set is
diagnostic and does not estimate prevalence.

**CooperBench** (Khatua et al., arXiv 2601.13295) reports about 30% lower success, on average, when agents work
together than when one agent does both tasks. **CodeCRDT** (Pugachev, arXiv 2510.18893) reports between 21.1%
speedup and 39.4% slowdown over 600 trials, and a preliminary 5 to 10% rate of semantic conflicts despite
character-level convergence.

**Textual conflicts are common and are a different problem.** AgenticFlict (Ogenrwot and Businge, arXiv 2604.03551)
finds 27.67% of more than 107,000 processed agent pull requests conflict textually. Xu et al. (arXiv 2607.04697)
report 41.7% for cross-agent pairs against 19.8% for same-agent pairs. Neither measures behaviour. MergeGym
(Subramanian et al., arXiv 2610.04779) also stops at textual conflicts.

**Human-era rates** depend heavily on the denominator:

| Study | Denominator | Build | Test |
|---|---|---|---|
| Brun et al., Crystal (ESEC/FSE 2011; TSE 2013) | merges of Git, Perl5, Voldemort | 1% | 6% |
| Kasi and Sarma, Cassandra (ICSE 2013) | all merges of 4 projects, by the counts in its Table I (the prose says clean merges and correct builds) | 2.1 to 14.7% | 5.6 to 35% |
| Shen et al. (TOSEM 2023) | 117,218 scenarios in 208 Java repositories, 15,886 of them textual | 79 scenarios | 33 scenarios |
| Da Silva, Borba and Pires (JSEP 2022) | 4,252 classified scenarios, 451 Java projects | 65 scenarios | not studied |
| Muylaert and De Roover (MSR 2017) | *recorded* merge commits after a passing build, 348 Java and Ruby projects | build and test together: median 2.34% (regular commits 6.90%) | |
| SubmitQueue (EuroSys 2019) | *potentially conflicting* pending changes in two monorepos | build and test together: 5% for two changes, 40% for 16 | |

Shen et al. label a test conflict only when both parents build and pass; the earlier studies are looser. We found
no study that replays Python merges under a both-parents-pass rule. Our own replay ([realmerges.md](realmerges.md)) gives 12 of 380,
11 of them from one project. Newer sources on rates, queues and generated tests are in [novelty-check.md](novelty-check.md), "Update".

## 3. Semantic merge conflicts

**Definitions.** Horwitz, Prins and Reps (TOPLAS 1989) define integration of non-interfering versions, note that
deciding behavioural difference is undecidable, and use a safe slicing-based approximation. SafeMerge (Sousa, Dillig
and Lahiri, OOPSLA 2018) defines *semantic conflict freedom* over the outputs of base, both variants and the merge.
It verified 39 of 52 real merge scenarios and found eleven real violations.

**Tests.** Da Silva et al. (ICSME 2020; JSS 2024) generate unit tests as partial specifications. A conflict is
reported if a test passes on one parent and fails on both base and merge, or passes on base and both parents and
fails on the merge. The JSS study detects 9 of 28 known conflicts, so *test-relative detection misses most of
them* in that setting. Barbosa et al. (arXiv 2507.06762) add LLM-generated tests and report promise with high cost. Ji
et al. (arXiv 2003.00154) generate regression tests for merges.

**Static analysis.** Santos de Jesus et al. (arXiv 2310.04269) report F1 0.50, precision 0.43 and recall 0.60 on 99
units. RefFilter (Lira et al., arXiv 2510.01960) removes 32% of false positives by filtering refactorings.
**Bucond** (Towqir et al., ASE 2022) compares program graphs of base, left and right against 57 patterns, such as one
branch adding a reference to an entity that the other removes. It reports 100% precision and 88 to 100% recall.
*Our removed, renamed and signature-changed signals are therefore established technique.*

**Structure.** Semistructured merge (Apel et al., ESEC/FSE 2011) reduces textual conflicts and does not address
behaviour.

## 4. Awareness and early detection

Palantír (Sarma, Redmiles and van der Hoek, FSE 2008) shares workspace events and flags *indirect* conflicts caused
by changes to public methods and variables. Crystal speculatively merges, builds and tests in the background.
Cassandra schedules tasks to avoid predicted conflicts. Early semantic warning, speculative combined
testing and conflict-aware scheduling thus predate LLM agents by more than a decade.

SubmitQueue (Ananthanarayanan et al., EuroSys 2019) speculatively builds combinations of pending changes, uses a
learned success model and a conflict analyser, and lands only changes that keep the mainline green. Juloori et al.
(arXiv 2501.03440) refine it. *Our rule of never committing against an unvalidated trunk head is the merge-queue
invariant.* A merge queue is a necessary baseline.

## 5. Concurrency control for LLM agents (2025 to 2026)

This area filled quickly in 2026, and most of our individual mechanisms already appear in it.

**Coding repositories**

- **Claim Plane** (Nikolaev, arXiv 2607.21909; study arXiv 2608.00947): versioned change intents bound to a base
  commit, over symbols, contracts, routes, schemas and config; dependency invalidation; re-admission; outcomes
  including notify, serialise and replan. It is pre-write admission and says it is no substitute for tests or
  behavioural verification. On 30 CooperBench pairs with three seeds the static policy raised pair pass from 23.3%
  to 50.0% (+26.7 points, 95% CI 9.6 to 60.0), but 96.7% of runs were serialised.
- **STORM** (Liu et al., arXiv 2605.20563): file-level optimistic control over read dependencies at write time. The
  authors list file granularity as a cause of false rejections.
- **AECP** (Xue et al., arXiv 2610.06481): contract artifacts, static mismatch checks, and consumers registered on
  symbols who are marked stale and must revisit revised contracts.
- **NP-Bench / Nerveplane** (Muku, arXiv 2610.07261): planning reaches 9/9 where blind work reaches 1/9 in a
  deterministic setting. A reactive warning reaches 4/9 there and does no better than nothing with live agents, who
  knew something might change and still coded to the old contract. An explicit plan carrying the contract worked.
- **TMerge** (Zhang and Huang, arXiv 2612.14219): validated replay of agent work on the latest committed workspace,
  in a serialisable publication order; 32% faster than serial on average over 40 task groups.
- **ATM** (Huang, arXiv 2607.00041), **CAID** (Geng and Neubig, arXiv 2603.21489), **AgentRoom** (Cho and Lee,
  arXiv 2608.23740) and cohesion-aware partitioning (Yang et al., arXiv 2606.00953) take admission, delegation,
  shared-workspace and task-splitting routes.
- **readset** (GitHub `yuktha-g/readset`; README only): file and hunk read tracking with stale-read validation. It
  states that write skew remains possible.

**General agent state**

- **CoAgent** (Lyu et al., arXiv 2606.15376) detects stale reads at run time and notifies the affected agent, which
  judges and repairs. Prompt warnings alone raised correctness only from 29% to 32%.
- **S-Bus** (Khan, arXiv 2605.17076) reconstructs read sets at the server and separates observable from hidden reads.
  It gives a guarantee over observed reads only. Observable reads covered 26.1% of single-step references.
- **ATR** (Lyu et al., arXiv 2609.08015) stores executable conditions that justify an action and rechecks only the
  affected ones. *This is our executable-assumption idea outside code.* **ShiftGuard** (Zheng et al.,
  arXiv 2609.29522) shows that version guards block harmless races that predicate guards allow.
- **Cordon** (Chen et al., arXiv 2606.17573) already uses the term **"semantic transaction"**, for staged tool effects.
  Atomix (arXiv 2602.14849), Agentic Transaction (arXiv 2608.13900), cognitive serialisability (arXiv 2609.20261) and
  ATCC (arXiv 2603.13906) cover neighbouring transactional designs.
- **Verified anomalies** (Khan, arXiv 2606.17182) formalises four agent concurrency anomalies in TLA+ and a strict
  hierarchy of isolation levels.

**Agenda papers**

- **Tracking State Footprints** (Mraz et al., PVLDB 20(1), arXiv 2610.03140) defines read and write footprints for
  agents, gives a coding write-skew example in which a clean merge breaks, and asks at what granularity reads
  should be tracked and which agent-centric isolation levels are needed.
- **Code as Agent Harness** (Ning et al., arXiv 2605.18747, section 5.2.4) lists as an open problem that each action
  should declare its read set, write set, assumptions, version dependencies, verifier obligations and conflict
  policy. That is nearly our transaction record.
- A position paper (Yang et al., ICML 2026, arXiv 2608.18092) argues that multi-agent systems should prioritise
  concurrency control. Jaffray's blog post (2024) maps the Git workflow to snapshot isolation and names its anomaly
  "merge skew".

**Evidence against us.** *The Specification Gap* (Chacón Sartori, arXiv 2603.24284) built an AST conflict detector
with 97% precision, yet conflict reports added 0 points to recovery, while the full specification restored the
single-agent ceiling (89%). With CoAgent's warning result, NP-Bench's reactive arm and ParallACT, this makes
"notifying the agent helps" a hypothesis to test and not a premise.

## 6. Multi-agent software engineering frameworks

MetaGPT (ICLR 2024) and ChatDev (ACL 2024) coordinate roles through structured artifacts or chat, largely in sequence.
SWE-agent (NeurIPS 2024) and OpenHands (ICLR 2025) provide the single-agent substrate. MAST (Cemri et al.,
arXiv 2503.13657) derives 14 failure modes from more than 1,600 traces, inter-agent misalignment among them. Li et al.
(arXiv 2610.10263) measure 1.41 to 3.31 times the tokens for parallel sub-agents. Token cost must be a primary metric.

## 7. Benchmarks for issue resolution

SWE-bench (Jimenez et al., ICLR 2024) has 2,294 tasks from 12 Python repositories. Variants opened: Multi-SWE-bench
(1,632 instances, 7 languages), SWE-bench-Live (1,319 tasks, 93 repositories) and SWE-Bench Pro (1,865 problems, 41
repositories). They grade one patch at a time, so none measures interference.

Their tests are weak oracles. Wang, Pradel and Liu (arXiv 2503.15223) find 7.8% of plausible patches fail the developers'
own suite and 29.6% behave differently from the reference. SWE-Bench+ (Aleithan et al., arXiv 2410.06992) finds solution
leakage in 32.67% and weak tests in 31.08% of the successful patches it examined. A "pass" in our work has the same limit.

## 8. Repository memory

Wang et al. (ICLR 2026, arXiv 2510.01003) improve issue localisation with memory built from commit history. Stratum (Sehgal
et al., arXiv 2610.36153) reports 21 of 24 against 6 of 24 on its tasks, and that 47% of co-edited file pairs are
structurally disconnected, which supports using history as a separate signal. Coherence debt (Mohammadi et al., arXiv
2608.16630) studies stale context within one agent. Memory is supporting infrastructure here, not a contribution.

## 9. Impact analysis, test selection and co-change

Rothermel and Harrold (TOSEM 1997) define *safe* test selection: under stated conditions no fault-revealing test is
dropped. Ekstazi (Gligoric et al., ISSTA 2015) selects by dynamic file dependencies, reducing test time by 32% on average
over 615 revisions of 32 projects. Symbol-level selection over an incomplete Python graph is **not** safe in this
sense. ROSE (Zimmermann et al., ICSE 2004) mines co-change rules, predicting 26% of further files to change and 15% of
functions or variables.

**Dependency graphs are incomplete.** PyCG (Salis et al., arXiv 2103.00587) reports about 99.2% precision and 69.9% recall.
On real programs DyPyBench (Bouzenia et al., arXiv 2403.00539) finds only 49% of dynamic edges in the static graphs. Samhi et
al. (ISSTA 2024) find that 13 Android analysers miss 61% of executed methods on average. Any guarantee over a statically
inferred read set inherits this gap.

## 10. Architecture recovery and drift

Reflexion models (Murphy, Notkin and Sullivan, FSE 1995) compare an intended high-level model with extracted
dependencies; our boundary rules are a small instance. (The paper's extracted text was unreadable, so we rely on the authors'
abstract page.) Lutellier et al. (ICSE 2015) show that recovery quality depends on
accurate dependencies. Li et al. (arXiv 2112.10934) map 73 studies of architecture erosion.

## 11. Database concurrency control and CRDTs

- **Optimistic control.** Kung and Robinson (TODS 1981) split a transaction into read, validate and write phases. In
  serial backward validation the read set must not meet the write sets of transactions that committed meanwhile.
- **Snapshot isolation and write skew.** Berenson et al. (SIGMOD 1995) define write skew (A5B): two transactions read
  overlapping data, write disjoint items, and break a constraint that each preserved alone. Snapshot isolation admits it.
  Two agents on one base commit with disjoint edits have the same shape.
- **Serialisable snapshot isolation.** Fekete et al. (TODS 2005) characterise the dangerous structure of two consecutive
  read-write antidependencies. Ports and Grittner (PVLDB 2012) implement detection in PostgreSQL and accept false
  positives. We also accept them, but use tests to clear them.
- **Semantics.** Malta and Martinez (arXiv 1003.4828) represent commutativity-based control of abstract data types. Invariant
  confluence (Bailis et al., arXiv 1402.2237) asks when coordination can be avoided without violating invariants, which
  is the question behind "additive changes that nobody depends on raise nothing".
- **CRDTs** (Shapiro et al., SSS 2011; Preguiça et al., arXiv 1805.06358) guarantee convergence of replicas. Convergence is not
  behavioural correctness, as CodeCRDT observes.

The analogy is limited. A database read set is exact; an agent's is not. A database aborts and retries cheaply; an agent
revision costs tokens and may give a different patch. Database constraints are explicit; program intent mostly is not.

## 12. Relevant work not opened

Known only from abstracts, registry records or search results. Do not cite these for specific claims without reading them.

| Work | Seen as |
|---|---|
| Cahill, Röhm, Fekete, *Serializable isolation for snapshot databases*, SIGMOD 2008 | registry record; copies failed to download |
| Garcia-Molina, *Using semantic knowledge for transaction processing ...*, TODS 1983 | abstract |
| Härder, *Observations on optimistic concurrency control schemes*, Inf. Syst. 1984 (usual source for the backward/forward distinction) | registry record |
| Weihl, *Commutativity-based concurrency control for abstract data types*, IEEE TC 1988 | registry record |
| Sarma et al., *Palantír*, TSE 2012 | abstract page |
| Ren et al., *Chianti*, OOPSLA 2004 | abstract (a 2003 IBM report on the prototype was opened) |
| Briand et al., capture-recapture evaluation, TSE 2000; Duran and Wiorkowski, TSE 1981 | registry records |
| Garcia, Ivkovic, Medvidovic, architecture recovery comparison, ASE 2013 | search result |
| Colbourn and McClary, locating and detecting arrays; Angluin and Chen, learning hidden graphs | search results and citations in opened work |
| Nie and Leung, minimal failure-causing schema, TOSEM 2011 | search result |
| Sui et al., call graph recall, ICSE 2020; SWE-ABS; SWE-rebench; ConflictBench | search results |
| arXiv 2609.20050, 2610.00425, 2608.04289, 2605.10913, 2605.25890, 2511.18854 | search results |

## 13. Synthesis

1. The failure is real and easy to construct, and rare in *reviewed* history. Its rate in unreviewed parallel agent work
   is unknown.
2. Every mechanism we use has a precedent. No opened source combines symbol-level versioned reads, executed confirmation
   and in-flight targeted notices for isolated Git worktrees, but Claim Plane, AECP and CoAgent each cover much of it.
3. The most useful open question is empirical, and STALE names it: do messages generated from *detected* changes recover what
   oracle messages recover? Existing evidence is mixed to negative.
4. Read-set incompleteness is the main threat to any guarantee, and it has been measured outside repositories more than
   inside them. On three packages it had not been tuned on, our own graph missed 39 to 54% of the direct calls.
5. Since this was written, development data gave no sign that our notices or our detector beat a merge queue that tests the
   merge, and on blind cases the detector was no better than chance. See [hypotheses.md](hypotheses.md).
