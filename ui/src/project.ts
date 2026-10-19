import type { Level } from "./epistemics";
import { provenance } from "./epistemics";
import type { GEdge, GNode, Graph } from "./types";

/** One drawn line: every relation between two drawn nodes, in one direction. */
export interface Bundle { id: string; src: string; dst: string; items: GEdge[]; level: Level }
export interface Filters { kinds: Set<string>; provenances: Set<string>; minConfidence: number } // sets hold what is hidden
export interface Drawing { nodes: GNode[]; bundles: Bundle[]; relations: number; filtered: number; symbolsLeftOut: number }

export const SYMBOLS_PER_FILE = 60;
const fileOf = (id: string) => { const i = id.indexOf("::"); return i < 0 ? id : id.slice(0, i); };

/**
 * Combine the file graph with the symbol graphs of expanded files. An edge to a symbol whose file is
 * collapsed is drawn to the file, so expanding one file never hides what it is connected to.
 */
export function project(base: Graph, expanded: Map<string, Graph>, f: Filters): Drawing {
  const nodes = new Map(base.nodes.map((n) => [n.id, n]));
  const edges = new Map<string, GEdge>();
  let symbolsLeftOut = 0;
  const known = new Map<string, GNode>();
  for (const [file, g] of expanded) {
    if (!nodes.has(file)) continue;
    const degree = new Map<string, number>();
    for (const e of g.edges) if (e.kind !== "contains") for (const x of [e.src, e.dst]) degree.set(x, (degree.get(x) ?? 0) + 1);
    g.nodes.forEach((n) => known.set(n.id, n));
    const inside = g.nodes.filter((n) => n.path === file && n.id !== file).sort((a, b) => (degree.get(b.id) ?? 0) - (degree.get(a.id) ?? 0) || a.id.localeCompare(b.id));
    inside.slice(0, SYMBOLS_PER_FILE).forEach((n) => nodes.set(n.id, n));
    symbolsLeftOut += Math.max(0, inside.length - SYMBOLS_PER_FILE);
  }
  const visible = (id: string): string | null => {
    if (nodes.has(id)) return id;
    const file = known.get(id)?.path || fileOf(id);
    return nodes.has(file) ? file : null;
  };
  const add = (e: GEdge, src: string, dst: string) => {
    const key = JSON.stringify([src, dst, e.kind]);
    const old = edges.get(key);
    const count = Number(old?.attrs.count ?? 0) + (typeof e.attrs?.count === "number" ? e.attrs.count : 1);
    const best = old && old.confidence >= e.confidence ? old : e;
    edges.set(key, { ...best, src, dst, attrs: { ...best.attrs, count } });
  };
  // A file and the symbols drawn inside it already show that relation by nesting.
  const nested = (a: string, b: string) => nodes.get(a)?.path === b || nodes.get(b)?.path === a;
  const covered = new Set<string>();
  const seen = new Set<string>(); // the same relation arrives with both files when both are expanded
  for (const [file, g] of expanded) {
    if (!nodes.has(file)) continue;
    for (const e of g.edges) {
      const touches = [e.src, e.dst].some((x) => (known.get(x)?.path || fileOf(x)) === file);
      if (e.kind === "contains" || !touches) continue;
      const id = JSON.stringify([e.src, e.dst, e.kind, e.evidence]);
      if (seen.has(id)) continue;
      seen.add(id);
      const a = visible(e.src), b = visible(e.dst);
      if (!a || !b || a === b || nested(a, b)) continue;
      add(e, a, b);
      covered.add(JSON.stringify([visibleFile(a), visibleFile(b), e.kind]));
    }
  }
  function visibleFile(id: string) { return nodes.get(id)?.path || fileOf(id); }
  for (const e of base.edges) {
    if (e.kind === "contains" || !nodes.has(e.src) || !nodes.has(e.dst) || nested(e.src, e.dst)) continue;
    if (covered.has(JSON.stringify([e.src, e.dst, e.kind]))) continue;
    add(e, e.src, e.dst);
  }
  const bundles = new Map<string, Bundle>();
  let filtered = 0, relations = 0;
  for (const e of edges.values()) {
    if (f.kinds.has(e.kind) || f.provenances.has(e.provenance) || e.confidence < f.minConfidence) { filtered++; continue; }
    relations++;
    const id = JSON.stringify([e.src, e.dst]);
    const b = bundles.get(id) ?? { id, src: e.src, dst: e.dst, items: [], level: "unverified" as Level };
    b.items.push(e);
    bundles.set(id, b);
  }
  for (const b of bundles.values()) b.level = strongest(b.items);
  return { nodes: [...nodes.values()], bundles: [...bundles.values()], relations, filtered, symbolsLeftOut };
}

/** A line is as well founded as its best founded relation; the inspector lists each one. */
export function strongest(items: GEdge[]): Level {
  const ls = items.map((e) => provenance(e.provenance).level);
  return ls.includes("verified") ? "verified" : ls.includes("inferred") ? "inferred" : "unverified";
}
