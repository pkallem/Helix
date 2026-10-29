# Formal model

Status on 2026-12-26, late evening, after the transaction code was declared final. Detection, verification, transactions (`manager.py`, `states.py`, `basis.py`, `carry.py`),
scheduling and the witness rule were read, and the pseudocode below follows them. Reading code is not testing it. An earlier version of this file described an older transaction layer; section 9 says what changed.
What the tests and the fault injection cover is in [../docs/STATUS.md](../docs/STATUS.md) and [../docs/reviews/transactions-correctness.md](../docs/reviews/transactions-correctness.md). Types refer to `src/helix/core/models.py`.

## 1. Repository states and versions

A state *s* is a file tree. The trunk is a sequence of states with current head *h*. *Sym(s)* is the set of symbols that the analysers
extract, and the genome gives each symbol *x* a version

> ver_s(x) = (sig_s(x), body_s(x)), or ⊥ if x ∉ Sym(s)

where *sig* fingerprints the interface (`sig_hash`) and *body* the implementation without comments and formatting (`body_hash`). We
assume the hashes do not collide. Equal versions mean equal *own* text after normalisation. They do **not** mean equal behaviour: a callee,
a configuration value or the environment may differ.

*Dep(s)* is the true dependency relation of the program and *D(s)* the relation we extract. In Python, D(s) neither contains nor is
contained in Dep(s) in general: dynamic dispatch hides edges, and heuristic resolution invents them.

## 2. Semantic transaction

> τ = (b, R, W, P, V)

- **b**: base commit (`base_commit`).
- **R**, versioned read set: triples (x, ver_b(x), src), where src is `declared`, `observed` or `inferred`, with a confidence. `observed` entries exist only if a client calls `record_reads` or `trace`; nothing records them automatically.
- **W**, write set: `intended_writes` before work and `actual_writes` afterwards, computed from the semantic diff.
- **P**, assumptions: predicates over states. Kinds `exists`, `signature`, `fields` and `value` are decidable by comparing
  extracted facts. `behavior` and `invariant` are testable only if an executable `check` is attached.
- **V**, validation tests named by the author of the change.

Constraints, expected behaviour, priority and dependencies between transactions are bookkeeping and play no part in the results below.
The term "semantic transaction" is not ours (see the related-work matrix).

**True read set.** *R\** is everything whose change could have altered the agent's patch, including **predicate reads**: "all callers of f",
"no function named g exists". R is an approximation of R\*, and no component can certify that R ⊇ R\*.

**Contract.** For symbol *x*, a versioned record of its signature, fields, stated behaviour and checks (`Contract`). A contract
is a named, shared assumption set. Prose clauses in `behaviors` are not machine-checked.

## 3. Staleness and invalidation

For a read r = (x, v, src) and a head h:

- **interface-stale** if sig_h(x) ≠ v.sig, or x ∉ Sym(h);
- **body-stale** if only the body differs.

An assumption p is **violated** at h if it evaluates to false there, and **suspect** if its symbol is body-stale and p has no executable form.
In this model a transaction is **invalidated** by a move of the trunk from h to h′ if some read becomes interface-stale or some assumption becomes violated. If a read
becomes only body-stale, or an assumption only suspect, the transaction must be **revalidated**; it is not known to be wrong. This follows the
finding elsewhere that stale does not mean unsafe (Zheng et al., arXiv 2609.29522).

**This is a definition and not what the code does.** The code acts only on a certain or a reproduced conflict. An added optional parameter makes a read interface-stale and invalidates nobody.

## 4. Semantic conflict

Let A = b ⊕ τ_a, B = b ⊕ τ_b, and M = the three-way merge of A and B, when it is textually clean. Let ok(t, s) mean that test *t* passes on state *s*.

**Ideal conflict.** Some intended behaviour that holds in A or in B, and that the other change was not meant to alter, does not hold in M. This refers to
intent and to program equivalence. It is not decidable, and we never report it as decided.

**Test-relative conflict.** For a finite test set T and a clean merge:

