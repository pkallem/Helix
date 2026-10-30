<p align="center">
  <img src="docs/assets/banner-dark.svg" alt="Helix: both branches pass, together they break. Find out before you merge." width="100%">
</p>

<p align="center">
  <a href="https://helix-five-ashen.vercel.app"><img alt="Live page" src="https://img.shields.io/badge/Live_page-0a0a0a?style=for-the-badge&logo=vercel&logoColor=white"></a>
  <img alt="Developer tool" src="https://img.shields.io/badge/Developer_tool-CLI_%2B_MCP-6E56CF?style=for-the-badge">
  <img alt="For AI coding agents" src="https://img.shields.io/badge/For-AI_coding_agents-2563eb?style=for-the-badge">
  <img alt="Semantic conflict detection" src="https://img.shields.io/badge/Semantic-conflict_detection-dc2626?style=for-the-badge">
  <img alt="Local first" src="https://img.shields.io/badge/Local--first-16a34a?style=for-the-badge">
  <a href="LICENSE"><img alt="License Apache 2.0" src="https://img.shields.io/badge/License-Apache_2.0-d97706?style=for-the-badge"></a>
</p>

<p align="center">
  <a href="https://helix-five-ashen.vercel.app"><b>Live page</b></a> ·
  <a href="#quick-start">Quick start</a> ·
  <a href="#how-it-works">How it works</a> ·
  <a href="#for-teams-of-agents">For agents</a> ·
  <a href="#under-the-hood">Architecture</a> ·
  <a href="#does-it-work">Results</a>
</p>

<p align="center">
  <img src="docs/assets/clash.gif" alt="Terminal recording: two branches merge cleanly and all tests pass. helix clash then writes a test that passes on agent-2 and fails on both together." width="820">
  <br><sub>A real run on the <a href="examples/clash/setup.py">sample shop</a>. Waiting time is shortened. The check cost $0.0006.</sub>
</p>

Helix finds the conflicts Git can't see, and gives you a failing test that shows them.
It is made for people who run several coding agents on one repository.

## Features

<table>
<tr>
<td width="50%" valign="top">
<img src="docs/assets/clash.png" alt="A clash report in the terminal">
<h3>Catches clean merges that break</h3>
<p>Both branches pass, Git merges them, and the behaviour is still wrong. Helix shows the failing test.</p>
</td>
<td width="50%" valign="top">
<img src="docs/assets/dashboard-conflict.png" alt="A conflict with its evidence in the dashboard">
<h3>Evidence, not opinions</h3>
<p>Every conflict carries what was found, how it was found, and what was actually run.</p>
</td>
</tr>
<tr>
<td width="50%" valign="top">
<img src="docs/assets/dashboard-graph.png" alt="The code map">
<h3>A map of your code</h3>
<p>Functions, classes, calls, endpoints and tests, for Python, TypeScript and JavaScript.</p>
</td>
<td width="50%" valign="top">
<img src="docs/assets/dashboard.gif" alt="Agents working in the dashboard">
<h3>Coordinates agents while they work</h3>
<p>Each gets its own worktree and hears about changes that affect it. Recorded with scripted agents.</p>
</td>
</tr>
</table>

## Built with

<p>
  <img alt="Python" src="https://img.shields.io/badge/Python-3776AB?style=for-the-badge&logo=python&logoColor=white">
  <img alt="TypeScript" src="https://img.shields.io/badge/TypeScript-3178C6?style=for-the-badge&logo=typescript&logoColor=white">
  <img alt="React" src="https://img.shields.io/badge/React-20232A?style=for-the-badge&logo=react&logoColor=white">
  <img alt="Vite" src="https://img.shields.io/badge/Vite-646CFF?style=for-the-badge&logo=vite&logoColor=white">
  <img alt="FastAPI" src="https://img.shields.io/badge/FastAPI-009688?style=for-the-badge&logo=fastapi&logoColor=white">
  <img alt="SQLite" src="https://img.shields.io/badge/SQLite-003B57?style=for-the-badge&logo=sqlite&logoColor=white">
  <img alt="pytest" src="https://img.shields.io/badge/pytest-0A9EDC?style=for-the-badge&logo=pytest&logoColor=white">
  <img alt="Claude" src="https://img.shields.io/badge/Claude-D97757?style=for-the-badge&logo=anthropic&logoColor=white">
  <img alt="MCP" src="https://img.shields.io/badge/MCP-6E56CF?style=for-the-badge">
  <img alt="Vercel" src="https://img.shields.io/badge/Vercel-000000?style=for-the-badge&logo=vercel&logoColor=white">
