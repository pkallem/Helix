# Correctness review: transactions, conflict, scheduler, workspace

Reviewed 2026-12-26 by an agent that wrote none of this code. Security was not reviewed. Findings were produced by running the real
manager, verifier, detector and Git in temporary repositories. No source or existing test was changed.

**Versions.** `transactions/`, `threeway.py` and `trees.py` did not change during the review. Other agents changed `verify/engine.py`, `detector.py`,
`compat.py` and `planner.py` while it ran. Findings 6 and 10 and all scheduler checks were repeated on the versions of 16:23 to 16:28. Line numbers refer to
those versions. The other findings do not depend on the changed files, but were not all repeated.

**Reproductions** are scripts in `/private/tmp/claude-501/s/596698191785/scratchpad/r/` (`<script> <function>`, helper `h.py`). That directory is temporary, so each finding also
gives the steps. "Injected" means that a wrapper or a Git filter fixed the timing of a race; "observed" means it happened without help.

## Verdict on the claims

| Claim | Result |
|---|---|
| (a) published tree is the tested tree | Holds for commits made by `commit`. Broken by finding 1, where the content reaches the trunk by another route. Findings 2, 5 and 7 publish the tested tree, but it is not what the agent or user meant |
| (b) no commit on an unvalidated head | Holds for the ref update in every run. Broken in effect by finding 1 |
| (c) approvals and "tested" | Content changes always withdrew the approval. "Tested" without a relevant test: **false claim**, finding 6 |
| (d) user's files, no lost work | **Broken**: findings 1 to 5, 13, 14 |
| (e) always reaches a decision | **Broken**: findings 8, 9. No deadlock found |
| (f) notices | Right party in all runs. Not always once, true or withdrawn: finding 11 |
| (g) three-way comparison | Correct for signatures, field names and types, and values. Wrong for field defaults: finding 10 |
| (h) scheduler | Holds |

## Findings, most harmful first

### 1. A failed fast-forward leaves the transaction's files in the user's checkout, and the user's next commit publishes them unvalidated
`transactions/gitops.py:164`, message at `:140`. **Observed** in the only completed stress run (2 committing processes, 3 commits by hand), and reproduced deterministically.

`git merge --ff-only` writes files and index first and moves the ref last. If the trunk moves in between, Git reports `cannot lock ref 'HEAD'` and leaves the new files
staged. In the stress run the user's next `git add hand2.txt && git commit` swept two files of an approved transaction into the commit `hand2`, under the user's name,
against a head they were not validated on. The transaction still said `approved`. Two other causes leave the same dirt:

- **Full disk** (real 60 MB volume): `unable to write file`, checkout left with ` M shop/stock.py` and `?? data/big.txt`.
- **Git killed while writing**: the same, plus `.git/index.lock`.

Afterwards every transaction is refused with "uncommitted changes ... nothing was changed", which is not true, and the user has to clean up edits they never made.

*Repro:* `t10.py swept_into_user_commit` (a smudge filter moves `main` during the checkout), `t6.py stress`, `t8.py disk_full`, `t11.py crashed_ff`.
*Fix:* do not use the merge as the compare-and-swap. Swap the ref with `update-ref <new> <old>`, then bring the checkout along with a two-tree `read-tree -m -u <old> <new>`. Write a
record before starting, so that a failure or a restart can finish or undo the checkout step. At the least, on failure restore the paths that this step wrote, and say so. (Not tried.)

### 2. Commits that are not on the trunk are published as part of a transaction
`manager.py:143` (`register` accepts any base), `:553` (`_freeze`), `gitops.py:164`. Two ordinary situations:

- **Feature branch.** The trunk is `main`. The user switches to `feature` and commits unfinished work. An agent registers with the default `base="HEAD"` and commits. The user's unfinished file is now on `main`.
- **Amended commit.** An agent registers. The user removes a file with `git commit --amend`. The transaction commits, and the removed file is back on `main`.

The merge starts from the merge base of trunk and head, so everything between that and `base_commit` counts as the transaction's change. `actual_writes` lists only the agent's
own symbol, no notice is sent, and the approval says "tested".