> Preserve_T(a,b) = { t ∈ T : ok(t,A) ∧ ok(t,B) ∧ ¬ok(t,M) }
>
> Feature_T(a|b) = { t ∈ T : ¬ok(t,b) ∧ ok(t,A) ∧ ¬ok(t,M) }, and symmetrically Feature_T(b|a)
>
> Conf_T(a,b) = Preserve_T(a,b) ∪ Feature_T(a|b) ∪ Feature_T(b|a)

Preserve_T is the interference measure of Xia et al. (arXiv 2609.25396). Feature_T is the first criterion of SMAT. **Both are needed.** A test for a's
new feature normally fails on B alone, because the feature is not there, so Preserve_T cannot count it even when the merge breaks a's feature.
Reports should give the two sets separately, because published numbers use the first.

A test that is absent from a state counts as not passing there. The same T must run on b, A, B and M. Outcomes of
flaky tests are random, so a member of Conf_T counts only if it repeats (see [protocol.md](protocol.md)).

**Joint requirement.** Some tests describe what a correct *integration* must do and pass on neither side alone:

> Joint_T(a,b) = { t ∈ T : ¬ok(t,A) ∧ ¬ok(t,B) ∧ ¬ok(t,M) ∧ some reconciliation M\* of a and b has ok(t,M\*) }

This is not interference, because no behaviour that existed was lost. It is an unmet requirement, close to the "complementary" and "contradictory" tasks of
ParallACT. Joint_T is **not** part of Conf_T and must be reported separately. The benchmark separates the two: `bench/validate.py` runs hidden tests on A and on B as well, counts a failure on the merge as
`interference` only if the test passes on both, and stores the others as `unmet_joint_requirements`.

**Conflict graph for scheduling.** Predicted risk ρ(a,b) ∈ [0,1] is a **ranking score**. It is not a probability unless calibrated on held-out data.

## 5. Relation to write skew

In write skew (Berenson et al., A5B) two transactions read an overlapping snapshot, write disjoint items, and together break a constraint
that each preserved. Agents that start from commit b in separate worktrees read a snapshot, and Git's textual check resembles first-committer-wins on
overlapping lines. The usual Git workflow thus behaves much like snapshot isolation. This has been observed before (Jaffray 2024; Mraz et al. 2026).

**The headline case.** τ_a changes what f returns and updates every caller it can see. τ_b adds a new caller that relies on the old result.

1. b read f, which a wrote: a read-write antidependency from b to a.
2. a read the *predicate* "callers of f", which b's insertion changes: an antidependency from a to b.

The two edges form a cycle, so neither serial order explains the outcome. The second edge is a **phantom**. If only item reads are recorded, that edge
is invisible, and a serialisability test over recorded reads sees a single antidependency, which is acceptable to it. For code it is therefore safer to
treat **one** antidependency as enough for suspicion, and to record predicate reads for the callers of every symbol whose interface or behaviour
changes. The price is false positives.

Differences from databases: reads are not exact; constraints are mostly unstated; and an aborted agent does not re-execute deterministically.

## 6. States

As coded in `transactions/states.py`:

| From | To |
|---|---|
| registered | active, proposed, aborted |
| active | proposed, needs_revision, aborted |
| proposed | validating, deferred, escalated, needs_revision, active, aborted |
| validating | approved, needs_revision, deferred, escalated, active, aborted |
| needs_revision | active, proposed, aborted |
| deferred | active, proposed, needs_revision, aborted |
| escalated | active, needs_revision, aborted |
| approved | committed, validating (the trunk moved), needs_revision, active (content changed), aborted |
| committed, aborted | none |

`approved` is relative to one trunk head; the `Validation` record stores `tx_head` and `trunk_head` for this. `committed` is reachable only from `approved`.

## 7. Algorithms

### 7.1 As coded: detection

