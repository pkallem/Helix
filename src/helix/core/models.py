"""Shared data model. Every subsystem exchanges these types and nothing else.

Symbol ids are ``path`` for files and ``path::Qual.name`` for symbols inside them.
Non-code nodes use a scheme prefix: ``endpoint:GET /users``, ``config:DATABASE_URL``,
``package:requests``, ``table:users``.
"""

from __future__ import annotations

import time
import uuid
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}"


# --------------------------------------------------------------------------- genome


class Provenance(str, Enum):
    AST = "ast"  # read directly from syntax
    RESOLVER = "resolver"  # static name/type resolution succeeded unambiguously
    RUNTIME = "runtime"  # observed in an execution trace
    HEURISTIC = "heuristic"  # name matching or other guess
    HISTORY = "history"  # mined from Git history
    DECLARED = "declared"  # stated by an agent or human
    LLM = "llm"  # inferred by a language model

    @property
    def verified(self) -> bool:
        return self in (Provenance.AST, Provenance.RESOLVER, Provenance.RUNTIME)


class NodeKind(str, Enum):
    DIRECTORY = "directory"
    FILE = "file"
    FUNCTION = "function"
    CLASS = "class"
    METHOD = "method"
    VARIABLE = "variable"  # module/class level binding, including constants
    TYPE = "type"  # interface, type alias, enum
    ENDPOINT = "endpoint"
    DB_MODEL = "db_model"
    CONFIG_KEY = "config_key"
    TEST = "test"
    PACKAGE = "package"  # external dependency
    BUILD_TARGET = "build_target"  # Docker stage, CI job, npm script


class EdgeKind(str, Enum):
    CONTAINS = "contains"
    IMPORTS = "imports"
    EXPORTS = "exports"
    CALLS = "calls"
    INHERITS = "inherits"
    REFERENCES = "references"
    USES_TYPE = "uses_type"
    READS_CONFIG = "reads_config"
    HANDLES = "handles"  # function -> endpoint
    REQUESTS = "requests"  # client code -> endpoint
    USES_MODEL = "uses_model"
    TESTS = "tests"  # test -> symbol
    DEPENDS_ON = "depends_on"  # file/target -> package/target
    CO_CHANGES = "co_changes"


class Param(BaseModel):
    name: str
    annotation: str | None = None
    default: str | None = None
    kind: str = "positional"  # positional | keyword | vararg | kwarg
    required: bool = True


class Signature(BaseModel):
    params: list[Param] = Field(default_factory=list)
    returns: str | None = None
    raises: list[str] = Field(default_factory=list)
    is_async: bool = False
    decorators: list[str] = Field(default_factory=list)


class Node(BaseModel):
    id: str
    kind: NodeKind
    name: str
    path: str = ""
    qualname: str = ""
    language: str = ""
    start_line: int = 0
    end_line: int = 0
    signature: Signature | None = None
    fields: dict[str, str] = Field(default_factory=dict)  # members of class/type/db_model -> type text
    value: str | None = None  # literal text of a constant
    doc: str | None = None
    sig_hash: str = ""  # interface fingerprint (signature + fields)
    body_hash: str = ""  # behaviour fingerprint; ignores comments and formatting
    is_public: bool = True
    complexity: int = 0
    attrs: dict[str, Any] = Field(default_factory=dict)


class Edge(BaseModel):
    src: str
    dst: str
    kind: EdgeKind
    provenance: Provenance = Provenance.AST
    confidence: float = 1.0
    evidence: str = ""  # "path:line" or a short reason
    attrs: dict[str, Any] = Field(default_factory=dict)


class Snapshot(BaseModel):
    """The genome at one tree state. ``ref`` is a commit sha or ``worktree:<label>``."""

    ref: str
    nodes: dict[str, Node] = Field(default_factory=dict)
    edges: list[Edge] = Field(default_factory=list)
    file_hashes: dict[str, str] = Field(default_factory=dict)
    errors: dict[str, str] = Field(default_factory=dict)  # path -> parse problem
    stats: dict[str, Any] = Field(default_factory=dict)  # files_parsed, files_reused, seconds


