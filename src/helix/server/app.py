"""Local HTTP API and UI host. Every route is a thin call into LocalClient."""

from __future__ import annotations

import asyncio
import logging
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import FastAPI, Header, Query, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, StreamingResponse

from .. import __version__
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
from ..sdk.errors import HelixError
from ..sdk.local import HISTORY_BUDGET, LocalClient
from ..sdk.views import (
    AckResult,
    AdoptedSchedule,
    CommitBody,
    CommitResult,
    ContextBody,
    DeclareBody,
    DigestBody,
    GraphView,
    Health,
    ObserveBody,
    ProposeBody,
    ReasonBody,
    RegisterBody,
    RepoInfo,
    ScheduleBody,
    SymbolDetail,
    TransactionDetail,
    VerifyBody,
)
from .guard import Guard

log = logging.getLogger("helix.server")
DEFAULT_PORT = 7461
HEAVY_WORKERS, HEAVY_QUEUE = 2, 16
KEEPALIVE = 15.0

Limit = Annotated[int, Query(ge=1, le=5000)]
Budget = Annotated[float, Query(gt=0, le=60, description="Seconds of new analysis; repeat to continue")]
Depth = Annotated[int, Query(ge=1, le=10)]
Ids = Annotated[list[str], Query(alias="id", min_length=1, max_length=200)]


def find_ui() -> Path | None:
    here = Path(__file__).resolve()
    candidates = [os.environ.get("HELIX_UI_DIST"), here.parent / "static", here.parents[3] / "ui" / "dist"]
    return next((Path(c).resolve() for c in candidates if c and (Path(c) / "index.html").is_file()), None)


class HeavyWork:
    """Runs test suites and integrations away from both the event loop and the request thread pool,
    so a slow verification cannot starve ordinary reads."""

    def __init__(self):
        self._pool = ThreadPoolExecutor(HEAVY_WORKERS, thread_name_prefix="rg-heavy")
        self._slots = threading.BoundedSemaphore(HEAVY_WORKERS + HEAVY_QUEUE)

    async def run(self, fn, *args, **kw):
        if not self._slots.acquire(blocking=False):
            raise HelixError("too many verifications are queued; retry later", 429)
        try:
            fut = self._pool.submit(fn, *args, **kw)
        except BaseException:
            self._slots.release()
            raise
        # Released when the work ends, not when the client goes away.
        fut.add_done_callback(lambda _: self._slots.release())
        return await asyncio.wrap_future(fut)

    def close(self):
        self._pool.shutdown(wait=False, cancel_futures=True)