```
CHANGES(side) <- symbols whose fingerprint differs between the side's base and head
                 (+ declared intentions while the work is unfinished)
READS(side)   <- dependency edges that leave a symbol the side changed, or that its base did not have
                 + reads declared or observed (inferred entries only if `inferred_reads` is on; default off)
                 + symbols reached through unchanged code, up to a depth limit

DETECT(a, b):
  for (w, r) in ((a, b), (b, a)):
    for each change c of w, except pure additions:
      x' <- w's edit applied to r's version of the symbol       # three-way, conflict/threeway.py
      skip if x' equals r's version: r has nothing left to learn from the edit
      for a changed body (Python): keep only what a caller can notice, and only if this caller uses it
      for each read of that symbol by r: add findings (call no longer binds, field or symbol gone,
                                         return, default or value changed, ...)
      for each assumption of r on the symbol: violated or at risk
  add symmetric findings: both write the symbol, unless they made the same edit or only added different fields;
                          both add the same key; common tests or callers (only if nothing above matched);
                          import cycle; co-change history
  group by (writer, reader, symbol)
  risk   <- 1 - product over distinct signals of (1 - weight * value)
  status <- DETECTED if some finding is statically certain, else SUSPECTED
  drop a group with risk < min_risk, unless certain
```

Points that matter for the theory:

- One antidependency is enough for suspicion; no cycle is required. This is stricter than serialisable snapshot isolation (section 5).
- Reads are derived from the side's **own delta**. Unchanged code calling a changed symbol belongs to the trunk and is checked by `detect_against_trunk`.
- Code that an agent looked at and then relied on *without* creating an edge is seen only if it was declared or observed.
- The noisy-or treats signals as independent. They are correlated, so the score orders pairs and is not a probability. The code says the same.
- Comparing r's version with w's version directly would mistake every addition by r for a removal by w. The three-way step avoids that.
- "What a caller can notice" is a rule-based estimate for Python. In other languages any body change counts as noticeable.
- `DETECTED` means certain **given correct edges and declarations**. A wrong high-confidence edge gives a false certainty. On 364 harmless real merges one finding of the first detector version had this status, wrongly (a class that was moved and exported again); the corrected version gave none on 368, but its author had seen a reproduction.
- The risk score did not separate conflicts from compatible pairs on blind cases: AUROC 0.45 (0.23 to 0.70). It orders nothing reliably on unseen code.

### 7.2 As coded: verification

```
VERIFY(a, b):
  base <- the newer base if one is an ancestor of the other, else their merge base
  textual conflict anywhere: return textual_conflict
  M <- merge(B, A); the id of its tree is stored in the report (combined_tree)
  T <- the full suite, if the policy is `full`, or `auto` (default) and one run takes at most 60 s;
       otherwise tests that recorded coverage or static links connect to the changes + declared tests,
       or the full suite again if a changed file cannot be mapped to tests
       always: assumption checks, and test files the changes added or edited, even outside `testpaths`
  run T on base, A, B, M; rerun new failures once; one that then passes is flaky and is ignored
  individual <- tests that newly fail on A or on B
  regressions <- tests that fail on M, newly fail on neither side, and
                 (pass on A or on B, or exist nowhere else)
  revert each side from M; blame a side only if its reversal alone clears the failures
  individual nonempty:                      individual_failure
  regressions nonempty:                     verified_regression
  crash, or nothing passed:                 unverified
  static finding present only in M:         unverified
  a changed test file could not run:        unverified
  a test without recorded coverage was left out of the selection:  unverified
  otherwise:                                verified_compatible
```

The last two rules matter for P2: a green run on a selection that rests on static links is not called compatible, because those links miss many tests (on two packages the engine had never seen, 41.5% and 63.1% of the
(function, test) pairs that a trace showed were returned). A failure in such a run still counts.

The rule about test files outside `testpaths` came late. In the comparison with the merge queue on development cases the verifier ran only what a plain `pytest` collects, and in one repository a change's own new tests never ran.

