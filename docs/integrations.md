# Integrations

Every interface is a thin layer over the same store in `<repo>/.helix-state`, so agents using different ones
still see each other. Commands run inside a transaction's worktree find the main repository by themselves.

| Interface | Use it for |
|---|---|
| `helix mcp` | coding agents that speak MCP: Claude Code, Codex, Cursor |
| `helix serve` | the UI, the REST API and the TypeScript SDK, on 127.0.0.1:7461 |
| `helix.sdk` | Python agents and graphs, in process or over HTTP |
| `helix ...` | people, scripts, Git hooks and CI |

## What was run

| Integration | Status |
|---|---|
| MCP server | Run by the test suite with the official Python client over stdio |
| Claude Code hook handler | Run by the test suite with JSON in the documented shape |
| Claude Code connecting to the server | Run once by hand with 2.1.358: `claude mcp list` reports it as connected |
| Claude Code session with a model | **Not run**, and so the hooks have not fired inside a real session. It would use a paid model |
| Codex, Cursor | **Not run.** Neither is installed here. Configuration follows their documentation |
| LangGraph nodes | Run with langgraph 1.3 and a scripted work step; the test is skipped when langgraph is absent |
| Custom loop | Run with a scripted model. The call to the Claude API itself was **not run** |
| TypeScript SDK | Built with tsc and run on Node 18 against a live server |
| Git hooks | Run with real `git commit` and `git push` |
| GitHub workflows | **Not run on GitHub.** `ci check` itself is tested |

## MCP

Install with `pip install -e ".[mcp]"`. There are eleven tools:

| Tool | Purpose |
|---|---|
| `register_task` | start a transaction; get a worktree, a branch and any conflicts |
| `declare_changes` | update intended writes, reads, assumptions and behaviour changes |
| `find_symbols`, `inspect_symbol` | query the repository; discover dependents, dependencies and tests |
| `trace_history` | how a symbol changed; which commits to suspect for a regression |
| `get_context` | the smallest useful context, current for the transaction |
| `list_transactions` | what other agents are changing |
| `check_conflicts` | re-read the worktree; conflicts and notifications; acknowledge |
| `request_verification` | test the change with the trunk, or with another transaction |
| `sync_task` | adopt the latest trunk |
| `complete_task` | propose, integrate or abort |

An MCP server cannot interrupt its client. Unread critical notifications are therefore put at the top of every
result, including errors, for the transaction named in the call. A call that names none carries those of every
transaction registered in the session. They repeat until acknowledged through `check_conflicts`: in full the first time and whenever the text changes, then
as one line. A notice that no longer applies is withdrawn and disappears. Acknowledging it afterwards is not an error
and answers `already_resolved`. Quoted lines start with `|`, because they contain code and other agents' words.

Verification can take minutes, so raise the client's tool timeout where it is short.
`HELIX_AGENT` sets the agent's name; `HELIX_TX` ties a session to an existing transaction.

### Lean style

Every request of a model carries the tool list and the instructions again. Set `HELIX_CLIENT=lean` in the
server's environment for a server that says much less; an embedding program sets `ClientConfig(style="lean")`.

| | Tools | Tool list, characters | Instructions | Together |
|---|---|---|---|---|
| `full` (default) | 11 | 8,550 | 928 | 9,478 |
| `lean` | 4 | 1,033 | 285 | 1,318 |

The tool list is counted as compact JSON of `tools/list`. It is the same bytes in every call and every session, so prompt
caching works.

| Tool | Purpose |
|---|---|
| `register_task(title, objective)` | start a change; get the worktree to edit in |
| `lookup(what)` | a symbol, its users and its tests, or a search, in a few lines |
| `check_conflicts()` | what others' changes mean for this one, each said once |
| `complete_task(merge)` | check and test; if not accepted, say why with the failing tests, shortened |

- The agent declares no plan. What it changes is read from its worktree.
- A session has one open transaction, so no tool takes its id. A person drops one with `helix tx abort ID`.
- Only `check_conflicts` and `complete_task` may merge finished changes into the worktree. News that comes with another
  answer never does.
