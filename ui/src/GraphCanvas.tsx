import cytoscape, { type Core, type ElementDefinition, type StylesheetJson } from "cytoscape";
import dagre from "cytoscape-dagre";
import fcose from "cytoscape-fcose";
import { useEffect, useRef, useState } from "react";
import type { Level } from "./epistemics";
import type { Bundle } from "./project";
import type { GNode } from "./types";

cytoscape.use(fcose);
cytoscape.use(dagre);

export type LayoutName = "folders" | "layers";
export const SHAPES: Record<string, string> = {
  file: "round-rectangle", class: "rectangle", type: "rectangle", db_model: "barrel", function: "ellipse", method: "ellipse",
  test: "cut-rectangle", endpoint: "hexagon", config_key: "round-tag", package: "octagon", variable: "round-diamond", build_target: "octagon",
};

const css = (name: string) => getComputedStyle(document.documentElement).getPropertyValue(name).trim() || "#888";

function sheet(): StylesheetJson {
  const ink = css("--ink"), dim = css("--dim"), line = css("--line-strong"), panel = css("--panel"), sunken = css("--sunken");
  const font = "Commit Mono, ui-monospace, monospace";
  const status = (l: Level, style: string) => ({ selector: `node.at-${l}`, style: { "border-width": 3, "border-color": css(`--lv-${l}`), "border-style": style } });
  return [
    { selector: "node", style: {
      label: "data(label)", shape: "data(shape)", width: "data(w)", height: "data(h)", "background-color": panel, "border-width": 1.2, "border-color": line,
      color: ink, "font-family": font, "font-size": 11, "text-valign": "center", "text-halign": "center", "min-zoomed-font-size": 6,
    } },
    { selector: "node[kind='class'], node[kind='db_model']", style: { "border-width": 2.2 } },
    { selector: "node[?outside]", style: { "background-color": sunken, color: dim } },
    { selector: "node.box", style: {
      label: "data(label)", shape: "round-rectangle", "background-color": sunken, "background-opacity": 0.55, "border-width": 1, "border-color": line, "text-valign": "top", "text-halign": "center",
      "text-margin-y": -4, color: dim, "font-size": 11, padding: "14px",
    } },
    { selector: "node.box.open", style: { "background-color": panel, "background-opacity": 0.85, color: ink } },
    { selector: "edge", style: {
      width: "data(width)", "line-color": line, "target-arrow-color": line, "target-arrow-shape": "triangle", "arrow-scale": 0.8, "curve-style": "bezier", opacity: 0.85,
    } },
    { selector: "edge.lv-inferred", style: { "line-style": "dashed", "line-dash-pattern": [7, 4], "line-color": css("--lv-inferred"), "target-arrow-color": css("--lv-inferred"), "target-arrow-fill": "hollow" } },
    { selector: "edge.lv-unverified", style: { "line-style": "dotted", "target-arrow-shape": "vee" } },
    status("suspected", "dashed"), status("detected", "solid"), status("failed", "double"), status("unverified", "dotted"),
    { selector: ".faded", style: { opacity: 0.13 } },
    { selector: "edge.near", style: { opacity: 1, "z-index": 5, "line-color": ink, "target-arrow-color": ink } },
    { selector: "node.chosen", style: { "background-color": ink, color: panel, "border-color": ink } },
    { selector: "node.box.chosen", style: { "background-color": sunken, color: ink, "border-width": 2.5 } },
    { selector: "edge.chosen", style: { opacity: 1, width: 3.5, "line-color": ink, "target-arrow-color": ink } },
    { selector: "core", style: { "active-bg-opacity": 0, "selection-box-opacity": 0 } as never },
  ] as StylesheetJson;
}

const folder = (path: string) => { const i = path.lastIndexOf("/"); return i < 0 ? "" : path.slice(0, i); };