`regressions` covers Preserve_T, Feature_T in both directions, and tests that exist only in the merge (for example, parametrised over a registry). It is thus **wider** than the
measure of Xia et al.; do not compare the two numbers directly. One rerun is a weak flakiness check: a test that fails with probability q
is counted as a real failure with probability q² for that pair of runs.

### 7.3 As coded: propose, commit, landing, forward validation

Locks are taken in the order transaction, commit, checkout.

```
READ_SET(t) <- declared reads + observed reads (`record_reads`, `trace`)
             + static dependencies of the written symbols, two hops, with their base versions   # inferred
               (an inferred entry never replaces a declared or observed one)

PROPOSE(t):                                        # holds the lock of t
  checkpoint the worktree as commit x;  wait (deferred) for open prerequisites
  VALIDATE(t, x), at most 3 times if something it relied on changed meanwhile; then back to active

VALIDATE(t, x):
  h <- trunk head;  m <- tree of merge(h, x)
  needs_revision if: t's base is no longer on the trunk; the merge clashes textually; conflict markers are left
  C <- detect_against_trunk(t, h);  v <- verify_against(t, h)
  the report must be about x and h, and v.combined_tree = m if v is compatible; otherwise the result is refused
  needs_revision if: DETECTED or VERIFIED_REGRESSION in C; own tests fail; a static issue only in the merge;
                     `require_tests` is set and the evidence is `untested`, or `suite_only` with changed code that
                     certainly no passing test ran
    (own tests that pass on the version before the last rebase count as an interaction, not as t's own failure)
  escalated if: evidence is `untested` and an open suspicion has risk >= 0.6
  for up to 3 open peers, strongest suspicion first: verify the pair
    only an APPROVED peer can hold t up: needs_revision, deferred or escalated, depending on blame
  otherwise approved, storing x, h, m, the report, the branch and the evidence:
    `tested`      a passing test is known to have run changed code
    `suite_only`  the suite passed, but nothing shows that it ran the changed code
    `untested`    no passing run

COMMIT(t):                                         # holds the lock of t, then one global commit lock
  first complete or undo what a dead process left behind
  require approved, and a clean checkout of the target branch
  up to 5 times:
    withdraw the approval if the worktree was edited since
    if head = h and tree of merge(head, x) = m:  LAND a commit with parent h and exactly the tree m
    else VALIDATE again; stop unless approved
  give up with "keeps moving, try again"

LAND(old, new):                                    # carry.py; for a branch that is checked out
  1. prepare new files, the new index and a journal, outside the user's files
  2. take Git's own index.lock and HEAD.lock; look at branch, ref, index and files again
  3. move old files aside, check that they are the versions seen, link the new ones into place
  4. `git update-ref ref new old`                  # compare-and-swap; THE commit point
  5. install the index, release the locks, record the result, forget the journal
  a failure before 4 is undone, after 4 it is finished; the value of the ref alone decides which

FORWARD(done, new):                                # after the commit point; a failure is logged only
  for each open u that is not being proposed or validated now:
    C <- detect_against_trunk(u, new)
    run tests if nothing is certain, u has code that was verified before, and some risk >= 0.15
    certain or reproduced conflict: tell u;  if u has code, needs_revision
    unproven suspicion with risk >= 0.45: tell u
    release u if it was waiting for done
```

**Who is told.** Between two open transactions only the one that has to adapt gets a notice. The order is decided by progress, prerequisites, an adopted schedule, priority, direction of the dependency, and age. A conflict has at most one current notice per
receiver. It is rewritten when the facts change and withdrawn when it no longer holds. Severity follows evidence: certain and reproduced conflicts are critical, except that a textual clash between two open transactions is a warning.

**Repeated failure** ends with a person: after more than three failed revisions, or more than five proposals of the same rejected content. `escalated` also results when blame points to neither side and the peer is approved, and when a prerequisite can no longer arrive.

`COMMIT` is **backward** validation in the sense of Kung and Robinson and cannot be switched off. `FORWARD` checks transactions that are still running. It can be switched off, and the state of the trunk does not depend on it.

### 7.4 As coded: scheduling

