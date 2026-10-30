# Module contracts

The types are in `src/helix/core/models.py`. This file fixes who owns what and the
signatures other modules rely on. Owners may add methods; changing one listed here means
updating this file and every caller.

Python 3.12 virtualenv at `.venv`. Run tests with `.venv/bin/python -m pytest tests/<area>`.

## Python modules

```python
# core/gitio.py        thin wrapper over the git CLI (no shell=True, argument lists only)
class Git:
    def __init__(self, root: str | Path): ...
    def run(self, *args: str, check=True, input: bytes | None = None, cwd=None) -> str
    def head(self) -> str                                   # sha
    def resolve(self, ref: str) -> str
    def merge_base(self, a: str, b: str) -> str
    def ls_tree(self, ref: str) -> dict[str, str]           # path -> blob sha
    def show(self, ref: str, path: str) -> bytes
    def read_blobs(self, shas: list[str]) -> dict[str, bytes]   # cat-file --batch
    def changed_files(self, a: str, b: str) -> list[tuple[str, str, str | None]]  # status, path, old_path
    def log(self, ref="HEAD", limit=None, first_parent=False) -> list[CommitInfo]
    def worktree_add(self, path, ref, branch=None) -> None
    def worktree_remove(self, path) -> None
    def apply_patch(self, patch: bytes, cwd, three_way=True) -> list[str]  # conflicted files
    def diff(self, a: str, b: str | None = None, cwd=None) -> bytes

# genome/engine.py
class GenomeEngine:
    def __init__(self, root, store: Store, analyzers=None, incremental_link=False): ...   # incremental linking: tested against full relinks, not proven
    # snapshots are shared between callers: treat them as read-only
    def snapshot(self, ref: str = "HEAD") -> Snapshot        # cached; per-blob parse cache makes it incremental
    def snapshot_worktree(self, path=None, label="work") -> Snapshot   # includes uncommitted edits
    def diff(self, base: Snapshot, head: Snapshot) -> SemanticDiff
    def impact(self, snap, symbol_ids: list[str], max_depth=4, min_confidence=0.2) -> list[ImpactItem]  # who depends on them
    def dependencies(self, snap, symbol_ids, max_depth=2) -> list[ImpactItem]                          # what they depend on
    def tests_for(self, snap, symbol_ids) -> list[str]       # pytest node ids / test file paths
    def search(self, snap, query: str, limit=20) -> list[Node]
    def source(self, ref_or_path_or_snapshot, node: Node) -> str
    def ingest_trace(self, snap, trace: list[tuple[str, str]]) -> Snapshot   # observed caller/callee -> RUNTIME edges
# genome/graph.py     to_networkx(snap) -> nx.MultiDiGraph
# genome/analyzers/base.py  Analyzer protocol + registry keyed by extension; python.py, typescript.py (also js), config.py

# history/machine.py
class TimeMachine:
    def __init__(self, root, store, engine: GenomeEngine): ...
    def timeline(self, limit=200) -> list[dict]              # per commit: sha, ts, author, subject, change counts, breaking, node/edge totals, coupling, complexity
    def evolution(self, base: str, head: str) -> SemanticDiff
    def track(self, symbol_id: str, ref="HEAD") -> list[dict]   # lineage across renames and moves
    def co_change(self, min_support=3, limit_commits=1000) -> list[Edge]     # CO_CHANGES, provenance HISTORY
    def drift(self, rules: ArchitectureRules | None = None, limit=50) -> dict   # boundary violations and coupling over time
    def hotspots(self, limit=20) -> list[dict]               # churn x complexity
    def suspects(self, test_or_symbol: str, good: str, bad: str) -> list[dict]  # ranked regression-inducing commits
# history/architecture.py  ArchitectureRules.load(root) from .helix.yml; check(snap) -> list[Violation]

# memory/store.py
class MemoryBank:
    def __init__(self, store, engine): ...
    def add(self, entry: MemoryEntry) -> MemoryEntry         # raises ValueError without evidence
    def refresh(self, snap: Snapshot) -> list[MemoryEntry]   # re-evaluates staleness, returns changed entries
    def query(self, text="", symbols=None, include_stale=False, limit=20) -> list[MemoryEntry]
    def retire(self, id: str, reason: str) -> None
    def evaluate(self, entry, snap) -> MemoryEntry           # read-only staleness check
    def reaffirm(self, id, snap, evidence) -> MemoryEntry
    # query reports status as of the last refresh, so the manager refreshes after each commit

# context/engine.py
class ContextEngine:
    def __init__(self, store, engine, memory, machine=None): ...
    def build(self, task: str, ref="HEAD", seeds: list[str] | None = None, token_budget=6000,
              tx_id: str | None = None) -> ContextPackage

# transactions/manager.py
class TransactionManager:
    def __init__(self, root, store, engine, detector, verifier=None, memory=None): ...
    def register(self, agent_id, title, objective="", base="HEAD", intended_writes=None, reads=None,
                 assumptions=None, validation_tests=None, depends_on=None, priority=0,
                 create_worktree=True) -> Transaction
    def declare(self, tx_id, reads=None, writes=None, assumptions=None, constraints=None,
                expected_behavior=None) -> Transaction      # triggers detection
    def observe(self, tx_id) -> Transaction                  # re-reads the worktree, updates actual writes/reads
    def propose(self, tx_id, verify=True) -> Transaction     # detect -> verify -> decide
    def commit(self, tx_id, target_branch=None) -> Transaction   # integrates an APPROVED tx, then revalidates the others
    def abort(self, tx_id, reason="") -> Transaction
    def rebase(self, tx_id) -> Transaction                   # adopt the latest trunk, refresh assumptions
    def list(self, active_only=False) -> list[Transaction]
    def get(self, tx_id) -> Transaction
    def notifications(self, tx_id, unacknowledged_only=True) -> list[Notification]
    def acknowledge(self, notification_id) -> None
    def conflicts(self, tx_id=None) -> list[Conflict]
    def reopen(self, tx_id, reason) -> Transaction           # a person releases an escalated transaction
    def record_reads(self, tx_id, ids) -> Transaction        # OBSERVED reads reported by instrumentation; nothing calls it automatically
    def trace(self, tx_id, tests) -> Transaction             # OBSERVED reads from a traced test run
    # commit may return a transaction that is NOT committed (it revalidates first): callers check `state`
    # observe and propose withdraw an approval when the content differs from the approved checkpoint
# transactions/contracts.py  ContractRegistry(store, engine): publish, history, current, compare(old, new) -> list[str]

# conflict/detector.py
class ConflictDetector:
    def __init__(self, engine, store, machine=None, config: DetectorConfig | None = None): ...
    def detect(self, a: Transaction, b: Transaction, snaps: dict[str, Snapshot]) -> list[Conflict]
    def detect_against_trunk(self, tx, old: Snapshot, new: Snapshot) -> list[Conflict]
# DetectorConfig has a boolean for each signal, so ablations are configuration and not forks
# conflict/ranking.py   RuleRanker, and an optional LearnedRanker kept only if it measurably helps

# scheduler/planner.py
class Scheduler:
    def __init__(self, detector, engine): ...
    def plan(self, txs: list[Transaction], max_parallel=4, policy="adaptive") -> SchedulePlan
    # policy: optimistic | adaptive | sequential

# verify/engine.py
class Verifier:
    def __init__(self, root, store, engine, config: VerifyConfig | None = None): ...
    def verify_pair(self, a: Transaction, b: Transaction, extra_checks: list[str] | None = None) -> VerificationReport
    def verify_against(self, tx, target: str = "HEAD", head: str | None = None) -> VerificationReport
    # head: test exactly this commit and never the live worktree. The manager always passes its checkpoint.
    # verify_pair takes heads: dict[tx_id, sha] | None for the same reason.
    # Reports carry subject_commits, target_commit and combined_tree (the git tree id that ran).
    def run_tests(self, cwd, tests: list[str] | None, label: str, extra_checks=None) -> RunResult
    def trace(self, cwd, tests: list[str]) -> list[tuple[str, str]]   # observed caller/callee symbol ids
# verify/sandbox.py   Sandbox.select(): macOS sandbox-exec -> Linux bwrap (never run yet). A mode is accepted only
#                     after an escape probe fails inside it. If none is, nothing runs (IsolationUnavailable) unless the
#                     user agrees: HELIX_ALLOW_UNSANDBOXED=1 or VerifyConfig(allow_unsandboxed=True), never
#                     .helix.yml. Such a run is labelled NOT ISOLATED. Docker is not implemented. Every run reports the isolation that was in force.
# verify.merge_commits(root, ours, theirs)   the only merge function: it ignores user merge drivers, so the tree
#                     that was tested and the tree that is published have the same id.
# RunResult.ok is true only if something ran and nothing failed.

# workspace.py
class Workspace:          # wires everything together; the only thing interfaces import
    def __init__(self, root: str | Path, config: WorkspaceConfig | None = None): ...   # ablations: WorkspaceConfig.ablate("semantic_graph" | "contracts" | "context_invalidation" | "selective_verification")
    # attributes: git store engine machine memory context detector verifier manager scheduler contracts
```