export function toElements(nodes: GNode[], bundles: Bundle[], opts: { folders: boolean; status: Map<string, Level> }): ElementDefinition[] {
  const out: ElementDefinition[] = [];
  const dirs = new Set<string>();
  const ids = new Set(nodes.map((n) => n.id));
  const homes = new Set(nodes.filter((n) => n.path !== n.id).map((n) => n.path));
  // A folder with one file in it is a box around nothing.
  const size = new Map<string, number>();
  nodes.forEach((n) => { if (n.kind === "file") size.set(folder(n.path), (size.get(folder(n.path)) ?? 0) + 1); });
  for (const n of nodes) {
    let parent: string | undefined;
    if (n.kind !== "file" && n.path && n.path !== n.id && ids.has(n.path)) parent = n.path;
    else if (n.kind === "file" && opts.folders && (size.get(folder(n.path)) ?? 0) > 1) { parent = `dir:${folder(n.path)}`; dirs.add(folder(n.path)); }
    const open = homes.has(n.id);
    const label = n.kind === "file" ? n.path.split("/").at(-1)! : n.path && parent ? n.qualname || n.name : n.name || n.id;
    const short = label.length > 34 ? label.slice(0, 33) + "\u2026" : label;
    const st = opts.status.get(n.id);
    const slack = { ellipse: 26, hexagon: 28, "round-diamond": 40, "round-tag": 28 }[SHAPES[n.kind] ?? ""] ?? 16;
    out.push({ group: "nodes", data: { id: n.id, parent, kind: n.kind, label: short, shape: SHAPES[n.kind] ?? "rectangle", w: Math.round(short.length * 6.7 + slack), h: 24, outside: !n.path },
      classes: [open ? "box open" : "", st ? `at-${st}` : ""].join(" ").trim() });
  }
  for (const d of dirs) out.push({ group: "nodes", data: { id: `dir:${d}`, label: d || "(top folder)", kind: "directory", shape: "round-rectangle", w: 10, h: 10 }, classes: "box dir" });
  for (const b of bundles) out.push({ group: "edges", data: { id: b.id, source: b.src, target: b.dst, width: Math.min(3.4, 1 + 0.45 * (b.items.length - 1)) }, classes: `lv-${b.level}` });
  return out;
}