*Repro:* `t1.py feature_base`, `t9.py amended`.
*Fix:* register on the trunk head when `base` is not an ancestor of the trunk, or refuse. In `_validate`, require that `base_commit` is an ancestor of the trunk head. If it is not, replay only
`base_commit..head`, for example with synthetic commits as `Trees.without` does.

### 3. A commit silently overwrites the user's ignored files
`gitops.py:164`. `require_clean` does not look at ignored files, and `git merge` overwrites them by default.
*Repro:* `t1.py ignored_overwrite`. `.gitignore` lists `local.cfg` and the user has one. The transaction stops ignoring it and adds its own. After `commit` the user's content is gone, with no copy.
*Fix:* `--no-overwrite-ignore`. Checked with Git 2.39.2: the merge then stops and the file survives. It must be kept if finding 1 is fixed another way.

### 4. Work saved while `commit` or `rebase` runs is destroyed
Both cases are injected at a point inside a window that is seconds long for `commit` and well under a second for `rebase`.

- `manager.py:797` (`_finish`): the approval check runs once, before revalidation. If the trunk moved, tests run for seconds to minutes; then the worktree is removed with `--force` and its branch deleted. A file written meanwhile is in no Git object.
- `manager.py:926` (`rebase`): `reset --hard` discards whatever was saved after the freeze.

*Repro:* `t1.py edits_during_commit`, `t2.py rebase_edit_lost`.
*Fix:* check `_edited_since_approval` again just before integrating. Before removing a worktree, checkpoint it and keep a differing head under `refs/helix/backup/`. In `rebase`, compare with the frozen commit immediately before the reset.

### 5. An interrupted rebase loses the work or publishes conflict markers
`manager.py:926-949`. The worktree changes first and the store last. Only `GitError` is handled.

- **Stopped between `reset` and `read-tree`:** the worktree equals the trunk. `propose` says "no changes to propose" and `rebase` reports success. The work exists only in a backup ref that nothing mentions.
- **Stopped after `read-tree`** (also if the snapshot or store fails there, by reading): the list of conflicted files was never saved. `propose` approved the transaction as "tested" and `commit` put `<<<<<<<` markers into `doc.md` on `main`.

*Repro:* `t2.py crash_rebase_1`, `crash_rebase_2` (injected).
*Fix:* save the intended rebase (old head, target, conflicted files) before touching the worktree, and let `_recover` finish or undo it.

### 6. "Tested" is reported when no relevant test ran, and such a run clears real suspicions
`manager.py:628`, `:506-510`; `verify/engine.py:385-400`. `verified_compatible` needs only one passing test of any kind.

- `place()` is changed to raise `RuntimeError` and no test calls it. Result: `approved`, evidence `tested`, "3 selected test(s) passed".
- The only relevant test is skipped. Since the full suite became the default for fast suites, this is `tested` too; the earlier version said `untested`.
- **Consequence.** A inserts an optional dataclass field before `width`; B calls `Room(3).width`. The detector is right (`argument_meaning_changed`, risk 0.71). A suite that never calls B's code passes, so the suspicion becomes `verified_compatible` and the
  warning is withdrawn. Both land, and `hall()` returns 1 instead of 3. `require_tests` does not help. The new planner also lowers a pair's risk to 0.2 of its value on such a run.

*Repro:* `t1.py uncovered`, `t1.py skipped`, `t10.py commute_silent`.
*Fix:* `Variant.cover` now records what each test executed. Say `tested` only if a passing test executed a changed function, and otherwise use a third value such as `suite_only`. Close a suspicion only if a passing test executed its caller.

### 7. Rebase conflicts without markers are approved unresolved
`gitops.py:75` (`unresolved`), used at `manager.py:531`. Only text markers are recognised. For delete against modify, and for binary files, Git leaves one side in place.
*Repro:* `t2.py markerless`. After "resolve the conflicts in img.bin, keep.txt, old.txt", an immediate `propose` was approved as tested. On `main` the agent's deletion of `keep.txt` and its new `img.bin` were dropped, and `old.txt`, which the user had deleted, was back.
*Fix:* record the conflicted entry of each file at rebase. Refuse to propose while a marker-less one is unchanged, unless the agent confirms it explicitly.