## REST (`server/app.py`, `create_app(root) -> FastAPI`, prefix `/api`)

| Method and path | Body or query | Returns |
|---|---|---|
| GET /health | | `{ok, version, root, head}` |
| GET /repo | | head, branch, counts by node/edge kind, languages, parse errors |
| GET /graph | `ref, level=file\|symbol, focus, depth, limit` | `{nodes:[Node], edges:[Edge], truncated}` |
| GET /symbols | `q, ref, limit` | `[Node]` |
| GET /symbol | `id, ref` | `{node, source, dependents, dependencies, tests, contract, history}` |
| GET /impact | `id` (repeatable), `ref, depth` | `[ImpactItem]` |
| GET /diff | `base, head` | SemanticDiff |
| GET /dependencies | `id` (repeatable), `ref, depth` | `[ImpactItem]` |
| GET /track, /suspects | `id`; `target, good, bad`; `budget_s` | rows |
| POST /transactions/{id}/reopen | `{reason}` | Transaction; records a human decision, so it is not offered over MCP |
| GET /timeline | `limit` | timeline rows |
| GET /hotspots, /drift, /cochange | `limit` | rows |
| GET/POST /transactions | register body | Transaction(s) |
| GET /transactions/{id} | | `{transaction, conflicts, notifications, reports}` |
| POST /transactions/{id}/declare, /observe, /propose, /commit, /abort, /rebase | | Transaction |
| POST /transactions/{id}/commit | | Transaction plus `committed` and `message`; a commit can be sent back |
| GET /conflicts, /conflicts/{id} | `tx` | Conflict(s) |
| GET /notifications | `tx` | list |
| POST /notifications/{id}/ack | | `{status: acknowledged or already_resolved}`; unread notices can be rewritten or withdrawn |
| GET /contracts | `symbol` | list |
| GET/POST /memory, POST /memory/{id}/retire | | |
| POST /context | `{task, seeds, token_budget, tx_id}` | ContextPackage |
| POST /schedule | `{tx_ids?, max_parallel, policy}` | SchedulePlan |
| POST /schedule/adopt | SchedulePlan | makes the order binding for notices; /schedule alone changes nothing; not offered over MCP |
| POST /verify | `{tx_ids:[1 or 2]}` | VerificationReport |
| GET /reports | | list |
| GET /events | `after`; `/events/stream` is SSE | Events |
| GET /benchmark | | contents of `benchmark/results/summary.json`, or `{available:false}` |

