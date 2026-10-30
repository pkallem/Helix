# How the witness check is connected to the transaction manager

`helix.witness` asks a language model for tests that fail on the combination of two changes. `transactions/witnesses.py` calls it for open transactions. It is off by default, because it sends source code to a model provider.

## Switching it on

- `WorkspaceConfig.witness` (`WitnessConfig(enabled=True)`). It is never read from `.helix.yml`: a repository must not be able to send its reader's code away.
- `Workspace` hands a `WitnessChecker` to `TransactionManager(..., witness=...)`. With `None`, or with the check off, there is no thread, no request and no witness record.
- `ManagerConfig.witness_delay` (20 seconds, a choice and not a measurement): how long proposals are collected before one check covers them.
- `Workspace.close()` calls `manager.close(timeout=0)` before it closes the store. A larger timeout waits for a check that is running.

**Processes that end soon** (command line, hooks) take the background thread with them. They have to call `manager.check_witnesses()`, which runs one round, waits for it and returns the reports. Whoever does not call it gets no witnesses.

## A round

`propose` and `commit` start it in a background thread after they have released their locks. It holds only `locks/witness-round.lock`, so a request that takes minutes, or fails, delays nobody. What is left to do is worked out from the store each time, so the next round makes up for one that died with its process.

1. **Old witnesses first.** Wherever a version changed, the known witnesses of the pair run again. No model is needed.
2. **One request for many changes.** Pairs that were not examined in their present versions, and have no standing witness, are put to `WitnessChecker.check` together. Pairs are recognised by their patches, so landing or rebasing an examined change normally asks nothing again.
3. **Late results are dropped.** If a version changed meanwhile, nobody is told. The witness is kept, and step 1 of the next round tries it on the new version.

The manager does not use `review`, which asks once per transaction. What has landed shares the request with the open changes that began at the same commit. With different starting commits it is one request for each starting commit with unexamined landed work, and possibly one more for the remaining pairs. The checker can add one repair request to each check, and one retry after an error that allows it.

**Rejected work is not sent.** A transaction in `needs_revision` will change and would be paid for twice. It takes part again once it is proposed anew; its old witnesses still run.

If a check ends with `not_checked`, the reason is in the stored `WitnessReport.notes`. Its pairs are tried again after the next `propose` or `commit`.

## When the changes do not fit into one prompt

Small changes are shown whole, large ones share the rest equally, and Python source is chosen before other files. The order of the changes in the prompt stays. A patch of one file is shown whole or not at all, and what is left out is named. The merged files and the unchanged ones get what remains after the patches. A change of which nothing fits is not asked about: that still happens if each of its patches is larger than the room that is left. If everything fits, the prompt is the one measured in study W3, byte for byte; a test holds its hash.

## What becomes of a witness

- **Advice only.** Findings are kept apart from the stored conflicts and added when somebody calls `manager.conflicts()` or `manager.conflict(id)`. Detection, validation, commits and the scheduler never see them.
- It becomes a signal named `witness`, with weight 0, on the open conflict of its pair. Without one, a `SUSPECTED` conflict with `first_seen_by = "witness"` is shown.
- Each open side gets one notice per pair, severity `warning`, also through `digest()`: "a generated test fails on the combination", the model's reason and the test's source, both as quotations. More tests on the same pair are only counted.
- One-sided witnesses are marked. They are the normal case and no reason to hide one.
- **A two-sided witness is no stronger evidence than a one-sided one.** A test can ask first whether the other feature is there (`if not hasattr(book, "annotate"): return`) and then pass on that side without testing anything. In study W3 five of nine two-sided witnesses did this. Do not rank, filter or word findings by this mark. It says only on which sides the test ran without an error.
- If an old witness still fails after a revision, the side that revised gets one line without the source, provided it had read the first notice.
- The notice is withdrawn when the test no longer counts as a witness, or the other side is aborted.
- No witness means "nothing found", never "compatible". `warnings`, `omitted` and `notes` are in the stored report; notices do not repeat them.

The manager also uses `Bench`, `verdict` and `functions` from `witness.rules`. Changes there have to keep `transactions/witnesses.py` working.

## Tests

`tests/transactions/test_witnesses.py` covers the connection with a scripted provider: off, one notice for each side, landing, revision, trouble with the check, nobody waiting, late results, and cost. `tests/witness/` covers the check itself.

## Known limits

- If a change lands unexamined and another one is rebased onto it before it is proposed, that pair is never asked about: the two no longer exist separately.
- If a process ends during a request, the answer is lost and its worst-case cost stays reserved, so `total_usd` is reached earlier.
- Commits made by hand on the trunk start no round before the next `propose` or `commit`.
- After a failure whose cost is unknown, the worst case stays reserved, and the next attempt reserves again. `total_usd` ends this.
- The connection was tested with a scripted provider only. The quality and delay of real answers in this setting are unknown.
