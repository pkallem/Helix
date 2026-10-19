import { conflictNotes, conflictTerm } from "./coverage";
import type { Conflict } from "./types";
import { beforeEach, describe, expect, it } from "vitest";
import { niceMax } from "./charts";
import { changedPart, renderSignature, splitId } from "./components";
import { pathsFor, receive } from "./live";
import { project } from "./project";
import { href, parseHash } from "./router";
import type { GEdge, GNode, VerificationReport } from "./types";
import { contractDelta } from "./views/Contracts";
import { readIds } from "./views/Impact";
import { colName, matrix } from "./views/Reports";
import { asMeasure, readSummary } from "./views/Research";
import { concerns, mergeWrites } from "./views/Transactions";

const n = (id: string, kind = "function") => ({ id, kind, path: id.split("::")[0], name: id, qualname: id } as GNode);
const e = (src: string, dst: string, more: Partial<GEdge> = {}) => ({ src, dst, kind: "calls", provenance: "resolver", confidence: 1, evidence: `${src}>${dst}`, attrs: {}, ...more } as GEdge);
const none = { kinds: new Set<string>(), provenances: new Set<string>(), minConfidence: 0 };

describe("project", () => {
  const base = { nodes: [n("a.py", "file"), n("b.py", "file"), n("c.py", "file")], edges: [e("a.py", "b.py", { attrs: { count: 2 } }), e("b.py", "c.py")], truncated: false };
  const open = { nodes: [n("a.py", "file"), n("a.py::f"), n("a.py::g"), n("b.py::h")], edges: [e("a.py", "a.py::f", { kind: "contains" }), e("a.py::f", "b.py::h"), e("a.py::g", "b.py::h", { provenance: "heuristic", confidence: 0.5 }), e("a.py::f", "a.py::g")], truncated: false };
  it("draws an opened file's relations from its symbols and keeps the rest", () => {
    const d = project(base, new Map([["a.py", open]]), none);
    expect(d.bundles.map((b) => [b.src, b.dst, b.level]).sort()).toEqual([["a.py::f", "a.py::g", "verified"], ["a.py::f", "b.py", "verified"], ["a.py::g", "b.py", "inferred"], ["b.py", "c.py", "verified"]]);
  });
  it("counts what filters hide", () => {
    const d = project(base, new Map([["a.py", open]]), { ...none, minConfidence: 0.6 });
    expect(d.filtered).toBe(1);
    expect(d.relations).toBe(3);
  });
  it("does not count one relation twice when both ends are open", () => {
    const b = { nodes: [n("b.py", "file"), n("b.py::h"), n("a.py::f")], edges: [e("a.py::f", "b.py::h")], truncated: false };
    const d = project(base, new Map([["a.py", open], ["b.py", b]]), none);
    const x = d.bundles.find((k) => k.src === "a.py::f" && k.dst === "b.py::h")!;
    expect(x.items[0].attrs.count).toBe(1);
  });
  it("says how many symbols were left out", () => {
    const big = { nodes: [n("a.py", "file"), ...Array.from({ length: 75 }, (_, i) => n(`a.py::s${i}`))], edges: [], truncated: false };
    expect(project(base, new Map([["a.py", big]]), none).symbolsLeftOut).toBe(15);
  });
});

describe("addresses", () => {
  beforeEach(() => { window.location.hash = ""; });
  it("round-trips ids with slashes, colons and query characters", () => {
    const id = "src/a b.py::C.f?x&y#z";
    expect(parseHash(href("contracts", id)).arg).toBe(id);
  });
  it("survives malformed input", () => {
    expect(parseHash("#/conflicts/%E0%A4%A").arg).toBeNull();
    expect(readIds("{oops")).toEqual([]);
    expect(readIds('["a",3]')).toEqual(["a"]);
  });
  it("keeps the open symbol when the view changes", () => {
    window.location.hash = "#/impact?sym=a.py%3A%3Af";
    expect(parseHash(href("conflicts")).q.get("sym")).toBe("a.py::f");
  });
});

it("splits every kind of id", () => {
  expect(splitId("a/b.py::C.m")).toEqual({ where: "a/b.py", name: "C.m" });
  expect(splitId("endpoint:GET /users")).toEqual({ where: "endpoint", name: "GET /users" });
  expect(splitId("a/b.py")).toEqual({ where: "a", name: "b.py" });
});

it("renders keyword-only and variadic parameters", () => {
  const p = (name: string, kind: string) => ({ name, kind, annotation: null, default: null, required: true });
  const s = (params: ReturnType<typeof p>[]) => ({ params, returns: "int", raises: [], is_async: true, decorators: [] });
  expect(renderSignature("f", s([p("a", "positional"), p("b", "keyword")]))).toBe("async f(a, *, b) -> int");
  expect(renderSignature("f", s([p("args", "vararg"), p("b", "keyword"), p("kw", "kwarg")]))).toBe("async f(*args, b, **kw) -> int");
});

it("orders the matrix base, A, B, combined and puts regressions first", () => {
  const run = (label: string, o: Record<string, string>) => ({ label, ok: true, seconds: 0, log_tail: "", sandbox: "", outcomes: Object.entries(o).map(([node_id, outcome]) => ({ node_id, outcome, seconds: 0, message: "" })) });
  const r = { tx_ids: ["t1", "t2"], regressions: ["z"], runs: [run("combined", { a: "passed", z: "failed" }), run("revert:t2", { z: "passed" }), run("b", { z: "passed" }), run("base", { a: "passed" }), run("a", { a: "passed" })] } as unknown as VerificationReport;
  const m = matrix(r);
  expect(m.runs.map((x) => colName(x.label, r.tx_ids))).toEqual(["Base", "A alone", "B alone", "A and B", "B reverted"]);
  expect(m.rows[0].test).toBe("z");
  expect(m.rows[0].cells[0]).toBeUndefined(); // absent is "not run", never "passed"
});