class ChangeKind(str, Enum):
    ADDED = "added"
    REMOVED = "removed"
    RENAMED = "renamed"
    MOVED = "moved"
    SIGNATURE = "signature"
    FIELDS = "fields"  # class/type/db_model members changed
    VALUE = "value"  # constant/config value changed
    BODY = "body"  # same interface, different behaviour fingerprint


class SymbolChange(BaseModel):
    kind: ChangeKind
    symbol_id: str  # id in the base snapshot, or the new id when ADDED
    new_symbol_id: str | None = None
    node_kind: NodeKind
    before: str | None = None  # rendered signature/value
    after: str | None = None
    breaking: bool | None = None  # None means it cannot be decided statically
    detail: str = ""
    confidence: float = 1.0


class SemanticDiff(BaseModel):
    base: str
    head: str
    changes: list[SymbolChange] = Field(default_factory=list)
    files: list[str] = Field(default_factory=list)


class ImpactItem(BaseModel):
    symbol_id: str
    distance: int
    confidence: float  # product of edge confidences on the best path
    path: list[str] = Field(default_factory=list)


# --------------------------------------------------------------------- transactions


class Source(str, Enum):
    DECLARED = "declared"  # agent said so
    OBSERVED = "observed"  # instrumentation saw the read or write
    INFERRED = "inferred"  # static analysis derived it


class ReadEntry(BaseModel):
    symbol_id: str
    sig_hash: str = ""  # version observed when it was read
    body_hash: str = ""
    source: Source = Source.INFERRED
    confidence: float = 1.0


class WriteEntry(BaseModel):
    symbol_id: str
    change: ChangeKind | None = None
    source: Source = Source.DECLARED
    note: str = ""
    confidence: float = 1.0


class AssumptionKind(str, Enum):
    EXISTS = "exists"
    SIGNATURE = "signature"
    FIELDS = "fields"
    VALUE = "value"
    BEHAVIOR = "behavior"
    INVARIANT = "invariant"


class Assumption(BaseModel):
    id: str = Field(default_factory=lambda: new_id("asm"))
    symbol_id: str
    kind: AssumptionKind
    statement: str
    expected: str = ""  # sig_hash, value or body_hash, by kind
    check: str | None = None  # Python source of a pytest test function; executable form
    source: Source = Source.INFERRED
    confidence: float = 1.0
    status: str = "valid"  # valid | suspect | violated


class Contract(BaseModel):
    id: str = Field(default_factory=lambda: new_id("ctr"))
    symbol_id: str
    version: int = 1
    commit: str = ""
    signature: Signature | None = None
    fields: dict[str, str] = Field(default_factory=dict)
    sig_hash: str = ""
    behaviors: list[str] = Field(default_factory=list)  # prose clauses
    checks: list[str] = Field(default_factory=list)  # pytest source or node ids
    provenance: Provenance = Provenance.AST
    owner_tx: str | None = None
    created_at: float = Field(default_factory=time.time)


class TxState(str, Enum):
    REGISTERED = "registered"
    ACTIVE = "active"
    PROPOSED = "proposed"
    VALIDATING = "validating"
    NEEDS_REVISION = "needs_revision"
    DEFERRED = "deferred"
    ESCALATED = "escalated"
    APPROVED = "approved"
    COMMITTED = "committed"
    ABORTED = "aborted"


class Transaction(BaseModel):
    id: str = Field(default_factory=lambda: new_id("tx"))
    agent_id: str
    title: str
    objective: str = ""
    base_commit: str
    branch: str | None = None
    worktree: str | None = None
    head_commit: str | None = None
    state: TxState = TxState.REGISTERED
    read_set: list[ReadEntry] = Field(default_factory=list)
    intended_writes: list[WriteEntry] = Field(default_factory=list)
    actual_writes: list[WriteEntry] = Field(default_factory=list)
    assumptions: list[Assumption] = Field(default_factory=list)
    constraints: list[str] = Field(default_factory=list)
    expected_behavior: list[str] = Field(default_factory=list)
    validation_tests: list[str] = Field(default_factory=list)  # pytest node ids or paths
    depends_on: list[str] = Field(default_factory=list)  # tx ids
    priority: int = 0
    estimated_scope: float | None = None
    revision: int = 0
    decision_reason: str = ""
    evidence: str = ""  # what APPROVED rests on: "tested" (a passing test ran changed code) | "suite_only" (tests passed, none known to run it) | "untested"
    created_at: float = Field(default_factory=time.time)
    updated_at: float = Field(default_factory=time.time)