export function GraphCanvas({ elements, layout, chosen, chosenEdge, onNode, onExpand, onEdge, onClear }: {
  elements: ElementDefinition[]; layout: LayoutName; chosen: string | null; chosenEdge: string | null;
  onNode: (id: string) => void; onExpand: (id: string) => void; onEdge: (id: string) => void; onClear: () => void;
}) {
  const box = useRef<HTMLDivElement>(null);
  const cy = useRef<Core | null>(null);
  const cb = useRef({ onNode, onExpand, onEdge, onClear });
  cb.current = { onNode, onExpand, onEdge, onClear };
  const [busy, setBusy] = useState(false);
  const lastLayout = useRef<LayoutName | null>(null);
  const due = useRef(false);
  const scatter = useRef(false);

  useEffect(() => {
    const c = cytoscape({ container: box.current!, style: sheet(), minZoom: 0.08, maxZoom: 3, boxSelectionEnabled: false, autounselectify: true });
    cy.current = c;
    c.on("tap", "node", (e) => { if (!e.target.hasClass("dir")) cb.current.onNode(e.target.id()); });
    c.on("dbltap", "node", (e) => { if (!e.target.hasClass("dir")) cb.current.onExpand(e.target.id()); });
    c.on("tap", "edge", (e) => cb.current.onEdge(e.target.id()));
    c.on("tap", (e) => { if (e.target === c) cb.current.onClear(); });
    // Folder names stay readable when zoomed out; they are what orients you in a large graph.
    const names = () => { c.nodes(".dir").style("font-size", Math.max(11, Math.min(44, 11 / c.zoom()))); };
    c.on("zoom layoutstop", names);
    c.on("mouseover", "node,edge", () => { box.current!.style.cursor = "pointer"; });
    c.on("mouseout", "node,edge", () => { box.current!.style.cursor = ""; });
    const restyle = () => c.style(sheet());
    window.addEventListener("rg-theme", restyle);
    // Canvas text is drawn once; redraw when the bundled font arrives.
    void document.fonts?.ready.then(() => { if (!c.destroyed()) c.style(sheet()); });
    const ro = typeof ResizeObserver !== "undefined" ? new ResizeObserver(() => c.resize()) : null;
    ro?.observe(box.current!);
    return () => { window.removeEventListener("rg-theme", restyle); ro?.disconnect(); c.destroy(); cy.current = null; lastLayout.current = null; };
  }, []);

  useEffect(() => {
    const c = cy.current!;
    const want = new Map(elements.map((e) => [e.data.id!, e]));
    let changed = lastLayout.current !== layout;
    c.batch(() => {
      c.elements().filter((e) => !want.has(e.id())).forEach((e) => { if (e.isNode()) changed = true; e.remove(); });
      const fresh: ElementDefinition[] = [];
      for (const [id, e] of want) {
        const old = c.getElementById(id);
        if (old.empty()) { fresh.push(e); if (e.group === "nodes") changed = true; continue; }
        old.classes(e.classes as string ?? "");
        old.data({ ...e.data, id: undefined, parent: undefined, source: undefined, target: undefined });
        if (old.isNode() && (old.data("parent") ?? undefined) !== e.data.parent) { old.move({ parent: e.data.parent ?? null }); changed = true; }
      }
      // Start new symbols where their file already is, so opening a file does not shuffle the picture.
      for (const e of fresh) {
        const home = e.data.parent ? c.getElementById(e.data.parent) : c.collection();
        if (e.group === "nodes" && home.nonempty()) e.position = { x: home.position().x + Math.random() * 60 - 30, y: home.position().y + Math.random() * 60 - 30 };
      }
      const loose = fresh.filter((e) => e.group === "nodes" && !e.position).length;
      if (loose > c.nodes().length) scatter.current = true;
      c.add(fresh.sort((a, b) => Number(a.group === "edges") - Number(b.group === "edges")));
    });
    // Stays set until a layout has run: this effect may be cancelled by the next change before then.
    due.current ||= changed;
    if (!due.current || !elements.length) return;
    const first = lastLayout.current !== layout || scatter.current;
    setBusy(true);
    // Let the "Arranging" note paint before the layout takes the thread.
    const t = setTimeout(() => {
      if (c.destroyed()) return;
      due.current = scatter.current = false;
      lastLayout.current = layout;
      const n = c.nodes().length;
      c.layout((layout === "layers"
        ? { name: "dagre", rankDir: "LR", nodeSep: 10, rankSep: 90, edgeSep: 6, animate: false, fit: true, padding: 24 }
        : { name: "fcose", quality: n > 350 ? "draft" : "default", randomize: first || n > 350, animate: false, fit: true, padding: 30, nodeRepulsion: 9000, idealEdgeLength: 95, nodeSeparation: 90, gravityCompound: 1.6, gravityRangeCompound: 1.2, nestingFactor: 0.15, packComponents: true, tile: true }) as never).run();
      if (c.zoom() > 1.25) { c.zoom(1.25); c.center(); }
      setBusy(false);
    }, 30);
    return () => { clearTimeout(t); };
  }, [elements, layout]);

  useEffect(() => {
    const c = cy.current!;
    c.batch(() => {
      c.elements().removeClass("chosen faded near");
      if (chosenEdge) c.getElementById(chosenEdge).addClass("chosen");
      const n = chosen ? c.getElementById(chosen) : null;
      if (!n || n.empty()) return;
      const own = n.union(n.descendants());
      const edges = own.connectedEdges();
      const near = own.union(edges.connectedNodes()).union(edges);
      const keep = near.union(near.ancestors());
      c.elements().difference(keep).addClass("faded");
      edges.addClass("near");
      n.addClass("chosen");
    });
  }, [chosen, chosenEdge, elements]);

  const zoom = (k: number) => { const c = cy.current!; c.zoom({ level: c.zoom() * k, renderedPosition: { x: c.width() / 2, y: c.height() / 2 } }); };
  return (
    <div className="canvas-wrap">
      <div ref={box} className="canvas" tabIndex={0} role="application" aria-label="Architecture graph. Arrow keys pan, plus and minus zoom, 0 fits. The list beside it has the same nodes."
        onKeyDown={(e) => {
          const c = cy.current!;
          const pan = { ArrowLeft: [60, 0], ArrowRight: [-60, 0], ArrowUp: [0, 60], ArrowDown: [0, -60] }[e.key];
          if (pan) c.panBy({ x: pan[0], y: pan[1] }); else if (e.key === "+" || e.key === "=") zoom(1.25); else if (e.key === "-") zoom(0.8); else if (e.key === "0") c.fit(undefined, 24); else return;
          e.preventDefault();
        }} />
      <div className="zoom"><button type="button" className="btn small" aria-label="Zoom in" onClick={() => zoom(1.25)}>+</button><button type="button" className="btn small" aria-label="Zoom out" onClick={() => zoom(0.8)}>-</button><button type="button" className="btn small" onClick={() => cy.current!.fit(undefined, 24)}>Fit</button></div>
      {busy && <p className="busy" role="status">Arranging</p>}
    </div>
  );
}