it("shows the gap between declared and observed writes", () => {
  const w = (symbol_id: string, source: string) => ({ symbol_id, source, change: null, note: "", confidence: 1 }) as never;
  expect(mergeWrites([w("a", "declared"), w("b", "declared")], [w("a", "observed"), w("c", "observed")]).map((x) => [x.id, x.gap])).toEqual([["a", ""], ["c", "Not declared"], ["b", "Not written yet"]]);
});

it("finds a transaction's events whichever field names it", () => {
  const ev = (data: Record<string, unknown>, ref = "x") => ({ seq: 1, ts: 0, type: "t", ref, data });
  expect([ev({}, "t1"), ev({ tx: "t1" }), ev({ tx_b: "t1" }), ev({ tx_ids: ["t0", "t1"] })].every((x) => concerns(x, "t1"))).toBe(true);
  expect(concerns(ev({ tx: "t2" }), "t1")).toBe(false);
});

it("reports contract changes by term", () => {
  const c = (fields: Record<string, string>, behaviors: string[]) => ({ signature: null, fields, behaviors }) as never;
  expect(contractDelta(c({ id: "int", name: "str" }, ["x"]), c({ id: "int" }, ["x", "y"]))).toEqual([{ before: "name: str", after: null }, { before: null, after: "y" }]);
});

it("reports a new exception as a contract change even when the call looks the same", () => {
  const c = (raises: string[], returns: string | null) => ({ signature: { params: [], returns, raises, is_async: false, decorators: [] }, fields: {}, behaviors: [] }) as never;
  expect(contractDelta(c([], "User"), c(["CustomerNotFound"], "User"))).toEqual([{ before: null, after: "raises CustomerNotFound" }]);
  expect(contractDelta(c(["A", "B"], null), c(["B"], "User"))).toEqual([{ before: "()", after: "() -> User" }, { before: "raises A", after: null }]);
});

it("marks the differing part of a line at word boundaries", () => {
  const cut = (a: string, b: string) => { const c = changedPart(a, b); return [a.slice(c.start, c.endA), b.slice(c.start, c.endB)]; };
  expect(cut("f(a: int) -> User", "f(a: int) -> User | None")).toEqual(["", " | None"]);
  expect(cut("f(total: int)", "f(total: str)")).toEqual(["int", "str"]);
  expect(cut("f(user_id)", "f(user_idx)")).toEqual(["user_id", "user_idx"]);
  expect(cut("same", "same")).toEqual(["", ""]);
});

it("ignores events it has already seen", async () => {
  const { useLive } = await import("./live");
  const { renderHook } = await import("@testing-library/react");
  const ev = (seq: number) => ({ seq, ts: 0, type: "x", ref: "", data: {} });
  receive([ev(1), ev(2)], false); receive([ev(2), ev(3)], false);
  expect(renderHook(() => useLive()).result.current.events.map((x) => x.seq)).toEqual([1, 2, 3]);
  expect(pathsFor("conflict.detected")).toContain("/conflicts");
  expect(pathsFor("schedule.adopted")).toContain("/schedule");
  expect(pathsFor("notification.withdrawn")).toEqual(expect.arrayContaining(["/transactions", "/notifications"]));
});

describe("benchmark files", () => {
  it("reads numbers with and without intervals", () => {
    expect(asMeasure({ value: 0.5, ci: [0.4, 0.6], n: 9 })).toEqual({ value: 0.5, lo: 0.4, hi: 0.6, n: 9 });
    expect(asMeasure("0.5")).toBeNull();
    expect(asMeasure(NaN)).toEqual({ value: null });
  });
  it("finds tables in lists and in maps, and drops nothing", () => {
    const s = readSummary({ seed: 7, systems: { a: { recall: 0.1 }, b: { recall: 0.2 } }, runs: [{ case: "x", ok: true }], env: { python: "3.12" }, deep: { one: { note: "hi" } } });
    expect(s.blocks.map((b) => [b.path.join("."), b.rows.length])).toEqual([["systems", 2], ["runs", 1], ["env", 1]]);
    expect(s.facts).toEqual([["seed", 7], ["deep, one, note", "hi"]]);
  });
  it("rounds axes up", () => { expect([0, 0.85, 3, 11, 100].map(niceMax)).toEqual([1, 1, 5, 20, 100]); });
});

describe("what cleared a suspicion", () => {
  const c = (more: Partial<Conflict>) => ({ id: "cf_run1", status: "verified_compatible", cleared: "", first_seen_by: "analysis", explanation: "Verified by running: x", signals: [], witnesses: [], ...more }) as unknown as Conflict;
  it("is read from the record", () => {
    expect(conflictTerm(c({ cleared: "exercised" })).label).toBe("Cleared: a passing test ran it");
    expect(conflictTerm(c({ cleared: "not_exercised" })).label).toBe("Cleared, not exercised");
    expect(conflictNotes(c({ first_seen_by: "run" }))).toEqual(["Known only because tests failed on the combination."]);
  });
  it("is not claimed for a record that does not say, whatever its id or wording", () => {
    expect(`${conflictTerm(c({})).label} ${conflictTerm(c({})).title}`).not.toMatch(/exercised|ran it|cleared/i);
    expect(conflictNotes(c({}))).toEqual([]);
  });
});