### 8. An aborted prerequisite can never be resolved
`manager.py:569-577`, `:979`. `propose` escalates. `reopen(tx, "go on without it")` makes it active, and the next `propose` escalates again, without end. Nothing can remove an entry from `depends_on`. The only way out is to abort and lose the worktree.
*Repro:* `t1.py dead_prereq` (three rounds).
*Fix:* let `reopen` drop aborted prerequisites, or add a call that does.

### 9. Transactions stay `deferred` or `escalated` on something that is no longer coming
Release happens only in `_forward`, `_withdraw` and `abort`. Three routes miss it:

- **The peer commits during the decision** (`manager.py:1170`, `_settle`; injected). B is stored as waiting for A, which is already committed. `_forward` had skipped B because it was validating.
- **The peer loses its approval through revalidation in `commit`**, not through an edit. B keeps the notice "A is approved and about to land. Wait until A lands", which is false.
- **The peer commits to another `target_branch`** (`manager.py:802`). Nobody is released or told. A dependant can also be approved for `main` although its prerequisite is only on `release`.

A `deferred` transaction recovers if its agent proposes again unasked. An `escalated` one cannot propose, so it needs a person (by reading; only the deferred form was run).
Related: if the peer commits during the pair run, `propose` raises `ValueError: the worktree of <peer> is gone` to the wrong agent (`manager.py:715`, injected).

*Repro:* `t8.py left_waiting`, `t3.py escalated_peer_loses`, `t2.py other_target`, `t3.py commit_during_validate`.
*Fix:* in `_settle`, read the state of everything in `waiting_on` again inside the same `atomic` block. Release waiters whenever a transaction leaves `approved`. Store the branch a prerequisite landed on. Treat a vanished peer as "look again".

### 10. Changed defaults of class fields are invisible to detection
`conflict/threeway.py:75-76`. `Node.fields` holds names and types, not defaults. When they match, `apply_delta` copies the reader's `sig_hash`, so the detector concludes that the reader already has the edit and skips the symbol.
**Case:** A removes the default of `lamp`; B adds `Room(3)`. The engine reports a breaking change ("field lamp lost its default"), the detector reports nothing, and B gets no notice before or after A lands. With the shortcut switched off the same case is `detected`, risk 0.9.
The verifier's own call check rejected B at `propose`, so the trunk stayed correct there. With `verify=False` nothing is left to catch it (by reading).
**Size:** in 624 clean merges, all 63 wrong "nothing changed" answers were of this kind.
*Repro:* `t7.py`, `t4b.py`.
*Fix:* take the shortcut only if `head.fields != base.fields` or the signature changed, that is, if the visible edit explains the changed hash. Better: keep defaults in `Node`.
A changed base class (`Room(Base)` to `Room`) is also not reported, but the shortcut is not the cause.

### 11. Notices that are stale, repeated or missing
- **Never withdrawn.** Notices without a conflict id (`own:`, `static:`, `clash:`, `require_tests`, `reject:`, `dead:`; `manager.py:612-638`, `:1192`) stay unread after the problem is solved. After approval the agent still reads "critical: This change fails on its own". Run for `own:` and `require_tests`; the rest by reading.
- **Lost when they recur.** The same keys suppress a second occurrence once the first was acknowledged. A second failure of the same test gave no notice. `free:<id>` (`:898`) has the same fault: B was released by A twice and heard of it once.
- **Not updated by a rebase.** `observe` compares with the trunk only if `trunk != base_commit` (`:268`), so after a rebase the notice still says "Rebase, then ...", even after rebase, fix and `observe`. The next `propose` clears it.
- **Not once.** With three transactions, A had two unread critical notices for one conflict after B and then C landed. The key contains the explanation (`:1024`), and the older notice is not withdrawn.
- **Wrong source.** `_who_landed` (`:1073`) looks for a committed transaction that wrote the *subject* symbol. When the reader lands first, its transaction is reported as "A change on the trunk".