def create_app(root: str | Path | None = None, *, client: LocalClient | None = None,
               ui_dir: str | Path | None = None, max_body: int = 1_000_000,
               allowed_origins: tuple[str, ...] = (), poll: float = 0.4) -> FastAPI:
    """``allowed_origins`` exists for a UI dev server on another port, e.g. http://localhost:5173."""
    rg = client or LocalClient(root)
    heavy = HeavyWork()
    closing = threading.Event()

    @asynccontextmanager
    async def lifespan(_app):
        yield
        closing.set()
        heavy.close()

    app = FastAPI(title="Helix", version=__version__, docs_url=None, redoc_url=None,
                  openapi_url="/api/openapi.json", lifespan=lifespan)
    app.state.client, app.state.closing = rg, closing
    app.add_middleware(Guard, max_body=max_body, allowed_origins=allowed_origins)

    @app.exception_handler(HelixError)
    async def _refused(_req, exc: HelixError):
        return JSONResponse({"detail": exc.detail}, exc.status)

    @app.exception_handler(Exception)
    async def _crashed(_req, exc: Exception):
        log.error("unhandled error", exc_info=exc)
        return JSONResponse({"detail": f"internal error ({type(exc).__name__}); see the server log"}, 500)

    # Plain `def` routes run in Starlette's thread pool, so analysis never blocks the event loop.

    @app.get("/api/health")
    def health() -> Health:
        return rg.health()

    @app.get("/api/repo")
    def repo() -> RepoInfo:
        return rg.repo()

    @app.get("/api/graph")
    def graph(ref: str = "HEAD", level: Literal["file", "symbol"] = "file", focus: str | None = None,
              depth: Depth = 1, limit: Limit = 500) -> GraphView:
        return rg.graph(ref, level, focus, depth, limit)

    @app.get("/api/symbols")
    def symbols(q: str = "", ref: str = "HEAD", limit: Limit = 20) -> list[Node]:
        return rg.symbols(q, ref, limit)

    @app.get("/api/symbol")
    def symbol(id: str, ref: str = "HEAD") -> SymbolDetail:
        return rg.symbol(id, ref)

    @app.get("/api/impact")
    def impact(ids: Ids, ref: str = "HEAD", depth: Depth = 4) -> list[ImpactItem]:
        return rg.impact(ids, ref, depth)

    @app.get("/api/dependencies")
    def dependencies(ids: Ids, ref: str = "HEAD", depth: Depth = 2) -> list[ImpactItem]:
        return rg.dependencies(ids, ref, depth)

    @app.get("/api/diff")
    def diff(base: str, head: str = "HEAD") -> SemanticDiff:
        return rg.diff(base, head)

    @app.get("/api/timeline")
    def timeline(limit: Limit = 200, budget_s: Budget = HISTORY_BUDGET) -> list[dict[str, Any]]:
        return rg.timeline(limit, budget_s)

    @app.get("/api/track")
    def track(id: str, ref: str = "HEAD", budget_s: Budget = HISTORY_BUDGET) -> list[dict[str, Any]]:
        return rg.track(id, ref, budget_s)

    @app.get("/api/suspects")
    def suspects(target: str, good: str, bad: str = "HEAD", budget_s: Budget = HISTORY_BUDGET
                 ) -> list[dict[str, Any]]:
        return rg.suspects(target, good, bad, budget_s)

    @app.get("/api/hotspots")
    def hotspots(limit: Limit = 20) -> list[dict[str, Any]]:
        return rg.hotspots(limit)

    @app.get("/api/drift")
    def drift(limit: Limit = 50, budget_s: Budget = HISTORY_BUDGET) -> dict[str, Any]:
        return rg.drift(limit, budget_s)

    @app.get("/api/cochange")
    def cochange(limit: Limit = 100) -> list[Edge]:
        return rg.cochange(limit)

    @app.get("/api/transactions")
    def transactions(active_only: bool = False) -> list[Transaction]:
        return rg.transactions(active_only)

    @app.post("/api/transactions", status_code=201)
    def register(body: RegisterBody) -> Transaction:
        return rg.register(**dict(body))

    @app.get("/api/transactions/{tx_id}")
    def transaction(tx_id: str) -> TransactionDetail:
        return rg.transaction(tx_id)

    @app.get("/api/transactions/{tx_id}/waiting_for")
    def waiting_for(tx_id: str) -> list[str]:
        return rg.waiting_for(tx_id)

    @app.post("/api/transactions/{tx_id}/declare")
    def declare(tx_id: str, body: DeclareBody) -> Transaction:
        return rg.declare(tx_id, **dict(body))

    @app.post("/api/transactions/{tx_id}/observe")
    def observe(tx_id: str, body: ObserveBody | None = None) -> Transaction:
        return rg.observe(tx_id, (body or ObserveBody()).head)

    @app.post("/api/transactions/{tx_id}/propose")
    async def propose(tx_id: str, body: ProposeBody | None = None) -> Transaction:
        return await heavy.run(rg.propose, tx_id, (body or ProposeBody()).verify)

    @app.post("/api/transactions/{tx_id}/commit")
    async def commit(tx_id: str, body: CommitBody | None = None) -> CommitResult:
        return await heavy.run(rg.commit, tx_id, (body or CommitBody()).target_branch)

    @app.post("/api/transactions/{tx_id}/abort")
    def abort(tx_id: str, body: ReasonBody | None = None) -> Transaction:
        return rg.abort(tx_id, (body or ReasonBody()).reason)

    @app.post("/api/transactions/{tx_id}/rebase")
    async def rebase(tx_id: str) -> Transaction:
        return await heavy.run(rg.rebase, tx_id)

    @app.post("/api/transactions/{tx_id}/reopen")
    def reopen(tx_id: str, body: ReasonBody) -> Transaction:
        return rg.reopen(tx_id, body.reason)

    @app.get("/api/conflicts")
    def conflicts(tx: str | None = None) -> list[Conflict]:
        return rg.conflicts(tx)

    @app.get("/api/conflicts/{conflict_id}")
    def conflict(conflict_id: str) -> Conflict:
        return rg.conflict(conflict_id)

    @app.get("/api/notifications")
    def notifications(tx: str | None = None, unacknowledged_only: bool = True) -> list[Notification]:
        return rg.notifications(tx, unacknowledged_only)

    @app.post("/api/notifications/{notification_id}/ack")
    def acknowledge(notification_id: str) -> AckResult:
        return rg.acknowledge(notification_id)

    @app.get("/api/contracts")
    def contracts(symbol: str | None = None) -> list[Contract]:
        return rg.contracts(symbol)

    @app.get("/api/memory")
    def memory(q: str = "", symbols: Annotated[list[str] | None, Query()] = None,
               include_stale: bool = False, limit: Limit = 20) -> list[MemoryEntry]:
        return rg.memory(q, symbols, include_stale, limit)

    @app.post("/api/memory", status_code=201)
    def add_memory(entry: MemoryEntry) -> MemoryEntry:
        return rg.add_memory(entry)

    @app.post("/api/memory/{memory_id}/retire")
    def retire_memory(memory_id: str, body: ReasonBody | None = None) -> dict[str, bool]:
        rg.retire_memory(memory_id, (body or ReasonBody()).reason)
        return {"ok": True}

    @app.post("/api/context")
    def context(body: ContextBody) -> ContextPackage:
        return rg.context(**dict(body))

    @app.get("/api/lookup")
    def lookup(what: str, tx_id: str | None = None,
               limit: Annotated[int | None, Query(ge=100, le=20_000)] = None) -> str:
        return rg.lookup(what, tx_id, limit)

    @app.post("/api/transactions/{tx_id}/digest")
    async def digest(tx_id: str, body: DigestBody | None = None) -> str:
        """A POST: it marks what it says as told, and with ``sync`` it may merge into the worktree."""
        return await heavy.run(rg.digest, tx_id, (body or DigestBody()).sync)

    @app.post("/api/schedule")
    def schedule(body: ScheduleBody) -> SchedulePlan:
        return rg.schedule(**dict(body))

    @app.get("/api/schedule/adopted")
    def adopted_schedule() -> AdoptedSchedule:
        return rg.adopted_schedule()

    @app.post("/api/schedule/adopt")
    def adopt_schedule(plan: SchedulePlan) -> SchedulePlan:
        """Makes a plan from /schedule binding for who goes first; /schedule itself changes nothing."""
        return rg.adopt_schedule(plan)

    @app.post("/api/verify")
    async def verify(body: VerifyBody) -> VerificationReport:
        return await heavy.run(rg.verify, body.tx_ids)

    @app.get("/api/reports")
    def reports() -> list[VerificationReport]:
        return rg.reports()

    @app.get("/api/events")
    def events(after: Annotated[int, Query(ge=0)] = 0, limit: Limit = 500) -> list[Event]:
        return rg.events(after, limit)

    @app.get("/api/events/stream", response_class=StreamingResponse)
    async def stream(request: Request, after: Annotated[int, Query(ge=-1)] = 0,
                     last_event_id: Annotated[str | None, Header()] = None):
        """Server-sent events. ``after=-1`` starts at the present; Last-Event-ID wins on reconnect."""
        if last_event_id and last_event_id.isdigit():
            after = int(last_event_id)

        async def gen():
            seq = await asyncio.to_thread(rg.last_seq) if after < 0 else after
            yield f"retry: 1000\nid: {seq}\n\n"
            idle = 0.0
            while not closing.is_set() and not await request.is_disconnected():
                # Polling the log, not an in-process bus: the CLI and MCP servers write to it as well.
                batch = await asyncio.to_thread(rg.events, seq)
                for e in batch:
                    seq = e.seq
                    yield f"id: {e.seq}\ndata: {e.model_dump_json()}\n\n"
                if batch:
                    idle = 0.0
                    continue
                await asyncio.sleep(poll)
                idle += poll
                if idle >= KEEPALIVE:
                    idle = 0.0
                    yield ": keep-alive\n\n"

        return StreamingResponse(gen(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    @app.get("/api/benchmark")
    def benchmark() -> dict[str, Any]:
        return rg.benchmark()

    @app.api_route("/api/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
                   include_in_schema=False)
    def no_such_route(path: str):
        return JSONResponse({"detail": f"no such API route: /api/{path}"}, 404)

    ui = Path(ui_dir).resolve() if ui_dir else find_ui()

    @app.get("/{path:path}", include_in_schema=False)
    def static(path: str, accept: Annotated[str, Header()] = "*/*"):
        if ui is None:
            return PlainTextResponse("Helix API is running at /api. The UI is not built: "
                                     "run `npm ci && npm run build` in ui/.\n", 200 if not path else 404)
        try:
            target = (ui / path).resolve()
            if target.is_relative_to(ui) and target.is_file():
                # Vite puts content hashes in asset names; everything else must be revalidated.
                cache = "public, max-age=31536000, immutable" if path.startswith("assets/") else "no-cache"
                return FileResponse(target, headers={"Cache-Control": cache})
        except (ValueError, OSError):  # NUL bytes, over-long names
            pass
        if path and "text/html" not in accept:  # a missing script must not come back as HTML
            return PlainTextResponse("not found\n", 404)
        return FileResponse(ui / "index.html", headers={"Cache-Control": "no-cache"})

    return app


def serve(root: str | Path = ".", port: int = DEFAULT_PORT, allowed_origins: tuple[str, ...] = (),
          log_level: str = "warning", client: LocalClient | None = None) -> None:
    import uvicorn

    app = create_app(root, client=client, allowed_origins=allowed_origins)

    class Server(uvicorn.Server):
        def handle_exit(self, sig, frame):
            app.state.closing.set()  # lets open event streams end, which shutdown waits for
            super().handle_exit(sig, frame)

    # Loopback only, on purpose: there is no authentication.
    Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level=log_level,
                          timeout_graceful_shutdown=5, server_header=False)).run()
    app.state.client.close()
