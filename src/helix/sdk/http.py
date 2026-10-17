"""HTTP client with the same methods as LocalClient."""

from __future__ import annotations

import json
from typing import Any, Callable, Iterator, TypeVar
from urllib.parse import quote

import httpx
from pydantic import BaseModel, TypeAdapter

from ..core.models import (
    Conflict,
    ContextPackage,
    Contract,
    Edge,
    Event,
    ImpactItem,
    MemoryEntry,
    Node,
    Notification,
    SchedulePlan,
    SemanticDiff,
    Transaction,
    VerificationReport,
)
from .errors import HelixError
from .views import AckResult, AdoptedSchedule, CommitResult, GraphView, Health, RepoInfo, SymbolDetail, TransactionDetail

T = TypeVar("T")
HISTORY_BUDGET = 5.0  # as in sdk.local; the server allows at most 60
DEFAULT_URL = "http://127.0.0.1:7461"


def _plain(v: Any) -> Any:
    if isinstance(v, BaseModel):
        return v.model_dump(mode="json")
    if isinstance(v, list):
        return [_plain(x) for x in v]
    return v


class HttpClient:
    def __init__(self, url: str = DEFAULT_URL, timeout: float = 60, verify_timeout: float = 1800,
                 http: httpx.Client | None = None):
        # trust_env=False: a proxy variable must not capture loopback traffic
        self._http = http or httpx.Client(base_url=url, timeout=timeout, trust_env=False)
        self._slow = verify_timeout

    def close(self) -> None:
        self._http.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def _call(self, type_: type[T] | Any, method: str, path: str, params: dict | None = None,
              body: Any = None, slow: bool = False) -> T:
        kw: dict[str, Any] = {"timeout": self._slow} if slow else {}
        if body is not None:
            kw["json"] = _plain(body) if not isinstance(body, dict) else {k: _plain(v) for k, v in body.items()}
        params = {k: v for k, v in (params or {}).items() if v is not None}
        try:
            r = self._http.request(method, "/api" + path, params=params, **kw)
        except httpx.HTTPError as e:
            raise HelixError(f"cannot reach Helix: {e or type(e).__name__}", 503) from e
        if r.status_code >= 400:
            try:
                detail = r.json()["detail"]
            except (ValueError, KeyError, TypeError):
                detail = r.text[:500]
            raise HelixError(detail if isinstance(detail, str) else json.dumps(detail), r.status_code)
        return TypeAdapter(type_).validate_json(r.content)

    # --------------------------------------------------------------- repository

    def health(self) -> Health:
        return self._call(Health, "GET", "/health")

    def repo(self) -> RepoInfo:
        return self._call(RepoInfo, "GET", "/repo")

    def graph(self, ref: str = "HEAD", level: str = "file", focus: str | None = None, depth: int = 1,
              limit: int = 500) -> GraphView:
        return self._call(GraphView, "GET", "/graph",
                          dict(ref=ref, level=level, focus=focus, depth=depth, limit=limit))

    def symbols(self, q: str = "", ref: str = "HEAD", limit: int = 20) -> list[Node]:
        return self._call(list[Node], "GET", "/symbols", dict(q=q, ref=ref, limit=limit))

    def symbol(self, id: str, ref: str = "HEAD") -> SymbolDetail:
        return self._call(SymbolDetail, "GET", "/symbol", dict(id=id, ref=ref))

    def impact(self, ids: list[str], ref: str = "HEAD", depth: int = 4) -> list[ImpactItem]:
        return self._call(list[ImpactItem], "GET", "/impact", dict(id=ids, ref=ref, depth=depth))

    def dependencies(self, ids: list[str], ref: str = "HEAD", depth: int = 2) -> list[ImpactItem]:
        return self._call(list[ImpactItem], "GET", "/dependencies", dict(id=ids, ref=ref, depth=depth))

    def diff(self, base: str, head: str = "HEAD") -> SemanticDiff:
        return self._call(SemanticDiff, "GET", "/diff", dict(base=base, head=head))

    def timeline(self, limit: int = 200, budget_s: float = HISTORY_BUDGET) -> list[dict[str, Any]]:
        return self._call(list[dict[str, Any]], "GET", "/timeline", dict(limit=limit, budget_s=budget_s), slow=True)

    def track(self, id: str, ref: str = "HEAD", budget_s: float = HISTORY_BUDGET) -> list[dict[str, Any]]:
        return self._call(list[dict[str, Any]], "GET", "/track", dict(id=id, ref=ref, budget_s=budget_s), slow=True)

    def suspects(self, target: str, good: str, bad: str = "HEAD", budget_s: float = HISTORY_BUDGET
                 ) -> list[dict[str, Any]]:
        return self._call(list[dict[str, Any]], "GET", "/suspects",
                          dict(target=target, good=good, bad=bad, budget_s=budget_s), slow=True)

    def hotspots(self, limit: int = 20) -> list[dict[str, Any]]:
        return self._call(list[dict[str, Any]], "GET", "/hotspots", dict(limit=limit))

    def drift(self, limit: int = 50, budget_s: float = HISTORY_BUDGET) -> dict[str, Any]:
        return self._call(dict[str, Any], "GET", "/drift", dict(limit=limit, budget_s=budget_s), slow=True)

    def cochange(self, limit: int = 100) -> list[Edge]:
        return self._call(list[Edge], "GET", "/cochange", dict(limit=limit))

    # ------------------------------------------------------------- transactions

    def transactions(self, active_only: bool = False) -> list[Transaction]:
        return self._call(list[Transaction], "GET", "/transactions", dict(active_only=active_only))

    def transaction(self, tx_id: str) -> TransactionDetail:
        return self._call(TransactionDetail, "GET", f"/transactions/{_seg(tx_id)}")

    def waiting_for(self, tx_id: str) -> list[str]:
        return self._call(list[str], "GET", f"/transactions/{_seg(tx_id)}/waiting_for")

    def register(self, agent_id: str, title: str, objective: str = "", base: str = "HEAD",
                 intended_writes: list | None = None, reads: list | None = None,
                 assumptions: list | None = None, validation_tests: list[str] | None = None,
                 depends_on: list[str] | None = None, priority: int = 0,
                 create_worktree: bool = True) -> Transaction:
        return self._call(Transaction, "POST", "/transactions", body=dict(
            agent_id=agent_id, title=title, objective=objective, base=base, intended_writes=intended_writes,
            reads=reads, assumptions=assumptions, validation_tests=validation_tests, depends_on=depends_on,
            priority=priority, create_worktree=create_worktree))

    def _act(self, tx_id: str, action: str, slow: bool = False, type_: type[Transaction] = Transaction,
             **body) -> Any:
        return self._call(type_, "POST", f"/transactions/{_seg(tx_id)}/{action}", body=body, slow=slow)

    def declare(self, tx_id: str, reads: list | None = None, writes: list | None = None,
                assumptions: list | None = None, constraints: list[str] | None = None,
                expected_behavior: list[str] | None = None) -> Transaction:
        return self._act(tx_id, "declare", reads=reads, writes=writes, assumptions=assumptions,
                         constraints=constraints, expected_behavior=expected_behavior)

    def observe(self, tx_id: str, head: str | None = None) -> Transaction:
        return self._act(tx_id, "observe", head=head)

    def propose(self, tx_id: str, verify: bool = True) -> Transaction:
        return self._act(tx_id, "propose", slow=True, verify=verify)

    def commit(self, tx_id: str, target_branch: str | None = None) -> CommitResult:
        return self._act(tx_id, "commit", slow=True, type_=CommitResult, target_branch=target_branch)

    def abort(self, tx_id: str, reason: str = "") -> Transaction:
        return self._act(tx_id, "abort", reason=reason)

    def rebase(self, tx_id: str) -> Transaction:
        return self._act(tx_id, "rebase", slow=True)

    def reopen(self, tx_id: str, reason: str) -> Transaction:
        return self._act(tx_id, "reopen", reason=reason)

    # ---------------------------------------------------- conflicts, coordination

    def conflicts(self, tx: str | None = None) -> list[Conflict]:
        return self._call(list[Conflict], "GET", "/conflicts", dict(tx=tx))

    def conflict(self, id: str) -> Conflict:
        return self._call(Conflict, "GET", f"/conflicts/{_seg(id)}")

    def notifications(self, tx: str | None = None, unacknowledged_only: bool = True) -> list[Notification]:
        return self._call(list[Notification], "GET", "/notifications",
                          dict(tx=tx, unacknowledged_only=unacknowledged_only))

    def acknowledge(self, notification_id: str) -> AckResult:
        return self._call(AckResult, "POST", f"/notifications/{_seg(notification_id)}/ack")

    def contracts(self, symbol: str | None = None) -> list[Contract]:
        return self._call(list[Contract], "GET", "/contracts", dict(symbol=symbol))

    def memory(self, q: str = "", symbols: list[str] | None = None, include_stale: bool = False,
               limit: int = 20) -> list[MemoryEntry]:
        return self._call(list[MemoryEntry], "GET", "/memory",
                          dict(q=q, symbols=symbols, include_stale=include_stale, limit=limit))

    def add_memory(self, entry: MemoryEntry | dict[str, Any]) -> MemoryEntry:
        return self._call(MemoryEntry, "POST", "/memory", body=entry)

    def retire_memory(self, id: str, reason: str) -> None:
        self._call(Any, "POST", f"/memory/{_seg(id)}/retire", body=dict(reason=reason))

    def context(self, task: str, ref: str = "HEAD", seeds: list[str] | None = None,
                token_budget: int = 6000, tx_id: str | None = None) -> ContextPackage:
        return self._call(ContextPackage, "POST", "/context",
                          body=dict(task=task, ref=ref, seeds=seeds, token_budget=token_budget, tx_id=tx_id))

    def lookup(self, what: str, tx_id: str | None = None, limit: int | None = None) -> str:
        return self._call(str, "GET", "/lookup", dict(what=what, tx_id=tx_id, limit=limit))

    def digest(self, tx_id: str, sync: bool = True) -> str:
        return self._act(tx_id, "digest", slow=True, type_=str, sync=sync)

    def schedule(self, tx_ids: list[str] | None = None, max_parallel: int = 4,
                 policy: str = "adaptive") -> SchedulePlan:
        return self._call(SchedulePlan, "POST", "/schedule",
                          body=dict(tx_ids=tx_ids, max_parallel=max_parallel, policy=policy))

    def adopted_schedule(self) -> AdoptedSchedule:
        return self._call(AdoptedSchedule, "GET", "/schedule/adopted")

    def adopt_schedule(self, plan: SchedulePlan | dict[str, Any]) -> SchedulePlan:
        return self._call(SchedulePlan, "POST", "/schedule/adopt", body=plan)

    def verify(self, tx_ids: list[str]) -> VerificationReport:
        return self._call(VerificationReport, "POST", "/verify", body=dict(tx_ids=tx_ids), slow=True)

    def reports(self) -> list[VerificationReport]:
        return self._call(list[VerificationReport], "GET", "/reports")

    # ------------------------------------------------------------------- events

    def events(self, after: int = 0, limit: int = 500) -> list[Event]:
        return self._call(list[Event], "GET", "/events", dict(after=after, limit=limit))

    def stream(self, after: int = 0, poll: float = 0.5, stop: Callable[[], bool] | None = None
               ) -> Iterator[Event]:
        """Follow the server's event stream, reconnecting from the last event seen.

        ``poll`` is the reconnect delay. ``stop`` is checked at least every 15 s, on each keep-alive.
        """
        import time

        while not (stop and stop()):
            try:
                with self._http.stream("GET", "/api/events/stream", params={"after": after}, timeout=40) as r:
                    if r.status_code >= 400:
                        r.read()
                        raise HelixError(r.text[:500], r.status_code)
                    for line in r.iter_lines():
                        if stop and stop():
                            return
                        if line.startswith("id:"):  # also sent on connect, so -1 becomes a real position
                            after = int(line[3:])
                        elif line.startswith("data:"):
                            ev = Event.model_validate_json(line[5:])
                            yield ev
            except httpx.TransportError:
                pass
            time.sleep(poll)

    def benchmark(self) -> dict[str, Any]:
        return self._call(dict[str, Any], "GET", "/benchmark")


def _seg(value: str) -> str:
    return quote(value, safe="")