*Repro:* `t3.py stale_own_notice`, `release_twice`, `stale_rebase_notice`, `three_way`, `obsolete_free`.
*Fix:* withdraw state-bound notices on every decision, count occurrences for them as `ConflictMark` does, delete the superseded notice of the same conflict, and look up the landed commit by any symbol in the conflict.

### 12. After a crash just past the integration, only `commit` recognises it
`manager.py:761`. If the next call is `propose`, the transaction is approved again and `commit` adds a second, empty commit. If it is `abort`, the state is `aborted` while the change is on the trunk, and dependants are told that their prerequisite was aborted (the last point by reading).
*Repro:* `t2.py dup_after_crash`, `abort_after_crash` (injected). *Fix:* make the `integrated_as` check part of `_recover` and use it in `propose`, `rebase` and `abort`.

### 13. The wrong branch can be fast-forwarded
`gitops.py:164`. If the user runs `git switch -c feature` between the clean check and the merge, `feature` receives the commit and `main` does not. The error says that `main` moved. The window is tens of milliseconds.
*Repro:* `t8.py switch_branch` (injected). *Fix:* as finding 1, name the ref explicitly.

### 14. Committing while the user rebases the trunk blocks their rebase
`gitops.py:125` (`checkouts_of`). During `git rebase` the branch counts as not checked out, so `update-ref` moves it. The user's `git rebase --continue` then fails every time with `cannot lock ref 'refs/heads/main'`. No commit is lost, but the user must repair it by hand. Git refuses such updates itself in `git branch -f`.
*Repro:* `t2.py user_rebasing`. *Fix:* refuse while `rebase-merge` or `rebase-apply` names the trunk in any worktree.

### 15. Smaller points
- An agent that keeps proposing unchanged rejected content is never escalated: 7 proposals, 1 failure counted (`:1176`). This is deliberate in the code, but "every transaction reaches a decision" then depends on the agent. `t11.py escalated_unverifiable`.
- For a transaction still in `registered`, `rebase` loses its message ("assumptions to re-check ..."): `observe` overwrites `decision_reason` with an empty string. `t9.py reb_note`.
- The planner loses an indirect prerequisite whose middle link is outside the plan (b needs x, x needs a, plan of a and b: same wave). A note names x. It also notes "also needs a" when a is already committed, because it checks the state of the wrong transaction (`planner.py`, `t.state != COMMITTED`). `t5.py`.

## Tried to break, and could not

- **Tree identity:** exec bit, symlink replacing a file, file replacing a directory, rename, deletion, empty file, names with spaces, Unicode and a newline, CRLF with `core.autocrlf=input`, mode-only change. The published tree had the id of the tested tree. A mode change after approval withdrew it.
- **Compare-and-swap:** a commit by hand immediately before the swap, with `main` checked out and not. The first `commit` failed cleanly, the retry validated again. In the stress run both transaction commits had a report for exactly their parent and tree. That is a small sample.
- **Full disk** during `propose` and `rebase`: no work lost, normal afterwards. Stash and other branches were unchanged in the stress run.
- **Deadlock and cyclic waits:** none, by argument and by test. A wait points to an earlier registered prerequisite or to an approved transaction, and an approved one waits for nobody. Three transactions in a ring of mutual conflicts: two landed, and the third stayed in `needs_revision` because my script did not repair the callers it broke.
- **`apply_delta` against real merges:** 7,000 random cases, 3,551 clean merges, 21,306 comparisons, both directions. Parameters, order, annotations, defaults, return type, async, raises, fields and values all agreed. Excluded: 783 cases with reordering or the same name added twice, where Git has no single right answer. Only Python was tested. 23 answers were over-cautious.
- **`commute`:** in 21 of 21 cases one side's positional constructor order shifted, so "either order gives the same type" is false for positional callers. In both cases I ran, another signal reported the pair.
- **Scheduler:** 6,000 random plans against an independent statement of the cost rule, and 8,000 with stored waits, adopted orders and known conflicts. No violation of prerequisites, wave order, `max_parallel` or the documented costs, and no known conflict in one wave.