JSON field names are the pydantic names. Errors are `{detail}`. The server binds to 127.0.0.1,
checks the Host header and refuses cross-origin writes, because a page in the user's browser
can reach localhost. The built UI in `ui/dist` is served at `/`.

## Test policy

`VerifyConfig.policy`: `auto` (default) runs the full suite when its recorded or measured time is under
`full_suite_seconds` (60) and selects otherwise; `selective`; `full`. Selection joins recorded coverage, static
links, declared tests and new or changed tests. Each report carries a `basis:` note. A pass that rests on static
links alone gives `unverified`. `Verifier.record_coverage(ref, timeout)` fills the map for slow suites. Coverage and
interaction tracing need Python 3.12 or later in the tested interpreter.

## Interaction coverage

`conflict.coverage.clears(rule, conflict, report) -> bool` is the only place that decides whether a compatible run
clears a suspicion. `ManagerConfig.clearing_rule` names the rule: `always`, `changed_lines`, `pair`,
`lines_under_reader`, `exposure` or `never`. **The default is `always`**, kept by
the criterion written before the study's full numbers were seen (`benchmark/README.md`, 2026-12-26). It clears true
conflicts that the tests miss, so a cleared suspicion that no test exercised must be shown as such: "cleared, not
exercised", never as tested. `pair` and `lines_under_reader` remain as stricter options. An unknown rule, or evidence that a
rule needs and does not have, means "not cleared". The manager and `ci check` both call this function.
Pairs whose reader or changed symbol is in a test file (`genome.linker.is_test_path`) are left out. The conflict is
cleared only if at least one pair remains and the rule holds for **every** remaining pair. A pair that the run could
not judge keeps the conflict open. `always` and `never` do not look at pairs. `clearing(...)` returns the same decision
with its reason. `changed_lines` and `exposure` never clear in the product today: their evidence is not recorded.

