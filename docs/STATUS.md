# Status

Draft, updated while the project is being built. The words are defined in [ROADMAP.md](ROADMAP.md).
"Tested" below is what each component's owner reported; the full system run is still to come.

| Capability | Status | Known limits |
|---|---|---|
| Genome engine | tested | Python and TypeScript/JavaScript. **On two packages it had never seen, about half of the direct calls are missing** (pint 48.9%, mpmath 54.1%); on four packages that guided the fixes it is 11 to 13%. Links marked as resolved are about 99% right, guessed ones 47 to 63%. No changed function was missed |
| History, memory, context | tested | Small and synthetic repositories only |
| Transactions, conflicts, scheduler | tested | The data-loss findings of the [review](reviews/transactions-correctness.md) are fixed, with fault injection, a full disk and a stress test. Remaining risks: power loss, programs that keep old files open, a very busy trunk. Six earlier test failures were never explained and did not return in five rounds. Still try it on a copy first |
| Behavioural verification | tested on macOS | Linux sandbox never run; where no sandbox works, nothing runs unless the user agrees; no Docker; tests that need a local server or database fail |
| API, CLI, MCP, SDKs | tested | No live session with Claude Code, Codex or Cursor; GitHub workflows never run |
| Workspace UI | tested | The research page has not been checked with the final data |
| Benchmark and live experiments | in progress | On development cases no advantage over a merge queue that tests the merge: 10 against 6 failed pairs of 48. Unseen cases, replayed without agents: the detector is no better than chance on the main set (AUROC 0.45); a queue with both authors' tests finds all 32 conflicts. No live comparison on unseen cases |
| `clash` command | tested on macOS; run with a real model on the sample shop and two real projects | Generated tests are Python only. Own tests found the clash in both projects, the model in one. The example workflow has never run on GitHub |
| Witness check (a model writes tests) | tested, off by default | Sends code to a provider. On unseen small repositories 14 of 15 pairs and no false alarm, but no benefit over asking the model without running tests (`research/w-study.md`, W4). Merges of real size: 20 of 20 planted conflicts, but 0 of 12 natural ones, whose changed files did not all fit into the prompt. A search for more natural conflicts gave too few to test it (`research/realmerges.md`, W5 to W8) |
| Real-merge studies | finished | Results in [RESULTS.md](RESULTS.md) |

## Not done

- **Independent security review: started, not completed.** The review agent was stopped by the model
  provider's safeguards and produced no findings. The component owners tested their own defences, but
  nobody independent has checked them. Treat untrusted repositories with care until that has happened.