## Unconfirmed

- **Starvation.** With a commit by hand every 2.5 s, no transaction landed during more than 120 of them. By accident two stress runs shared the machine, so validation was slow. `commit` gives up after 5 attempts and holds the global commit lock meanwhile.
- **Existing tests.** A run of `tests/transactions`, `tests/conflict` and `tests/scheduler` at about 16:35, while `detector.py` was being edited, had 3 failures: `test_optional_parameter_with_a_changed_body`,
  `test_failure_after_a_rebase_is_attributed_to_the_interaction` and `test_ablations`. Not investigated; the cause may be the unfinished edit. Run them again when that work is done.
- **Waiting on an approved transaction whose agent has died** has no time limit. By reading.
- **Not tested:** power loss, network file systems, submodules, TypeScript in the three-way check, a trunk branch that is renamed or deleted while transactions are open.

## Statements in `research/formal-model.md` that are no longer true

| Section | Statement | Now |
|---|---|---|
| 4 | `bench/validate.py` runs hidden tests on the merge and the reconciliation, not on A or B alone; the data cannot separate Conf_T from Joint_T | It runs them on A and B and records `interference` and `unmet_joint_requirements` |
| 7.1 | "skip if r already holds w's version" | Three-way: skipped if applying w's edit to r's version changes nothing (`threeway.py`), with the gap of finding 10 |
| 7.1 | Both sides writing a symbol is always a finding | Not if both only add different fields (`commute`), or made the same edit |
| 7.1 | A changed fingerprint of a read symbol gives a finding | The new `effects.py` first judges what a caller can notice of a changed body |
| 7.2 | T is linked, declared, check and changed tests, or the full suite when the link is unclear | Policy `auto`: full suite if it is fast enough, otherwise selection by recorded coverage plus static links |
| 7.2 | Order of verdicts | A pass on an incomplete selection is now `unverified` |
| 7.3 | READ_SET is declared plus inferred reads | Also `observed` ones, from `record_reads` and `trace` |
| 7.3 | VALIDATE: causes of `needs_revision` | Also a textual clash with the trunk, and `require_tests` without a passing run. A failure after a rebase may be reassigned to the interaction |
| 7.3 | An approval stores (x, h, whether tests were asked for) | Also the tree id, the report id and `evidence` |
| 7.3 | COMMIT validates again if `head() != h` | Also if the merged tree differs from the approved one; it publishes only that tree |
| 7.3 | FORWARD warns if risk >= 0.5 | `notify_risk` is 0.45 |
| 7.3 | More than three failed revisions "bounds repeated failure" | Only for changed content (finding 15) |
| 7.4 | Each pair gets the cheapest mode | Not for known conflicts and existing waits, which are always sequenced. A passed run multiplies *p* by 0.2 |
| 8, P1 | "The published tree is the tree that was validated", under A1 to A3 | True for `COMMIT`, but A1 fails in practice: finding 1 brings transaction content to the trunk through the user's commit |
| 8, P2 | Text after the proof: approval without tests is possible | Still possible, but not with `require_tests: true`. `verified_compatible` does not imply that a relevant test ran (finding 6) |
| 9 | Published tree equals verified tree: violated | Fixed; the old reproduction is now a passing test |
| 9 | Approval without a passing run: "consider a strict mode" | Exists (`require_tests`), and approvals carry `evidence` |
| 9 | `_infer` keeps only declared reads | It keeps every read that is not inferred |
| 9 | Full suite at commit is off by default | On by default for suites within the time limit |
| 9 | Hidden benchmark tests run on the merge only | See section 4 |

Section 3 defines "invalidated" as any interface-stale read. The code never did this: it acts only on certain or reproduced conflicts, so an added optional parameter invalidates nobody. The text should call it a definition.
The state table in section 6 and the three cost formulas in 7.4 match the code.