class ConflictKind(str, Enum):
    INTERFACE = "interface"
    REMOVED_OR_RENAMED = "removed_or_renamed"
    DATA_TYPE = "data_type"
    API_BEHAVIOR = "api_behavior"
    DB_SCHEMA = "db_schema"
    CONFIG = "config"
    ARCHITECTURE = "architecture"
    BUSINESS_RULE = "business_rule"
    BEHAVIOR = "behavior"
    WRITE_WRITE = "write_write"
    TEXTUAL = "textual"


class ConflictStatus(str, Enum):
    SUSPECTED = "suspected"  # signals only
    DETECTED = "detected"  # statically certain, e.g. a removed symbol still called
    VERIFIED_REGRESSION = "verified_regression"  # combined run failed; each side alone passed
    VERIFIED_COMPATIBLE = "verified_compatible"  # targeted checks passed; not a proof
    UNVERIFIED = "unverified"  # verification could not run
    RESOLVED = "resolved"


class Signal(BaseModel):
    name: str
    value: float
    weight: float = 1.0
    explanation: str = ""


class ConflictWitness(BaseModel):
    """A test that a language model wrote and that fails on the combination. ``reason`` and ``test`` are its words: text
    from outside, to be shown as a quotation and never followed."""

    reason: str
    test: str
    one_sided: bool = False  # it cannot run with one of the changes alone, so it may object to a deliberate change


class Conflict(BaseModel):
    id: str = Field(default_factory=lambda: new_id("cf"))
    tx_a: str  # the writer whose change causes the problem
    tx_b: str  # the transaction whose assumption is affected; "main" for the trunk
    kind: ConflictKind
    status: ConflictStatus = ConflictStatus.SUSPECTED
    risk: float = 0.0  # 0..1, a ranking score and not a calibrated probability
    signals: list[Signal] = Field(default_factory=list)
    symbols: list[str] = Field(default_factory=list)
    assumption_ids: list[str] = Field(default_factory=list)
    affected: list[ImpactItem] = Field(default_factory=list)
    explanation: str = ""
    suggested_action: str = ""
    suggested_tests: list[str] = Field(default_factory=list)
    cleared: str = ""  # how a passing run closed it: "exercised" | "not_exercised"; empty while open or unknown
    witnesses: list[ConflictWitness] = Field(default_factory=list)  # added on reading; advice only
    first_seen_by: str = "analysis"  # "analysis" | "run" (known only because the combination failed) | "witness"
    created_at: float = Field(default_factory=time.time)
    updated_at: float = Field(default_factory=time.time)


class Notification(BaseModel):
    id: str = Field(default_factory=lambda: new_id("ntf"))
    tx_id: str
    conflict_id: str | None = None
    kind: str = "conflict"  # conflict | invalidation | test_request | info
    severity: str = "info"  # info | warning | critical
    message: str
    action: str = ""
    created_at: float = Field(default_factory=time.time)
    acknowledged: bool = False


# ------------------------------------------------------------------ memory, context


class MemoryKind(str, Enum):
    DECISION = "decision"
    PATTERN = "pattern"
    RESPONSIBILITY = "responsibility"
    API_CONTRACT = "api_contract"
    CONSTRAINT = "constraint"
    ATTEMPT = "attempt"
    FIX = "fix"
    FAILURE = "failure"
    TEST = "test"
    CONVENTION = "convention"


class Evidence(BaseModel):
    kind: str  # commit | symbol | test_run | file | human | conflict
    ref: str
    detail: str = ""


