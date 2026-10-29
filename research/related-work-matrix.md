# Related-work matrix and novelty statement

Date: 2026-12-26. Sources and search limits: [literature-review.md](literature-review.md). Each cell records what the opened text
states. **?** means the text we read does not settle it; it does not mean absent.

## 1. Closest systems

Dimensions, chosen because our claim depends on them:

- **Unit**: granularity of tracked state.
- **Versioned reads**: reads are recorded with a version and checked for staleness.
- **Assumptions**: conditions beyond "this version is unchanged" are recorded and rechecked.
- **Combined run**: interference is confirmed by executing the merged result against solo runs.
- **In-flight notice**: a running agent is told that something it relies on changed.
- **Commit gate**: integration requires validation against the current shared head.

| Work | Domain | Unit | Versioned reads | Assumptions | Combined run | In-flight notice | Commit gate |
|---|---|---|---|---|---|---|---|
| Crystal (2011, 2013) | human VCS | repository | no | no | yes (speculative merge, build, test) | yes, to people | no |
| Palantír (2008) | human VCS | file; public methods and variables | no | no | no | yes, to people | no |
| SMAT / SAM (2020, 2024) | merges | method under test | no | generated tests | yes, base / left / right / merge | no | no |
| SafeMerge (2018) | merges | program outputs | no | no | static verification | no | no |
| Bucond (2022) | merges | program entity | no | no | no (static, 57 patterns) | no | no |
| SubmitQueue (2019) | CI | change, build target | no | no | yes, speculative builds | no | **yes** |
| Claim Plane (2026) | coding agents | file, region, symbol, contract, schema | **yes** (intents bound to a base commit) | declared dependencies, preserve policies | no; says it does not replace tests | yes (notify, replan) | **yes**, pre-write admission |
| STORM (2026) | coding agents | file | **yes** | no | no | rejection at write time | write-time check |
| AECP (2026) | coding agents | symbol in a contract artifact | contract revision | contract | tests at the end | **yes**, consumers marked stale | consumer must re-register |
| NP-Bench / Nerveplane (2026) | coding agents | file scope, contract | ? | contracts | yes, in the benchmark grader | yes (one arm) | merge order |
| TMerge (2026) | agents, including code | workspace state | **yes**, replay validated | no | replay, not solo against combined | no | **yes** |
| readset (2026) | coding agents | file, hunk | **yes** | no | no | rejection | merge check |
| CoAgent (2026) | live systems | tool-defined objects | **yes** | agent judges relevance | no | **yes** | serialisable for ideal agents |
| ATR (2026) | general agents | typed evidence | **yes** | **yes**, executable premises | no | no | **yes** |
| S-Bus (2026) | shared agent state | state shard | **yes**, reconstructed | no | no | rejection | **yes**, observed reads only |
| Mraz et al. (2026) | agents, coding example | footprint; granularity left open | proposed | no | no | proposed | vision paper |
| STALE (2026) | benchmark | test | no | no | **yes** | oracle message only | not a system |
| **Helix (designed)** | coding agents, Git worktrees | symbol, signature and body separately | yes, with source and confidence | yes, optionally as tests | yes | yes | yes |

The last row describes code that was read on 2026-12-26 while it was still being written. It had not been evaluated, so it states what the system is built to do and not a
demonstrated result. Exceptions, such as approval when tests could not run, are in [formal-model.md](formal-model.md), section 9.

## 2. What is not novel

Stated plainly, so that no document in this project claims it:

1. **Optimistic concurrency control for LLM agents**: STORM, S-Bus, CoAgent, TMerge, readset, ATCC.
2. **The term "semantic transaction"** for agents: Cordon. The idea of using semantics in transaction processing is from the 1980s.
3. **Symbol- and contract-level intents with dependency invalidation, for coding agents, in SQLite behind MCP and a CLI**:
   Claim Plane. This is the closest architecture to ours.
4. **Recording reads, writes, assumptions, version dependencies and verifier obligations per action**: named as an open problem in
   *Code as Agent Harness*, which means others are working on it.
5. **Executable assumptions with selective recheck**: ATR, outside code.
6. **"Passes alone, fails together" and solo against combined grading**: STALE; earlier SMAT and Crystal.
7. **Write skew as the model for clean but broken merges**: Mraz et al.; Jaffray.
8. **Static detection of removed, renamed or re-signed symbols across branches**: Bucond.
9. **Never landing against an unvalidated trunk head**: SubmitQueue and merge queues in general.
10. **Notifying an agent that its context is stale**: CoAgent, AECP, NP-Bench.
11. **Conflict-aware task scheduling**: Cassandra for people, NP-Bench and cohesion-aware partitioning for agents.

12. **A merge queue as the baseline for agents that handle several changes**: BulkPR-Bench (arXiv 2608.02685).
13. **Generated tests on base, both sides and merge**: SMAT; with a language model, ConflictLens and Barbosa et al.

**The core idea has been done in parts, and most of the architecture has been published.** A paper claiming "the first semantic
transaction system for coding agents" would be wrong.

## 3. Which work comes closest

- **As a system: Claim Plane.** The difference is *when and on what evidence* a conflict is decided. Claim Plane admits or blocks before
  writing, from declared intent. Its confirmatory study reached its gain with 96.7% of runs serialised. Our design lets work proceed, treats
  a predicted conflict as a hypothesis, and decides by running the merged result.
- **As a problem statement: STALE.** It measures headroom with an oracle message and leaves generated messages open.
- **As theory: Mraz et al.** They ask the granularity and isolation questions and leave them open.

## 4. Narrowest defensible contribution

**Updated 2026-12-27.** The claim below did not survive: the system showed no advantage over a merge queue that tests the merge, on development data, and its detector was no better than chance on blind cases. What can be defended now is empirical, in this order: (1) the comparison with that queue, with criteria written first and all failures reported; (2) the replay of real Python
merges, including that recorded merges hide repaired conflicts; (3) publishing exactly the tested tree, also in a checkout in use, as engineering; (4) the witness check, which met its mark on unseen constructed cases (W4) without a benefit over asking only, and confirmed nothing in 100 real merges (W5). Titles and abstracts for each outcome: [paper/framing.md](paper/framing.md). The earlier text follows.

> For coding agents in isolated Git worktrees, we evaluate whether symbol-level versioned reads, with predicted conflicts confirmed by solo
> against combined execution, can produce *automatic* notices that recover failures which otherwise appear only after merging, and
> at what cost in test executions, tokens and false alarms.

This is an **empirical** contribution about a combination. The paper presents it as an open implementation plus an empirical test. Its main comparisons are with
dependency-aware scheduling and with a merge queue; the comparison of message contents is exploratory ([protocol.md](protocol.md)). A claim about notices holds only if:

- the notices beat a **vague warning**, and beat a **merge queue that returns the failing combined test** at commit time;
- the gap to an **oracle message** is reported;
- the confirmation step measurably reduces false alarms against prediction alone;
- cases we wrote ourselves are described as constructed, with no claim about prevalence.

If the notices do not beat the merge queue, the honest conclusion is that a merge queue is enough, and that result is worth reporting.

## 5. Wording for other project documents

| Avoid | Use |
|---|---|
| "first", "novel concurrency control for agents" | "combines", "evaluates" |
| "semantic transaction" as our term | define it, and cite Cordon for prior use of the name |
| "guarantees no semantic conflicts" | "no commit against a trunk head that the transaction was not validated against"; add "with tests" only for `verified_compatible` |
| "serialisable" | "serial commit order; reads validated where observed" |
| "detects semantic conflicts" without qualification | "detects conflicts that the selected tests can expose" |