With *p* the predicted risk, *d* effort and *v* validation cost, and *i* placed before *j*, each pair whose conflict is only *predicted* gets the cheapest of:

> optimistic: p · (0.7 d_j + v_j)
>
> coordinated: 0.05 (d_i + d_j) + (1 − 0.5) · p · (0.7 d_j + v_j)
>
> sequenced: 0.35 (d_i + v_i)

Prerequisites, waits that already exist, and pairs with a certain or reproduced conflict are always sequenced. A passed run does not lower *p* by default (`missed` = 1). An adopted plan makes its order binding for who is told; it does not stop anybody from working.

The code says that the constants are assumptions. Two consequences for the evaluation:

- *p* is a ranking score used as if it were a probability, so these costs order options and predict nothing.
- The factor **0.5 assumes that sharing contracts prevents half of the conflicts**. No experiment has measured it. If notices prevent nothing, `coordinated` always costs more than `optimistic` and should never be chosen. Do not use `est_makespan` as evidence of a speedup.

## 8. What follows, and what does not

**Assumptions.** (A1) Every trunk update goes through `COMMIT`, or is caught by the compare-and-swap. (A2) The exclusive section
excludes other Helix processes. (A3) The published tree is the validated tree. (A4) Tests are deterministic, and the sandbox environment matches the environment in
which the result is claimed.

**P1. No commit against an unvalidated head.** *Under A1 to A3, if `COMMIT(t)` moves the trunk from h to h′, then t was validated against h and the published
tree is the tree that was validated.* "Validated" means that the procedure ran and approved, which may not include tests (see P2).
**A3 is no longer an assumption about the code:** `COMMIT` publishes only a commit whose tree id equals the approved one, and a compatible verdict is accepted only if the tested tree has that id.
Proof. The section checks validated_head(t) = h and equality of trees. By A2 no other `COMMIT` changes the ref between that check and the swap. A change from outside makes
the compare-and-swap fail, so the ref does not move from h to h′. ∎
With two racing commits, at most one can therefore succeed against a given head.
*What P1 leaves out.* A commit that a person makes directly on the trunk is not validated by anybody. The next `COMMIT` sees a new head and validates against it, so P1 still holds, but the trunk may already be broken. An earlier version violated A1 in a worse way: a failed
fast-forward left a transaction's files in the user's checkout, and the user's next commit published them. The landing procedure of 7.3 was written against that, and tested with a failure, a kill and an outside edit at each step.

**P1a. Crash.** *If a process dies during `LAND`, recovery leaves the trunk either at h with the user's files as they were, or at h′ with the published tree, given that Git's ref update is atomic and durable.*
Argument. All user-visible steps before the swap are recorded in the journal and can be undone; those after it can be completed; the ref tells which case holds. This is an argument and a set of fault-injection tests, not a proof. Not covered: power loss (the journal is synced, Git's
ref may not be), a program that keeps an old file open and writes to it later, locks deleted by hand, and a branch that is switched to within microseconds of the swap.

**P2. Test-relative safety.** *Under A1 to A4, if the last validation of t returned `verified_compatible`, every test it saw pass on the merge passes on the head that `COMMIT(t)` produced.*
Proof. P1 and A4. ∎
**The condition matters.** A transaction can also be approved without a passing run, if no suspicion reaches 0.6. It is then marked `untested`, and `require_tests: true` forbids it. P2 says nothing about those commits.
**Nor does P2 say that a relevant test ran.** `suite_only` marks approvals for which no passing test is known to have run the changed code.
It does **not** follow that tests selected for *earlier* commits still pass, unless they are in T_t. Only running the full suite on every commit gives that, by
induction over commits, and only from a trunk that was green and that nobody else changes. The default does so for suites of up to 60 s.

**P3. Conditional serialisability.** *Suppose every read set is complete (R = R\*, predicate reads included), each agent's patch is a function of the values it read, and a
transaction commits only if no read is stale at the head. Then the trunk equals the result of running the agents one after another in commit order.*
Proof. By induction on commits. The next transaction read values equal to those in the current head, so running it there gives the same reads and hence the same patch. ∎
**We do not claim this for the implementation**: both premises are false for language-model agents. It shows only which gap the tests must cover. CoAgent makes a
comparable claim for ideal agents.