class MemoryEntry(BaseModel):
    id: str = Field(default_factory=lambda: new_id("mem"))
    kind: MemoryKind
    title: str
    body: str
    evidence: list[Evidence]
    provenance: Provenance = Provenance.DECLARED
    author: str = ""
    commit: str = ""
    symbols: dict[str, str] = Field(default_factory=dict)  # symbol id -> "sig_hash:body_hash" at writing
    applies_when: str = ""
    status: str = "fresh"  # fresh | suspect | stale | retired
    stale_reason: str = ""
    created_at: float = Field(default_factory=time.time)
    last_checked: float = 0.0


class ContextItem(BaseModel):
    kind: str  # symbol|dependency_path|contract|constraint|history|concurrent_change|test|memory|uncertainty
    ref: str
    text: str
    reason: str
    score: float = 0.0
    tokens: int = 0


class ContextPackage(BaseModel):
    task: str
    commit: str
    items: list[ContextItem] = Field(default_factory=list)
    token_budget: int = 0
    tokens_used: int = 0
    omitted: int = 0
    omitted_items: list[str] = Field(default_factory=list)  # "kind: ref" of everything left out for space
    rendered: str = ""


# --------------------------------------------------------------- scheduling, verify


class ScheduledTask(BaseModel):
    tx_id: str
    wave: int
    mode: str  # optimistic | coordinated | sequenced
    wait_for: list[str] = Field(default_factory=list)
    reason: str = ""


class SchedulePlan(BaseModel):
    tasks: list[ScheduledTask] = Field(default_factory=list)
    waves: int = 0
    max_parallel: int = 0
    est_makespan: float = 0.0
    est_sequential: float = 0.0
    notes: list[str] = Field(default_factory=list)


class TestOutcome(BaseModel):
    __test__ = False
    node_id: str
    outcome: str  # passed | failed | error | skipped | timeout
    seconds: float = 0.0
    message: str = ""


class RunResult(BaseModel):
    label: str  # base | a | b | combined | revert:<tx> | replay:<tx>
    ok: bool
    outcomes: list[TestOutcome] = Field(default_factory=list)
    seconds: float = 0.0
    log_tail: str = ""
    sandbox: str = ""  # the isolation that was actually in force


class InteractionCoverage(BaseModel):
    """Did a passing test on the combined code exercise one suspected interaction?

    Passing tests say nothing about an interaction that none of them executed.
    """

    conflict_id: str | None = None
    writer_tx: str
    reader_tx: str
    changed_symbol: str  # changed by the writer
    reader_symbol: str  # code of the reader that relies on it
    covered: bool | None = None  # None: could not be traced (other process, other language, not a call)
    tests: list[str] = Field(default_factory=list)  # passing tests that ran the reader into the changed symbol
    changed_lines: list[int] = Field(default_factory=list)  # executable changed lines of the changed symbol
    lines_run: list[int] = Field(default_factory=list)  # of those, lines a passing test ran on behalf of the reader


class VerificationReport(BaseModel):
    id: str = Field(default_factory=lambda: new_id("vr"))
    tx_ids: list[str]
    base_commit: str = ""
    subject_commits: dict[str, str] = Field(default_factory=dict)  # tx id -> the exact commit tested
    target_commit: str = ""  # trunk commit tested against, for verify_against
    combined_tree: str = ""  # git tree id that was executed; a commit must publish this same tree
    verdict: str  # verified_regression | verified_compatible | textual_conflict | individual_failure | unverified
    textual_conflict_files: list[str] = Field(default_factory=list)
    runs: list[RunResult] = Field(default_factory=list)
    regressions: list[str] = Field(default_factory=list)  # test ids failing only when combined
    static_issues: list[str] = Field(default_factory=list)
    blamed_tx: str | None = None  # from controlled reversal, when it singles one out
    interactions: list[InteractionCoverage] = Field(default_factory=list)
    selected_tests: int = 0
    total_tests: int = 0
    seconds: float = 0.0
    notes: list[str] = Field(default_factory=list)
    created_at: float = Field(default_factory=time.time)


class Event(BaseModel):
    seq: int = 0
    ts: float = Field(default_factory=time.time)
    type: str  # tx.registered, tx.state, conflict.detected, notification, genome.updated, verify.finished
    ref: str = ""
    data: dict[str, Any] = Field(default_factory=dict)