</p>

## The problem

One agent changes what a function returns. Another writes new code that relies on the old behaviour. They never touch the
same line, so Git merges them without a word, and each agent's tests pass.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/problem-dark.svg">
  <img src="docs/assets/problem-light.svg" alt="agent-1 stores prices in cents, agent-2 adds free shipping from 50 dollars. Both pass their tests and Git merges them, but now every order ships free.">
</picture>

## Quick start

You need Python 3.11 or later and Git, on macOS (for Linux, see [Limits](#limits)). There is no package on PyPI yet, so install from a copy of
this repository:

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[witness,mcp,dev]"
```

Try it on the sample shop:

```bash
python examples/clash/setup.py /tmp/shop
helix -C /tmp/shop clash                 # free: merges the branches and runs their tests
helix -C /tmp/shop clash --ai            # also writes the test that is missing
```

`--ai` uses Claude, so it needs an account there:

```bash
ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
```

Then, in your own repository:

| Command | What it does |
|---|---|
| `helix clash` | Compare all local branches that have work `main` does not |
| `helix clash fix-login new-cart` | Compare just these |
| `helix clash --ai` | Also let a model write the missing tests, for at most $0.05 per run |
| `helix clash --ai --save tests` | Keep those tests as files |
| `helix clash --json` | Print JSON for scripts. Exit code 1 means a clash, 3 means something could not be checked |

Your branches are never changed. Uncommitted work in a branch's worktree is included, so you can check while agents are still busy.

## How it works

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/how-it-works-dark.svg">
  <img src="docs/assets/how-it-works-light.svg" alt="Three steps: merge in private, run your tests, write the missing test. Each can show that two branches clash.">
</picture>

**The model's opinion is never enough.** A test it writes is run twice on each branch and twice on the two together. It is reported only if it

- fails on the two together,
- passes on at least one branch alone, and
- does not fail on the other one. It may be unable to run there, for example because the feature it calls does not exist yet.

Everything else the model suggests is dropped.

Every pair of branches goes through three checks, cheapest first:

```mermaid
flowchart TD
    S([Two branches]) --> M{Can Git<br/>merge them?}
    M -- no --> X1[[Clash: merge]]
    M -- yes --> T{Your tests pass alone<br/>but fail together?}
    T -- yes --> X2[[Clash: tests]]
    T -- no --> A{--ai given?}
    A -- no --> OK([No clash found])
    A -- yes --> W[Model writes tests<br/>for what looks wrong]
    W --> R{Does a test meet<br/>the witness rule?}
    R -- yes --> X3[[Clash: ai]]
    R -- no --> OK
    classDef bad fill:#f85149,stroke:#f85149,color:#fff
    classDef good fill:#2da44e,stroke:#2da44e,color:#fff
    class X1,X2,X3 bad
    class OK good
```

### The witness rule

A generated test counts only when running it proves the point. With $A$ and $B$ the two branches and $M$ their merge:

$$\text{witness}(t) \iff \neg\,\text{ok}(t,M)\;\wedge\;\neg\,\text{fails}(t,A)\;\wedge\;\neg\,\text{fails}(t,B)\;\wedge\;\big(\text{ok}(t,A)\vee\text{ok}(t,B)\big)$$

and each outcome must repeat in two runs.

| On `A` | On `B` | On both together | Verdict |
|:---:|:---:|:---:|---|
| ✓ passes | ✓ passes | ✗ fails | **Clash** |
| – cannot run | ✓ passes | ✗ fails | **Clash**, marked one-sided |
| ✗ fails | ✓ passes | ✗ fails | Dropped: one branch already does this |
| – cannot run | – cannot run | ✗ fails | Dropped: nothing shows it could pass |
| any | any | ✓ passes | Dropped: nothing breaks |

## For teams of agents

`clash` checks branches you already have. Helix can also coordinate agents **while they work**: each one gets its own worktree,
hears about changes that affect it, and lands only code that was tested together with everything before it.

<div align="center">
<img src="docs/assets/dashboard.gif" width="820" alt="The dashboard: agents at work, and a conflict between two of them with its evidence.">

<sub>Recorded from the real dashboard with scripted agents. Waiting time is shortened.</sub>

</div>

```bash
(cd ui && npm install && npm run build)      # once, in this repository; needs Node 18 or later
helix -C ~/my-project init              # once per project
helix -C ~/my-project serve             # the dashboard, on http://127.0.0.1:7461
```

```mermaid
sequenceDiagram
    participant A as Agent 1
    participant R as Helix
    participant B as Agent 2
    A->>R: register "Store prices in cents"
    R-->>A: a worktree of its own
    B->>R: register "Free shipping from $50"
    R-->>B: a worktree of its own
    A->>R: propose, commit
    R->>R: test the combined code
    R-->>B: total() changed, and you use it
    B->>R: revise, propose, commit
    R->>R: test the combined code
    Note over R: main holds exactly what was tested
```

| Connect | With |
|---|---|
| Claude Code, Codex, Cursor | MCP server, `helix mcp` · [example setups](examples) |
| Python agents, LangGraph | `from helix.sdk import connect` |
| TypeScript agents | [`sdk-ts/`](sdk-ts) |
| Anything else | REST API, `helix serve` |
| Claude Code, on request | [`/clash` skill](examples/claude-code/.claude/skills/clash/SKILL.md), checks your branches from the chat |
| Pull requests | [Example workflow](examples/github/clash.yml), compares a pull request with the other open ones (not yet run on GitHub) |

Setup, and what has been run with each: [docs/integrations.md](docs/integrations.md).

### Life of a change

Each agent's change is a transaction. It lands only after it has been checked against the exact trunk it lands on.

```mermaid
stateDiagram-v2
    direction LR
    [*] --> Registered
    Registered --> Active
    Active --> Proposed: content frozen
    Proposed --> Validating: detect and test
    Validating --> Approved: passed
    Approved --> Committed: trunk unchanged
    Approved --> Validating: trunk moved
    Validating --> NeedsRevision: conflict
    NeedsRevision --> Active: adapt
    Validating --> Deferred: wait for a peer
    Deferred --> Proposed
    Validating --> Escalated: ask a person
    Escalated --> Active
    Committed --> [*]
```

<sub>Main paths only. Any unfinished transaction can also be aborted.</sub>

## Under the hood

```mermaid
flowchart TB
    CLI["<b>helix clash</b><br/>branches you have"] --> C["<b>Clash check</b><br/>are these fine together?"]
    AG["<b>MCP · SDKs · dashboard</b><br/>agents at work"] --> T["<b>Transactions</b><br/>who is changing what"]
    T --> V
    C --> V["<b>Verifier</b><br/>merges in private,<br/>tests in a sandbox"]
    C -. optional .-> LLM["<b>Claude</b><br/>writes the missing test"]
    T --> G["<b>Code map</b><br/>what calls what"]
    V --> DB[("<b>SQLite</b><br/>.helix-state/")]
    G --> DB
```

| Part | Built with |
|---|---|
| Core, command line, server | **Python** · FastAPI, Typer, Pydantic, NetworkX |
| Reading code | **Tree-sitter** · Python, TypeScript and JavaScript |
| Storage | **SQLite**, one file inside your repository |
| Running tests | **pytest** in the macOS sandbox, or Bubblewrap on Linux |
| Dashboard | **TypeScript**, React, Vite, Cytoscape |
| Agent connections | **MCP**, REST, Python and TypeScript SDKs |
| Generated tests | **Claude** Haiku 5.5, optional |

### Finding suspects without running anything

For agents at work, Helix compares what one side **writes** with what the other **reads**, across the code map:

```mermaid
flowchart LR
    subgraph W["Writer's change"]
        w1[Symbols whose<br/>fingerprint differs]
    end
    subgraph R["Reader's change"]
        r1[New or changed<br/>dependency edges]
    end
    w1 --> J{{Signals}}
    r1 --> J
    J --> s1[Removed or renamed<br/>symbol still used]
    J --> s2[Call no longer<br/>fits signature]
    J --> s3[Declared assumption<br/>violated]
    J --> s4[Both edit the<br/>same logic]
    s1 & s2 & s3 & s4 --> K[Risk score]
    K --> D[DETECTED<br/>wrong by static reading]
    K --> U[SUSPECTED<br/>worth running a check]
```

Signals combine by noisy-or, $\text{risk} = 1 - \prod_{s}(1 - w_s v_s)$, where $w_s$ is the weight of a signal and $v_s$ how strongly the reader is affected. It ranks suspects; it is **not a probability**. Full table of signals: [docs/conflict-detection.md](docs/conflict-detection.md).

<details>
<summary><b>More it can do</b></summary>

<br>

| Command | Answers |
|---|---|
| `helix impact shop/prices.py::price` | What depends on this? |
| `helix diff main feature` | What changed in meaning, not only in text? |
| `helix track shop/prices.py::price` | How did this function get here, across renames and moves? |
| `helix suspects tests/test_cart.py::test_receipt v1.2` | Which commits should I check first for this regression? |
| `helix context "change how price works"` | What is the least a model needs to know for this task? |
| `helix hotspots` | Which files change often and are complex? |

<img src="docs/assets/dashboard-graph.png" width="820" alt="The code map in the dashboard">

</details>

<details>
<summary><b>Where things are</b></summary>

```
src/helix/
  clash.py         the clash command
  witness/         writes tests with a model and judges them
  verify/          merges in private, sandbox, test runs
  genome/          the code map
  transactions/    worktrees, notices, safe landing
  conflict/  scheduler/  history/  memory/  context/
  cli/  server/  mcp/  sdk/
ui/                the dashboard
sdk-ts/            the TypeScript SDK
examples/          sample shop, and setups for each agent
benchmark/ research/   the experiments behind the numbers below
```

</details>

## Does it work?

**On real projects.** We searched the history of 320 open-source Python projects for merges where Git saw no conflict but a person had to repair
the code by hand. We picked two that a test proves, and ran `clash` on the original branches:

| Project | What went wrong together | Your tests (free) | `--ai`, with your tests off |
|---|---|---|---|
| [jsonpatch](https://github.com/stefankoegl/python-json-patch) | One branch used up an iterator that the other still had to check, so invalid patches were accepted | ✓ found | ✓ found, $0.004 |
| [parsedatetime](https://github.com/bear/parsedatetime) | Both moved the end of a time range to the next day, so it moved twice | ✓ found | ✗ missed |

**In small made-up repositories**, with the tests that would have revealed the conflict taken away:

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/detection-dark.svg">
  <img src="docs/assets/detection-light.svg" alt="Of 36 conflicts, a model asked without running tests found 35 with 3 false alarms, helix --ai found 32 with 2, and the older tests alone found 2.">
</picture>

One check of 16 changes cost about $0.003. Real code is harder than these cases: in earlier trials on real merges the engine missed all 12 known
conflicts we gave it (11 had the same cause; in none did all the changed files fit into one request). So treat `--ai` as a second pair of eyes, and your tests as the first.

Every experiment, including those that failed: [docs/RESULTS.md](docs/RESULTS.md).

## Limits

- **Early software.** Try it on a copy of your repository first.
- **"No clash found" is a good sign, not a proof.**
- **Running tests runs your repository's code.** On macOS it happens in a sandbox without network. On Linux that needs `bwrap` and has never
  been tried. Don't use it on code you don't trust: there has been no independent security review.
- **`--ai` sends source code to Anthropic.** Files that Git ignores and files that look like secrets are left out, but that is no guarantee.
  Without `--ai`, `clash` sends nothing anywhere.
- **Generated tests are Python only.** Your own tests can be Python, or JavaScript with a few lines of configuration.
- **If you only need safe merges,** a merge queue and good tests from every author do that well. In our trials the agent coordination did not
  beat one. `--ai` is for what those tests miss.

## Contributing

Issues and pull requests are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md).

---

<p align="center">Apache 2.0 · built for people who merge what their agents write</p>
