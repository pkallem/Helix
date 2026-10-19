import { useQueries } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";
import { get, useApi } from "../api";
import { CMD } from "../commands";
import { Async, Choice, Empty, Popover, SymbolLink, SymbolSearch, plural, rowKeys, splitId, words } from "../components";
import { Mark, PROVENANCES, TermMark, conflictStatus, provenance, type Level } from "../epistemics";
import { GraphCanvas, SHAPES, toElements, type LayoutName } from "../GraphCanvas";
import { SYMBOLS_PER_FILE, project } from "../project";
import { openSymbol, setParams, useRoute } from "../router";
import type { Conflict, Graph, RepoInfo } from "../types";

const LIST_CAP = 400;
const SEVERITY: Level[] = ["failed", "detected", "suspected", "unverified"];
const toggle = <T,>(s: Set<T>, v: T) => { const n = new Set(s); if (!n.delete(v)) n.add(v); return n; };

export default function ArchitectureView() {
  const { q: params } = useRoute();
  const focus = params.get("focus"), depth = Number(params.get("depth")) || 1, sym = params.get("sym");
  const level = focus?.includes("::") ? "symbol" : "file";
  const [cap, setCap] = useState(100);
  const [layout, setLayout] = useState<LayoutName>("folders");
  const [hiddenKinds, setKinds] = useState<Set<string>>(new Set());
  const [hiddenProv, setProv] = useState<Set<string>>(new Set());
  const [outside, setOutside] = useState(false);
  const [min, setMin] = useState(0);
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const [edge, setEdge] = useState<string | null>(null);
  const [text, setText] = useState("");

  const g = useApi<Graph>("/graph", { level, focus, depth: focus ? depth : null, limit: cap }, { keep: true });
  const repo = useApi<RepoInfo>("/repo");
  const conflicts = useApi<Conflict[]>("/conflicts");
  const files = useMemo(() => [...expanded], [expanded]);
  // Depth 3 reaches a file's methods and what they touch; the server ranks by distance when it must cut.
  const parts = useQueries({ queries: files.map((f) => ({ queryKey: ["/graph", { level: "symbol", focus: f, depth: 3, limit: 1500 }], queryFn: () => get<Graph>("/graph", { level: "symbol", focus: f, depth: 3, limit: 1500 }) })) });
  const ready = parts.map((p) => p.dataUpdatedAt).join();
  const failed = files.filter((_, i) => parts[i].error);
  useEffect(() => { setEdge(null); }, [focus, depth, expanded]);

  const kinds = useMemo(() => [...new Set([...(g.data?.edges ?? []), ...parts.flatMap((p) => p.data?.edges ?? [])].map((e) => e.kind))].filter((k) => k !== "contains").sort(),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [g.data, ready]);
  const drawing = useMemo(() => {
    if (!g.data) return null;
    const nodes = outside || focus ? g.data.nodes : g.data.nodes.filter((n) => n.path);
    const m = new Map(files.flatMap((f, i) => (parts[i].data ? [[f, parts[i].data!] as const] : [])));
    return project({ ...g.data, nodes }, m, { kinds: hiddenKinds, provenances: hiddenProv, minConfidence: min });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [g.data, ready, files, hiddenKinds, hiddenProv, min, outside, focus]);
  const status = useMemo(() => {
    const m = new Map<string, Level>();
    for (const c of conflicts.data ?? []) {
      const l = conflictStatus(c.status).level;
      if (!SEVERITY.includes(l)) continue;
      for (const s of c.symbols) for (const id of [s, splitId(s).where]) if (id && (!m.has(id) || SEVERITY.indexOf(l) < SEVERITY.indexOf(m.get(id)!))) m.set(id, l);
    }
    return m;
  }, [conflicts.data]);
  const elements = useMemo(() => (drawing ? toElements(drawing.nodes, drawing.bundles, { folders: layout === "folders", status }) : []), [drawing, layout, status]);

  const expand = (id: string) => setExpanded((s) => toggle(s, id));
  const isFile = (id: string) => drawing?.nodes.find((n) => n.id === id)?.kind === "file";
  const bundle = drawing?.bundles.find((b) => b.id === edge);
  const totalFiles = repo.data?.nodes.file;
  const errors = Object.entries(repo.data?.errors ?? {});

  return (
    <Async q={g} what="graph">{(graph) => {
      if (!graph.nodes.length && !focus) return <Empty title="No code found in this repository" command={CMD.scan}>The graph is built from the files committed at HEAD. If there are commits, a scan reports which files were read and which were skipped.</Empty>;
      const d = drawing!;
      const drawnFiles = d.nodes.filter((n) => n.kind === "file").length;
      const outsideCount = graph.nodes.filter((n) => !n.path).length;
      const t = text.toLowerCase();
      const listed = d.nodes.filter((n) => n.id.toLowerCase().includes(t)).sort((a, b) => a.id.localeCompare(b.id));
      const hiddenCount = hiddenKinds.size + hiddenProv.size + (min > 0 ? 1 : 0);
      return (
        <div className="arch">
          <div className="tools bar">
            <SymbolSearch onPick={(id) => setParams({ focus: id })} label="Focus the graph on" placeholder="Focus on a file or symbol" />
            {focus && <><span className="chip"><code>{splitId(focus).name}</code><button type="button" onClick={() => setParams({ focus: null, depth: null })}>Clear focus</button></span>
              <label>Steps <select value={depth} onChange={(e) => setParams({ depth: e.target.value })}>{[1, 2, 3, 4].map((n) => <option key={n}>{n}</option>)}</select></label></>}
            <Choice label="Arrangement" value={layout} onChange={setLayout} options={[["folders", "By folder"], ["layers", "By dependency"]]} />
            <Popover label={hiddenCount ? `Filters (${hiddenCount} on)` : "Filters"}>
              <fieldset><legend>Relations</legend>{kinds.map((k) => <label key={k}><input type="checkbox" checked={!hiddenKinds.has(k)} onChange={() => setKinds(toggle(hiddenKinds, k))} />{words(k)}</label>)}
                {!kinds.length && <span className="dim">No relations in this graph</span>}</fieldset>
              <fieldset><legend>How the relation is known</legend>{PROVENANCES.map((p) => <label key={p}><input type="checkbox" checked={!hiddenProv.has(p)} onChange={() => setProv(toggle(hiddenProv, p))} /><TermMark t={provenance(p)} quiet /></label>)}</fieldset>
              <label className="stack">Confidence from {min.toFixed(2)}<input type="range" min={0} max={1} step={0.05} value={min} onChange={(e) => setMin(Number(e.target.value))} /></label>
              {hiddenCount > 0 && <button type="button" className="btn small" onClick={() => { setKinds(new Set()); setProv(new Set()); setMin(0); }}>Clear filters</button>}
            </Popover>
            {!focus && outsideCount > 0 && <label><input type="checkbox" checked={outside} onChange={() => setOutside(!outside)} />Packages and endpoints</label>}
            <label>Draw up to <select value={cap} onChange={(e) => setCap(Number(e.target.value))}>{[50, 100, 200, 400].map((n) => <option key={n}>{n}</option>)}</select></label>
          </div>
          <p className="drawn" role="status">
            {level === "file" ? plural(drawnFiles, "file") : plural(d.nodes.length, "file or symbol", "files and symbols")} drawn{!focus && totalFiles !== undefined && totalFiles > drawnFiles ? ` of ${totalFiles.toLocaleString("en")}. The rest are less connected and left out` : ""}{focus && graph.truncated ? ". More are in reach and left out" : ""}. {plural(d.relations, "relation")}{d.filtered > 0 && `, ${d.filtered} hidden by filters`}.
            {!focus && !outside && outsideCount > 0 && ` ${plural(outsideCount, "package or endpoint", "packages and endpoints")} not shown.`}
            {d.symbolsLeftOut > 0 && ` ${plural(d.symbolsLeftOut, "symbol")} left out, at most ${SYMBOLS_PER_FILE} per file.`}
            {failed.length > 0 && ` Could not expand ${failed.join(", ")}.`}
            {errors.length > 0 && " "}{errors.length > 0 && <details className="inline-details"><summary>{plural(errors.length, "file")} did not parse, so the graph is incomplete there</summary><ul>{errors.slice(0, 30).map(([p, m]) => <li key={p}><code>{p}</code> {m}</li>)}{errors.length > 30 && <li>{errors.length - 30} more</li>}</ul></details>}
          </p>
          <div className="arch-body">
            <nav className="outline" aria-label="Nodes in the graph" onKeyDown={rowKeys}>
              <input type="search" aria-label="Filter the drawn nodes" placeholder="Filter drawn nodes" value={text} onChange={(e) => setText(e.target.value)} />
              <ul>{listed.slice(0, LIST_CAP).map((n) => {
                const { where, name } = splitId(n.id);
                return (
                  <li key={n.id} className={n.kind !== "file" && n.path ? "inner" : ""}>
                    <button type="button" data-row className="node" title={n.id} aria-current={sym === n.id} onClick={() => openSymbol(n.id)}
                      onKeyDown={(e) => { if (n.kind === "file" && ((e.key === "ArrowRight" && !expanded.has(n.id)) || (e.key === "ArrowLeft" && expanded.has(n.id)))) { e.preventDefault(); expand(n.id); } }}>
                      <span className="name">{name}</span>{n.kind === "file" && where && <span className="where">{where}</span>}{n.kind !== "file" && <span className="where">{words(n.kind)}</span>}
                    </button>
                    {n.kind === "file" && <button type="button" className="btn small" tabIndex={-1} aria-expanded={expanded.has(n.id)} aria-label={`${expanded.has(n.id) ? "Collapse" : "Expand"} ${n.id}`} onClick={() => expand(n.id)}>{expanded.has(n.id) ? "Collapse" : "Expand"}</button>}
                  </li>
                );
              })}
                {listed.length > LIST_CAP && <li className="dim pad">{listed.length - LIST_CAP} more. Filter to find them.</li>}
                {!listed.length && <li className="dim pad">Nothing drawn matches.</li>}</ul>
            </nav>
            <div className="graph-area">
              <GraphCanvas elements={elements} layout={layout} chosen={sym} chosenEdge={edge} onNode={(id) => { setEdge(null); openSymbol(id); }} onExpand={(id) => { if (isFile(id)) expand(id); }} onEdge={setEdge} onClear={() => { setEdge(null); openSymbol(null); }} />
              {bundle ? (
                <div className="inspector" role="region" aria-label="Relation">
                  <header><SymbolLink id={bundle.src} nameOnly /> to <SymbolLink id={bundle.dst} nameOnly /><button type="button" className="btn small" onClick={() => setEdge(null)}>Close</button></header>
                  <table className="table"><tbody>{bundle.items.map((e, i) => (
                    <tr key={i}><td><b>{words(e.kind)}</b>{Number(e.attrs.count) > 1 && <span className="dim"> {String(e.attrs.count)} times, strongest shown</span>}</td><td><TermMark t={provenance(e.provenance)} confidence={e.confidence} quiet /></td><td className="mono dim">{e.evidence}</td></tr>
                  ))}</tbody></table>
                </div>
              ) : (
                <div className="legend">
                  <span><i className="solid" />Verified</span><span><i className="dashed" />Inferred</span><span><i className="dotted" />Declared</span>
                  {status.size > 0 && <span><Mark level="suspected" quiet>Thick border: open conflict</Mark></span>}
                  {[...new Set(d.nodes.map((n) => n.kind))].filter((k) => SHAPES[k]).length > 1 && <span className="dim">Double-click a file to open or close it</span>}
                  {d.nodes.every((n) => n.kind === "file") && <span className="dim">Double-click a file to see its symbols</span>}
                </div>
              )}
            </div>
          </div>
        </div>
      );
    }}</Async>
  );
}
