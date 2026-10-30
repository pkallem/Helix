# Roadmap

Four words are used strictly in this project:

- **planned**: described only
- **implemented**: the code exists and runs
- **tested**: automated tests exercise it, including failure cases
- **validated**: a recorded experiment supports the claim; the result may be negative

Current status per capability is in [STATUS.md](STATUS.md).

| Phase | Outcome | Exit check |
|---|---|---|
| 1 Research and architecture | Literature review, formal model, shared contracts | Every citation opened at its source; novelty limits stated |
| 2 Repository intelligence | Incremental genome, semantic diff, history | Incremental snapshot equals a rebuild on random edits |
| 3 Semantic transactions | Lifecycle, assumptions, conflict detection | Two racing processes cannot both commit against the same trunk head |
| 4 Behavioural verification | Sandboxed base / A / B / combined runs | Escape attempts fail; the headline conflict is confirmed by execution |
| 5 Coordination | Scheduling, notifications, invalidation | Additive changes that nobody depends on raise nothing |
| 6 Integrations | CLI, REST, MCP, SDKs, hooks | A real MCP client completes a transaction |
| 7 Workspace UI | Views backed by the API | Every view checked against a live server |
| 8 Evaluation | Seven conditions, ablations, scalability | All figures generated from recorded runs |
| 9 Release | Docs, reproduction guide, manuscript | A clean checkout installs and runs the demo |

The first milestone is the vertical slice: two agents whose changes merge cleanly in Git, pass
alone and fail together (`benchmark/demo.py`). Everything else builds on it.

Deliberately not included until measurements justify them: a graph database, a learned conflict
ranker enabled by default, and any hosted service.
