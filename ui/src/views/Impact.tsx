import { useMemo, useState } from "react";
import { useApi } from "../api";
import { Async, Choice, Empty, SymbolLink, SymbolSearch, plural, splitId, useDebounced } from "../components";
import { Confidence } from "../epistemics";
import { setParams, useRoute } from "../router";
import type { ImpactItem } from "../types";

const COLUMN_CAP = 40;

export function readIds(raw: string | null): string[] {
  try { const v = JSON.parse(raw ?? "[]"); return Array.isArray(v) ? v.filter((x) => typeof x === "string") : []; } catch { return []; }
}

export function ImpactView() {
  const { q } = useRoute();
  const raw = q.get("ids");
  const ids = useMemo(() => readIds(raw), [raw]);
  const [depth, setDepth] = useState(4);
  const [min, setMin] = useState(0.2);
  const [as, setAs] = useState<"columns" | "table">("columns");
  const [hover, setHover] = useState<ImpactItem | null>(null);
  const r = useApi<ImpactItem[]>(ids.length ? "/impact" : null, { id: ids, depth: useDebounced(depth) }, { keep: true });
  const setIds = (x: string[]) => setParams({ ids: x.length ? JSON.stringify(x) : null });
  const lit = new Set(hover?.path ?? []);
  return (
    <div className="page">
      <header className="title"><div><h1>Impact</h1><p className="dim">What could be affected if these symbols change</p></div></header>
      <div className="tools flat">
        <SymbolSearch onPick={(s) => setIds([...new Set([...ids, s])])} label="Add a symbol to trace" placeholder="Add a symbol to trace" />
        <label>Steps <input type="range" min={1} max={8} value={depth} onChange={(e) => setDepth(Number(e.target.value))} /> <span className="num">{depth}</span></label>
        <label>Confidence from <input type="range" min={0} max={1} step={0.05} value={min} onChange={(e) => setMin(Number(e.target.value))} /> <span className="num">{min.toFixed(2)}</span></label>
        <Choice label="Show as" value={as} onChange={setAs} options={[["columns", "By distance"], ["table", "Table"]]} />
      </div>
      {ids.length > 0 && <ul className="chips">{ids.map((i) => <li key={i}><SymbolLink id={i} /><button type="button" aria-label={`Stop tracing ${i}`} onClick={() => setIds(ids.filter((x) => x !== i))}>Remove</button></li>)}</ul>}
      {!ids.length ? <Empty title="Choose a symbol to trace">Type a name above, or open any symbol and select "Trace impact". The result lists everything that depends on it, nearest first.</Empty> : (
        <Async q={r} what="impact">{(all) => {
          const items = all.filter((i) => i.confidence >= min && !ids.includes(i.symbol_id)).sort((a, b) => a.distance - b.distance || b.confidence - a.confidence);
          const hidden = all.filter((i) => i.confidence < min).length;
          const dist = [...new Set(items.map((i) => i.distance))];
          if (!items.length) return <Empty title={hidden ? "Everything found is below the confidence limit" : "No dependents found"}>{hidden ? `${plural(hidden, "symbol")} hidden. Lower the limit to see them.` : "Static analysis found nothing that depends on this. Dynamic uses such as reflection are not visible to it."}</Empty>;
          return (
            <div className={r.isPlaceholderData ? "stale" : ""}>
              <p className="lead">{plural(items.length, "symbol")} within {plural(depth, "step")}. {hidden > 0 && `${plural(hidden, "more")} below the confidence limit.`}</p>
              <p className={`pathline${hover ? " mono" : ""}`} aria-live="polite">{hover ? (hover.path.length ? hover.path : [hover.symbol_id]).map((p) => splitId(p).name).join("  >  ") : <span className="dim">Point at a symbol, or focus it, to see the path that reaches it.</span>}</p>
              {as === "columns" ? (
                <div className="lanes">{dist.map((d) => {
                  const col = items.filter((i) => i.distance === d);
                  return (
                    <section key={d}><h3>{d === 1 ? "Direct" : plural(d, "step")}<span className="count">{col.length}</span></h3>
                      <ul className="rows">{col.slice(0, COLUMN_CAP).map((i) => (
                        <li key={i.symbol_id} className={lit.has(i.symbol_id) ? "lit" : ""} onPointerEnter={() => setHover(i)} onFocus={() => setHover(i)}><SymbolLink id={i.symbol_id} /><Confidence value={i.confidence} /></li>
                      ))}</ul>
                      {col.length > COLUMN_CAP && <p className="dim">{plural(col.length - COLUMN_CAP, "more")}, least confident, not drawn. The table has them all.</p>}
                    </section>
                  );
                })}</div>
              ) : (
                <table className="table"><thead><tr><th>Symbol</th><th className="num">Steps</th><th>Confidence</th><th>Path</th></tr></thead>
                  <tbody>{items.map((i) => <tr key={i.symbol_id}><td><SymbolLink id={i.symbol_id} /></td><td className="num">{i.distance}</td><td><Confidence value={i.confidence} /></td><td className="mono dim">{i.path.map((p) => splitId(p).name).join(" > ")}</td></tr>)}</tbody></table>
              )}
            </div>
          );
        }}</Async>
      )}
    </div>
  );
}