**P4. Pairwise compatibility does not imply joint compatibility.**
Counterexample. Three patches each append one plugin to different files, and a test asserts that at most two plugins are registered. Every pair passes and the triple
fails. ∎
Validating each commit against the current head still catches this, if the test is selected, because the merged tree contains all earlier commits.

**Not guaranteed**

- *Absence of semantic conflicts.* Deciding whether a change alters behaviour is undecidable (Horwitz et al. note this for program integration).
- *Detection of every dependency.* R and D are incomplete. DyPyBench finds only 49% of dynamic call edges in static Python graphs. Our engine missed 48.9% and 54.1% of the direct calls that ran in two packages it had never seen.
- *Meaning of a pass.* `verified_compatible` is relative to T. SMAT found 9 of 28 known conflicts with generated tests.
- *Test selection is safe.* Selection through D can omit a test that would have failed.
- *Progress.* Optimistic control has no built-in fairness. `COMMIT` gives up after five attempts and holds the global lock meanwhile, so a trunk that moves faster than validation starves it. In one stress run with a commit by hand every 2.5 s nothing landed.
- *Correct blame.* Reverting one side singles it out only when the other side alone passes; for a true interaction both reversals may clear the failure.
- *External effects.* Migrations, deployments and network calls are outside the model.

## 9. What earlier versions of this file reported, and its state now

| Item | Earlier | Now |
|---|---|---|
| Published tree equals tested tree (A3) | violated, reproduced: an edit made during the test run and undone before the commit was tested and not committed | **fixed**: tree ids are compared; the old reproduction is a passing test |
| Trunk changed only through `COMMIT` (A1) | violated by a failed fast-forward (found by the review) | fixed by the landing procedure, with fault injection |
| Approval without a passing run | possible and shown only in a note | still possible by default, marked `untested`; `require_tests` forbids it |
| "Tested" although no relevant test ran | possible | marked `suite_only`, and closed suspicions that no test exercised are named |
| Observed reads | discarded | kept, but only a client that calls `record_reads` or `trace` supplies them. **Files that an agent merely looked at are still not in R by default** |
| Full suite before a commit | off | on for suites of up to 60 s; otherwise a selection, and a pass on an incomplete one is `unverified` |
| New test files outside `testpaths` | never run under the full policy; this cost three pairs in the comparison with the merge queue | run |
| Repeated failure | bounded for changed content only | bounded for unchanged content too |
| New callers of a changed symbol (the phantom) | found from the other side's edge when it is extracted, otherwise missed | unchanged |
| Hidden benchmark tests | merge only | on A and on B too, so Conf_T and Joint_T are separated |

**Open.** Power loss; starvation on a busy trunk; Linux sandbox never run; six earlier test failures that were never explained; no independent security review.

## 10. Interaction coverage (definitions; no rule adopted)

**Status: a definition for a study, not the behaviour of the system.** The first rule, "an exercised suspicion may be closed", failed on development data. Six rules were then compared on development cases, and the criterion written beforehand kept "always clear". **The system therefore closes a suspicion after any compatible run** (rule `always`), with no requirement on what the tests executed.
By P5 and P6 such a closure is no evidence of compatibility. The choice rests on the cost of open suspicions on harmless pairs, and it is fragile; see the amendment in the protocol. The study found no reason to weaken P5 to P8, which do not depend on it.
Prior work and limits: [novelty-check.md](novelty-check.md), R6. Study: [protocol.md](protocol.md), section 5c.

**Suspicion.** σ = (a, x, r): transaction a changed symbol x, and symbol r of transaction b is suspected to rely on x. Notation for b, A, B, M, T and ok is that of section 4.

**Exercised.** A test t exercises σ on M if, while t runs on M, x is entered while r is on the call stack.