- `complete_task` leaves the main branch alone unless `merge` is true.
- The Claude Code hooks below are written for the full style.

### Claude Code

Copy `examples/claude-code/.mcp.json` to the repository root, or run:

    claude mcp add --scope project helix -- helix mcp

Claude Code asks you to approve a project server the first time.

Hooks are optional and make coordination independent of the model remembering to ask. Merge
`examples/claude-code/.claude/settings.json` into your own settings.

- **PostToolUse** re-reads the worktree after an edit and adds new warnings and critical notifications to the
  model's context, once per session each.
- **Stop** shows unread critical notifications. With `--block-stop` it sends the agent back to work once. It
  checks `stop_hook_active`, so it cannot loop.

Both do nothing outside a transaction's worktree, and a failure inside them never blocks Claude Code.
Documentation: [hooks](https://code.claude.com/docs/en/hooks), [MCP](https://code.claude.com/docs/en/mcp).

### Codex

Add `examples/codex/config.toml` to `~/.codex/config.toml`, or to `.codex/config.toml` in a trusted project.
Keep `tool_timeout_sec` high: the default is 60 seconds.
Documentation: [MCP in Codex](https://learn.chatgpt.com/docs/extend/mcp).

### Cursor

Copy `examples/cursor/mcp.json` to `.cursor/mcp.json`. If the server does not start, replace
`${workspaceFolder}` with an absolute path; users have reported versions that do not expand it.
Documentation: [MCP in Cursor](https://cursor.com/docs/mcp).

## Python

```python
from helix.sdk import connect, HelixError

with connect(".") as rg:                          # or connect("http://127.0.0.1:7461")
    tx = rg.register("agent-1", "Round prices to cents", intended_writes=["shop/price.py::total"])
    ...                                           # edit files in tx.worktree
    rg.observe(tx.id)
    tx = rg.propose(tx.id)                        # approved, needs_revision, deferred or escalated
    print(tx.state, tx.evidence)                  # only "tested" means that a test ran the change
    for event in rg.stream(after=-1): ...         # follow what other agents do
```

Both clients have the same methods and return the same models. Refused requests raise `HelixError` with
an HTTP-style `status`.

- `examples/langgraph/coordinated_node.py`: register, work, settle, and go back to work with the reasons when
  the transaction needs revision.
- `examples/custom-loop/agent_loop.py`: a tool loop that puts notifications in front of the model every turn.

## TypeScript

```ts
import { Helix } from "@helix/sdk";

const rg = new Helix();
const tx = await rg.register({ agent_id: "web-agent", title: "Rename a field", intended_writes: ["api.ts::User"] });
for await (const e of rg.stream({ after: -1 })) console.log(e.type, e.ref);
```

It has no runtime dependencies and needs Node 18. It is not published to npm: run `npm ci && npm run build` in
`sdk-ts`. The types are generated from the Python models by `sdk-ts/scripts/gen_types.py`, and a test fails when
they are out of date. The server sends no CORS headers, so a web page on another origin cannot use it.

## Approved is not the same as tested

When no test could confirm a change, its `evidence` is `untested`. The CLI and the MCP server then say "approved,
not tested". With `suite_only`, tests passed but none is known to run any changed code. That reads "approved, tests
passed, none known to run the change" and never counts as tested. If changed code is
known to be run by no passing test, `tx propose`, `verify` and `ci check --verify` exit with 3 and name it. If nothing was recorded, they say
"not known to be tested". Set `require_tests: true` in `.helix.yml` to refuse such
approvals. Reports name the exact commits that were tested in `subject_commits` and `target_commit`.

A commit request can succeed without a commit: if the trunk moved, the change is validated again and may be sent back.
Check `committed` in the answer; `message` gives the reason. `helix tx commit` then exits with 1.

## Witness check

`helix tx witness --send-code` lets a language model write tests that fail on pairs of proposed transactions, and runs
them in the sandbox. **It sends source code to a model provider and costs money**, so it is off by default and needs
`--send-code`, or `HELIX_WITNESS=1` in your own environment. `.helix.yml` cannot switch it on. Before the first
request it names the provider, the model and the cost limits. `helix serve --witness` runs the same check in the
background after each proposal and commit.

The result is advice and changes no decision. Exit code 1 means that a test fails on a combination, 3 that something could
not be checked. Finding nothing does not show that the changes are compatible.

## Schedules

`helix schedule`, `POST /api/schedule` and the SDKs' `schedule` only give advice. Adopting a plan
(`helix schedule --adopt`, `POST /api/schedule/adopt`, `adopt_schedule`, `adoptSchedule`) makes its order decide
who adapts when two transactions overlap. The one that waits is told what for, and unread notices to the one that goes
first are withdrawn. It starts, stops and blocks nothing. `GET /api/schedule/adopted` (`adopted_schedule`, `adoptedSchedule`) shows the orders in force. It is not an MCP tool, because one agent should not reorder
the others.

## Partial history

Analysing history for the first time is slow, so the server and the MCP tools spend about 5 seconds per call and the
CLI up to `--budget` seconds. Repeating a call continues from the cache. A row with `analyzed: false` was **not
examined**: it has no counts, and a suspect's score of 0 there means nothing. `truncated` means that older commits were
left out, and `track` then ends with a `history_truncated` row. The CLI and the MCP tools say this in words.

`boundary: true` marks the edge of a shallow clone. What that commit changed is unknown, and repeating the call will not
help; `git fetch --unshallow` would provide the missing commits. Helix never runs it for you.

## Git hooks

    helix hooks install            # post-commit and pre-push; they report and never block
    helix hooks install --block    # pre-push refuses detected and verified conflicts
    helix hooks uninstall

An existing hook is moved aside, still runs first with its arguments and input, and is restored on uninstall. If
`core.hooksPath` is set, as Husky does, nothing is installed and the command says what to add by hand. The hooks
act only in a transaction's worktree. `git push --no-verify` skips them.

## Continuous integration

`examples/github/helix.yml` compares a pull request with its base and with other `rg/*` branches:

    helix ci check --base origin/main --head HEAD --against 'origin/rg/*' [--verify [--policy auto|selective|full]] [--fail-on detected]

| Exit code | Meaning |
|---|---|
| 0 | nothing at or above `--fail-on` (`regression`, `detected`, `suspected`, `never`) |
| 1 | a finding at or above it, or a failed verification |
| 2 | the check could not run, for example in a shallow clone |
| 3 | untested: `--verify` was given or `require_tests` is set, there is no finding, and changed code is run by no passing test, or tests could not run |

A change of documents only (Markdown, reStructuredText, AsciiDoc, license files and the like) needs no test and exits with 0. Every
other file can change behaviour, so configuration, SQL and data count as code. For these a passing suite is enough, because
no test can be seen to run them; the output says so.

`require_tests` is read from the base's `.helix.yml`, so a pull request cannot switch it off for itself. Without
it and without `--verify`, a clean result exits with 0 and says that it rests on static analysis only.

Every verdict is printed with its `basis:`, which says whether the whole suite ran or a selection, and why. For a suite
that is too slow to run each time, `helix coverage record` runs it once and remembers what each test executes. That
record is stored in the repository's `.helix-state` directory, so a CI job has to cache the directory to profit from it.

With `--verify`, a suspicion also shows what the run says about it: `exercised` by a passing test, `open` if none ran it,
or `undecided` if that could not be traced. Exercised does not mean compatible.
The output names the clearing rule in force, which is the one transactions use, and says why it did or did not clear each
suspicion.

It stores no transactions, writes a Markdown report to `$GITHUB_STEP_SUMMARY` when that is set, and needs the full
history (`fetch-depth: 0`). `--verify` runs tests from the pull request. Use the `pull_request` event with a
read-only token, never `pull_request_target`.

## HTTP server security

The server has no authentication, so it binds to 127.0.0.1 only. It refuses any other Host name, which stops DNS
rebinding, writes from another origin, and bodies over 1 MB. Any program running as you can still use it. For a UI
development server on another port, pass `--allow-origin http://localhost:5173`.