`verify_pair` and `verify_against` accept `interactions: list[InteractionCoverage] | None`, the suspected pairs.
A separate traced run fills in `covered`, `tests`, `changed_lines` and `lines_run`. Verdicts never depend on tracing.
The outcomes are exercised, open and undecided. "Exercised" never means compatible: on development data, passing
tests often ran both sides of a real conflict without triggering the changed behaviour.

Test requests are designed but not built, and the study gave no reason to build them now (draft:
`docs/reviews/test-request-draft.py.txt`). `ManagerConfig.test_requests` turns requests on or off. The
ablation name `"interaction_coverage"` sets the rule to `always` and turns requests off.

## Commit integrity

`commit` publishes only a tree whose id equals `combined_tree` of the report that approved it; otherwise it
revalidates. An approval with an `unverified` verdict sets `Transaction.evidence = "untested"`, and every
interface must show that. `require_tests: true` in `.helix.yml` refuses such approvals.

## What an approval and a landing rest on

`Transaction.evidence`: `tested` (a passing test ran changed code), `suite_only` (tests passed, but none is known to run
any changed code), `untested`. With `require_tests`, an approval is refused if changed code is known to be unexercised.
A suspicion that is cleared without being exercised reads "cleared, not exercised".

- `register` starts from the trunk head, or refuses a base that is not on the trunk. `commit` to another branch can be
  refused, because that branch must already contain the base.
- Landing uses a journal and Git's own locks; the ref swap is the single commit point (invariants in
  `transactions/carry.py`). The next call after a crash finishes or undoes the landing and says so.
- `abort` keeps a backup ref. `reopen` drops prerequisites that will not come. `waiting_for(tx_id)` names the open
  transactions behind a decision. `digest(tx_id, sync=True)` is the short text for lean clients.
- `Validation.conflicts` replaces `conflicted`. Directories: `.helix-state/publish`, `kept`, `trash` (7 days).
- Refused with a reason: sparse checkouts, submodule changes, assume-unchanged or skip-worktree files, disks without
  hard links, and a checkout on another disk than `.helix-state`.

`Conflict.cleared` (`exercised`, `not_exercised` or empty) and `Conflict.first_seen_by` (`analysis`, `run`, `witness`)
are set by the manager. Clients read these fields; they never derive them from ids or wording.

`Conflict.witnesses` holds the generated tests that fail on this pair (`reason`, `test`, `one_sided`). They are added when
conflicts are read and are not stored with them. Reason and test are a model's words: clients show them as quoted text.

`GET /api/schedule/adopted` returns `{"orders": [{"tx_id", "wait_for": [...], "adopted_at"}]}`, one entry per active
transaction with a stored order. Adopting emits the event `schedule.adopted`.

## History limits and configuration

`timeline`, `track`, `drift` and `suspects` take `budget_s`. The server passes a small value, because first-time
analysis is slow; repeat calls continue from the cache. Callers must show `truncated`, and rows with
`analyzed: false` were not examined, which is different from finding nothing. `track` ends a shortened lineage
with a `history_truncated` row, and returns `[]` only for a name that never existed. A row with `boundary: true` is
the edge of a shallow clone: its origin is unknown and running again will not help. `context.build` treats the token
budget as a hard limit and refuses budgets below 40. `co_change` relates files, in both directions with separate confidences.

```yaml
# .helix.yml
architecture:
  layers:
    - {name: api, paths: ["api/**"], may_depend_on: [core]}
require_tests: false
verify:            # read from the base commit; cannot weaken isolation or limits
  command: [npx, vitest, run, --reporter=junit, "--outputFile={junit}", "{tests}"]
  build: [npm, run, build]
  python_path: [src]
```

## Standing rules

- Nothing is presented as fact unless it was computed. Label inferences with provenance and confidence.
- "verified_compatible" means the selected checks passed. It is never described as proof.
- Repository content is untrusted: never `shell=True`, never import it into our process, never
  pass our environment (keys in particular) into a sandbox. Validate refs and paths; no ref may start with `-`.
- No stubs, no TODO capabilities, no fabricated numbers. Leave it out and say so instead.