> Exer_T(σ) = { t ∈ T : ok(t,M) ∧ t exercises σ on M }

The call stack is used, and not only direct calls, because a suspicion may pass through unchanged code (r calls u, u calls x). The verifier does the same and also counts a task that r started. For a changed value (a constant or class attribute) it watches the instructions in r that load the name; for a class, the calls in r that construct it. P5 below is stated for functions only.

**Status of a suspicion** after a run of T on M:

| Status | Condition | Does the run justify closing it? |
|---|---|---|
| confirmed | some t ∈ Conf_T exercises σ | no; it is a conflict |
| exercised | not confirmed, and Exer_T(σ) ≠ ∅ | **not on this ground alone** (P6) |
| open | the trace can tell, and Exer_T(σ) = ∅ | **no** |
| undecided | the trace cannot tell: another process or language, no Python 3.12, a test that behaves differently when traced | no; shown separately |

In `InteractionCoverage`, `covered` is true for *exercised*, false for *open* and empty for *undecided*. Closing every suspicion after `verified_compatible`, as the system does, treats all three alike. That is a decision about cost and not an inference from the run.

**Why closing an open suspicion has no support in the run.** Let M_σ be M with one difference: when x is entered with r on the stack, the **old** body of x runs.

**P5 (proposed). A run that does not exercise σ carries no information about σ.** *Assume that tests are deterministic, that the change to x is confined to its body, that x is used only by calling it, and that r and x are correctly identified in the trace. If t does not exercise σ on M, then t has the same outcome on M and on M_σ.*
Proof. The two programs differ only in which body runs when x is entered with r on the stack. Compare the two executions of t step by step. They agree until the first such entry. On M there is none, so they agree to the end. ∎

So if σ is open, T gives the same verdict whether or not r meets the changed x, and a green run is no evidence about the pair. For a changed signature, default value, decorator, constant or class body the assumption fails, and P5 does not apply.

**P6 (proposed). Exercised does not imply compatible.**
Counterexample. x returns an order total; a changes it from dollars to cents; r grants free shipping if the total is at least 50. A test with a 100 dollar order exercises σ and passes on B (100 ≥ 50) and on M (10000 ≥ 50). With a 5 dollar order r is right on B (5 < 50) and wrong on M (500 ≥ 50). ∎
The value that x returned to r **differed** between B and M in that passing test, so even "the change was observed by the reader" is not sufficient.

**Two stronger conditions.** Both were designed after development cases had been seen. Let x′ be the merged version of x.

- *Within*: the changed lines of x′ ran, in passing tests on M, while r was on the stack.
- *Exposed*: some test t, identical on B and M and passing on both, saw a different **outcome** of x below r on B than on M. An outcome is the value returned or yielded, the exception, or the change to the arguments. The comparison needs an outcome on both versions: a call on one side only is undecided. So is a value that cannot be compared. Calls that vary between two runs on B are ignored.

In Voas's terms (execution, infection, propagation), *exercised* and *within* ask for execution, and *exposed* asks for execution and an infection that is visible where x returns. None of them asks that the infection reach an assertion.

**P7 (proposed). Order of the conditions.** *Let x be a function with at least one changed line, and let every test that exposes σ call x below r on M. Then within ⇒ exercised and exposed ⇒ exercised. Neither of within and exposed implies the other.*
Proof. Both then require x to run on M below r in a passing test, which is Exer_T(σ) ≠ ∅. A test can run every changed line and get equal outcomes. It can also get a different outcome while some changed line stays unexecuted. ∎
So on the same suite neither rule clears more suspicions than *exercised* does. The premise holds for the definition above, because a call on B alone is undecided.

**P8 (proposed). Exposure never clears a change that preserves outcomes.** *If x′ has the same outcome as x for every call from r in every test, σ is never exposed, whatever the size of T.* This follows from the definition. A harmless refactoring therefore stays open for ever under this rule, and no added test can close it. By P6 the rule also still clears some true conflicts.

