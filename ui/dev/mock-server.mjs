// A stand-in for the API, for interface work. `npm run mock`, then `npm run dev`.
// MODE=empty serves a repository with nothing in it; MODE=large adds 1,400 files. PORT defaults to 7461.
// It also serves ui/dist, so the production build can be looked at against invented data.
import { createReadStream, existsSync } from "node:fs";
import { createServer } from "node:http";
import { dirname, extname, join, normalize } from "node:path";
import { fileURLToPath } from "node:url";
import { build } from "./fixtures.mjs";

const DIST = join(dirname(fileURLToPath(import.meta.url)), "..", "dist");
const TYPES = { ".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml", ".woff2": "font/woff2", ".woff": "font/woff" };

export function startMock({ port = 7461, mode = "" } = {}) {
  const d = build({ large: mode === "large" });
  const empty = mode === "empty";
  if (empty) for (const k of ["nodes", "edges", "transactions", "conflicts", "reports", "notifications", "contracts", "memory", "timeline", "events"]) d[k] = [];
  const streams = new Set();
  let trunkMoved = false; // set by moveTrunk(): the next commits are sent back
  const withdraw = (id) => { const n = d.notifications.find((x) => x.id === id); d.notifications = d.notifications.filter((x) => x !== n); emit("notification.withdrawn", id, { tx: n.tx_id, conflict: n.conflict_id }); };
  const emit = (type, ref, data = {}) => {
    const e = { seq: (d.events.at(-1)?.seq ?? 0) + 1, ts: Date.now() / 1000, type, ref, data };
    d.events.push(e);
    for (const s of streams) s.write(`id: ${e.seq}\ndata: ${JSON.stringify(e)}\n\n`);
  };
  const near = (ids, depth, back) => {
    const best = new Map(ids.map((i) => [i, { symbol_id: i, distance: 0, confidence: 1, path: [i] }]));
    let front = [...ids];
    for (let s = 1; s <= depth; s++) {
      const next = [];
      for (const id of front) for (const e of d.edges) {
        const [from, to] = back ? [e.dst, e.src] : [e.src, e.dst];
        if (from !== id || best.has(to) || e.kind === "contains") continue;
        const p = best.get(id);
        best.set(to, { symbol_id: to, distance: s, confidence: p.confidence * e.confidence, path: [...p.path, to] });
        next.push(to);
      }
      front = next;
    }
    return [...best.values()].filter((x) => x.distance);
  };
  const graph = (q) => {
    const owner = (id) => d.nodes.find((n) => n.id === id)?.path || id;
    let nodes = d.nodes, edges = d.edges;
    if (q.get("level") !== "symbol") {
      nodes = nodes.filter((n) => n.kind === "file" || !n.path);
      const m = new Map();
      for (const e of edges) { const src = owner(e.src), dst = owner(e.dst); if (src === dst || e.kind === "contains") continue; const k = `${src}|${dst}|${e.kind}`, old = m.get(k); m.set(k, { ...(old && old.confidence >= e.confidence ? old : e), src, dst, attrs: { count: (old?.attrs.count ?? 0) + 1 } }); }
      edges = [...m.values()];
    }
    const deg = new Map();
    const adj = new Map();
    for (const e of edges) for (const [a, b] of [[e.src, e.dst], [e.dst, e.src]]) { deg.set(a, (deg.get(a) ?? 0) + 1); adj.set(a, [...(adj.get(a) ?? []), b]); }
    let rank = [...nodes].sort((a, b) => (deg.get(b.id) ?? 0) - (deg.get(a.id) ?? 0));
    let focus = q.get("focus");
    if (focus) {
      if (!nodes.some((n) => n.id === focus)) focus = owner(focus);
      if (!nodes.some((n) => n.id === focus)) throw Object.assign(new Error(`unknown symbol: ${focus}`), { status: 404 });
      const seen = new Set([focus]); let front = [focus];
      for (let i = 0; i < Number(q.get("depth") ?? 1); i++) { front = front.flatMap((x) => adj.get(x) ?? []).filter((x) => !seen.has(x) && seen.add(x)); }
      rank = [...seen].map((i) => nodes.find((n) => n.id === i)).filter(Boolean);
    }
    const limit = Number(q.get("limit") ?? 500), keep = rank.slice(0, limit), ids = new Set(keep.map((n) => n.id));
    return { nodes: keep, edges: edges.filter((e) => ids.has(e.src) && ids.has(e.dst)), truncated: rank.length > limit };
  };
  const count = (xs) => xs.reduce((m, x) => ({ ...m, [x.kind]: (m[x.kind] ?? 0) + 1 }), {});
  const find = (list, id) => list.find((x) => x.id === id) ?? (() => { throw Object.assign(new Error(`not found: ${id}`), { status: 404 }); })();

  const GET = {
    "/health": () => ({ ok: true, version: "mock", root: "/mock/shop (mock data)", head: empty ? null : d.head }),
    "/repo": () => ({ root: "/mock/shop", head: d.head, branch: "main", nodes: count(d.nodes), edges: count(d.edges), languages: { python: 15, typescript: 2 }, errors: empty ? {} : { "shop/legacy/import_old.py": "syntax error at line 40" }, stats: {} }),
    "/graph": graph,
    "/symbols": (q) => d.nodes.filter((n) => n.id.toLowerCase().includes((q.get("q") ?? "").toLowerCase())).slice(0, Number(q.get("limit") ?? 20)),
    "/symbol": (q) => { const id = q.get("id"), n = find(d.nodes, id); return { node: n, source: n.signature ? `def ${n.name}(...):\n    row = session.get(${n.name}_id)\n    return row  # <b>not markup</b>\n` : "", dependents: near([id], 3, true), dependencies: near([id], 2, false), tests: near([id], 4, true).map((i) => i.symbol_id).filter((i) => i.startsWith("tests/")), contract: d.contracts.filter((c) => c.symbol_id === id).at(-1) ?? null, history: d.timeline.slice(7, 9).map((t) => ({ sha: t.sha, ts: t.ts, author: t.author, subject: t.subject, symbol_id: id, previous_id: id, changes: ["signature"], before: "get_user(user_id: int) -> User", after: "get_user(user_id: int) -> User | None", breaking: true, detail: "", confidence: 1, truncated: false })).concat({ sha: d.timeline[10].sha, ts: d.timeline[10].ts, author: "Ada", subject: "", symbol_id: id, previous_id: null, changes: ["history_truncated"], before: null, after: null, breaking: null, detail: "stopped after 10 of 13 commits and 10 analyses", confidence: 1, truncated: true }) }; },
    "/impact": (q) => near(q.getAll("id"), Number(q.get("depth") ?? 4), true),
    "/diff": () => ({ base: "", head: "", ...d.diff }),
    "/timeline": () => d.timeline, "/hotspots": () => (empty ? [] : [{ path: "shop/core/orders.py", churn: 9, complexity: 10, score: 90, authors: 3, last_changed: Date.now() / 1000 - 9000, top_symbols: [{ id: "shop/core/orders.py::OrderService.place", complexity: 7 }], commits_considered: 13 }, { path: "shop/core/refunds.py", churn: 6, complexity: 6, score: 36, authors: 2, last_changed: Date.now() / 1000 - 99000, top_symbols: [{ id: "shop/core/refunds.py::refund_order", complexity: 6 }], commits_considered: 13 }]),
    "/drift": () => ({ mode: "rules", points: d.timeline, current: [{ src_path: "shop/core/orders.py", dst_path: "shop/api/orders.py", src_layer: "core", dst_layer: "api", edges: [], confidence: 0.7, message: "core may not depend on api", key: "x" }], introduced: [], resolved: [], trend: { coupling: { start: 0.8, end: 1.6, change: 0.8 }, violations: { start: 0, end: 1, change: 1 } }, commits_analyzed: 11, truncated: true }),
    "/cochange": () => d.edges.filter((e) => e.kind === "co_changes"),
    "/transactions": () => d.transactions, "/conflicts": () => d.conflicts, "/notifications": () => d.notifications, "/reports": () => d.reports, "/memory": () => d.memory,
    "/contracts": (q) => (q.get("symbol") ? d.contracts.filter((c) => c.symbol_id === q.get("symbol")) : d.contracts.filter((c) => !d.contracts.some((x) => x.symbol_id === c.symbol_id && x.version > c.version))),
    "/schedule/adopted": () => ({ orders: d.adopted ?? [] }),
    "/events": (q) => d.events.filter((e) => e.seq > Number(q.get("after") ?? 0)).slice(0, 500),
    "/benchmark": () => (empty ? { available: false } : d.benchmark),
  };
  const POST = {
    "/schedule": () => d.schedule,
    "/schedule/adopt": (p) => {
      if (!p.tasks?.length) throw Object.assign(new Error("a plan needs at least one task, and each transaction only once"), { status: 400 });
      for (const t of p.tasks) { const tx = find(d.transactions, t.tx_id); if (["committed", "aborted"].includes(tx.state)) throw Object.assign(new Error(`this plan is out of date: ${tx.id} is ${tx.state}. Make a new one`), { status: 409 }); }
      d.adopted = p.tasks.map((t) => ({ tx_id: t.tx_id, wait_for: t.wait_for, adopted_at: Date.now() / 1000 }));
      emit("schedule.adopted", "", { orders: Object.fromEntries(p.tasks.map((t) => [t.tx_id, t.wait_for])) });
      return p;
    },
    "/verify": (b) => { const r = d.reports.find((x) => b.tx_ids.every((i) => x.tx_ids.includes(i))) ?? d.reports[2]; emit("verify.finished", r.id, { verdict: r.verdict }); return r; },
    "/memory": (b) => { if (!b.evidence?.[0]?.ref) throw Object.assign(new Error("a memory needs evidence"), { status: 400 }); const m = { ...d.memory[0], ...b, id: `mem_${Date.now()}`, status: "fresh", stale_reason: "", created_at: Date.now() / 1000 }; d.memory.push(m); return m; },
  };
  const STATE = { observe: "active", propose: "validating", commit: "committed", abort: "aborted", rebase: "active" };

  const server = createServer(async (req, res) => {
    const u = new URL(req.url, "http://x");
    if (!u.pathname.startsWith("/api")) {
      const p = normalize(join(DIST, u.pathname === "/" ? "index.html" : decodeURIComponent(u.pathname)));
      if (!p.startsWith(DIST) || !existsSync(p)) { res.writeHead(404).end("not found"); return; }
      res.writeHead(200, { "content-type": TYPES[extname(p)] ?? "application/octet-stream" });
      createReadStream(p).pipe(res);
      return;
    }
    const path = u.pathname.slice(4);
    if (path === "/events/stream") {
      res.writeHead(200, { "content-type": "text/event-stream", "cache-control": "no-store" });
      res.write("retry: 1000\n\n");
      streams.add(res); req.on("close", () => streams.delete(res));
      return;
    }
    let out, status = 200;
    try {
      let body = "";
      for await (const c of req) body += c;
      const parsed = body ? JSON.parse(body) : {};
      const m = /^\/(transactions|conflicts|notifications|memory)\/([^/]+)(?:\/(\w+))?$/.exec(path);
      if (req.method === "GET" && GET[path]) out = GET[path](u.searchParams);
      else if (req.method === "POST" && POST[path]) out = POST[path](parsed);
      else if (m) {
        const [, kind, raw, verb] = m, id = decodeURIComponent(raw), gone = kind === "notifications" && id.startsWith("ntf_") && !d[kind].some((n) => n.id === id), doc = gone ? {} : find(d[kind], id);
        if (gone) out = { status: "already_resolved" };
        else if (kind === "transactions" && !verb) out = { transaction: doc, conflicts: d.conflicts.filter((c) => [c.tx_a, c.tx_b].includes(id)), notifications: d.notifications.filter((n) => n.tx_id === id), reports: d.reports.filter((r) => r.tx_ids.includes(id)) };
        else if (kind === "transactions") { const from = doc.state, back = verb === "commit" && trunkMoved; Object.assign(doc, { state: back ? "needs_revision" : STATE[verb] ?? doc.state, updated_at: Date.now() / 1000, decision_reason: back ? "The trunk moved and `get_user` changed under this patch." : parsed.reason ?? doc.decision_reason }); emit("tx.state", id, { from, to: doc.state }); out = verb === "commit" ? { ...doc, committed: doc.state === "committed", message: doc.state === "committed" ? "committed, not tested" : `not committed: ${doc.state}. ${doc.decision_reason}` } : doc; }
        else if (verb === "ack") { doc.acknowledged = true; out = { status: "acknowledged" }; } else if (verb === "retire") { doc.status = "retired"; doc.stale_reason = parsed.reason; out = { ok: true }; } else out = doc;
      } else throw Object.assign(new Error(`no such API route: ${path}`), { status: 404 });
    } catch (e) { status = e.status ?? 500; out = { detail: e.message }; }
    res.writeHead(status, { "content-type": "application/json" }).end(JSON.stringify(out));
  });
  return new Promise((ok) => server.listen(port, "127.0.0.1", () => ok({ port: server.address().port, emit, data: d, withdraw, moveTrunk: () => { trunkMoved = true; }, close: () => { streams.forEach((s) => s.end()); server.closeAllConnections(); server.close(); } })));
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const s = await startMock({ port: Number(process.env.PORT ?? 7461), mode: process.env.MODE ?? "" });
  console.log(`Mock API with invented data on http://127.0.0.1:${s.port}`);
}