**Relation to change interaction.** An earlier run-time definition exists: two changes interact in an execution if the effect of one differs depending on whether the other is present (Santelices, thesis 2012, Definition 27; first published with Harrold and Orso, ICST 2010, which we could not open). B is M without a's change, so *exposed* approximates that definition from one side and at one function boundary. *Exercised* and interaction do not contain each other:

- *Exercised without interaction*: r calls x, and the new body returns what the old one did for that input.
- *Interaction without exercise*: a's change stops r from running at all, or reaches b's code through stored data and not through a call from r.

"Exercised" must not be called "interaction". The stronger notion does not repair P6 either: in the 100 dollar test the changes interact, and the test still passes.

**Stronger evidence, not required.** t is *sensitive* to σ if its outcome differs between M and M_σ. By P5, a sensitive test must exercise σ, so the order is: exercised, then sensitive. Requiring sensitivity would leave every behaviour-preserving refactoring open for ever, since no test can be sensitive to it. It should be reported and not demanded.

**Requested test (designed, not built).** For an open σ, the agent of b is asked once for a test t\*. To count, t\* must

1. pass on B, where x still has its old body, so that it states what r relied on before the merge;
2. exercise σ when run on M.

If t\* then fails on M, repeatedly, it must also be run on b and A. If it fails on b it is in Feature_T(b|a); if it passes on A it is in Preserve_T; in both cases σ is confirmed. If it passes on b and fails on A, then a changed that behaviour on its own, and t\* shows an outdated expectation and not a conflict in the sense of section 4. If t\* passes on M, σ is exercised, which by P6 does not settle it. If it cannot pass on B, it describes the merged behaviour and gives no evidence of compatibility; σ stays open. Condition 1 stops an agent from asserting whatever the merge happens to do. It does not stop it from choosing an
uninformative input, as in P6.

**Not claimed.** Closing every suspicion says nothing about pairs that were never suspected, and little about those that were. The record should name the closed suspicions that no test exercised. P1 and P2 are unaffected.

**Requirements for anyone who reads the recorded evidence** (it is stored as `Conflict.cleared` = `exercised` or `not_exercised` and shown, and decides nothing)

| Item | Requirement |
|---|---|
| Transitive suspicions | use the call stack, or are reported as undecided; a missing direct edge must not be shown as *open* by mistake, nor a hit on x from another caller as *exercised* |
| Only passing tests count | failed, skipped and flaky tests do not make a pair exercised |
| Tests run on the merge | a trace from a solo run does not count, and a cached record counts only if everything the test executed is unchanged |
| Threads and async code | r may be missing from the stack of x; report as undecided |

## 11. Generated witnesses

The optional witness check asks a language model for tests that fail on the combination of two open changes, and runs them. A test t for the pair (a, b) is a **witness** if, in the sandbox,

1. t fails on M, and does so again when repeated;
2. t fails on neither A nor B, where "cannot run because something only the other change has is missing" does not count as a failure;
3. t passes on A or on B;
4. if t breaks on M in one of its own lines that is not an assertion, for example by calling something that is gone, it passes on **both** sides.

If t passes on both, it is in Preserve_T for T = {t}. If it passes on one side and cannot run on the other, it is evidence of the same kind as Feature_T, but the rule does not run it on the base, so membership is not checked.

- **Relation to the literature.** This is the oracle of SMAT and SafeMerge with a model as the generator, as in ConflictLens. We claim no new criterion.
- **"Passes on both sides" is not stronger evidence.** A test may ask whether the other feature is there and return early. It then passes without testing anything. Five of the nine two-sided witnesses in study W3 did. Results are therefore also given with such guards removed.
- **A witness shows a difference, not a fault.** It asserts what the model believes to be right. A deliberate change of behaviour on one side satisfies the rule as well. Whether witnesses are real defects needs a reader.
- **No witness means "nothing found".** It gives no support to compatibility.
- P1 and P2 are unaffected: witnesses are advice. Detection, validation, commits and the scheduler never see them.
