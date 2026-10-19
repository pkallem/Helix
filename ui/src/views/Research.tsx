import { useState } from "react";
import { useApi } from "../api";
import { Bars, type BarRow } from "../charts";
import { Async, Choice, Empty, Facts, Section, plural, words } from "../components";
import { Value, fmtNum } from "../records";

type Rec = Record<string, unknown>;
const isObj = (v: unknown): v is Rec => typeof v === "object" && v !== null && !Array.isArray(v);

export interface Measure { value: number | null; lo?: number; hi?: number; n?: number }
const num = (v: unknown) => (typeof v === "number" && Number.isFinite(v) ? v : undefined);

/** Read a number, or a number with its interval, in the shapes statistics code usually writes. */
export function asMeasure(v: unknown): Measure | null {
  if (typeof v === "number") return { value: Number.isFinite(v) ? v : null };
  if (!isObj(v)) return null;
  const value = ["value", "mean", "rate", "estimate", "point", "median"].map((k) => num(v[k])).find((x) => x !== undefined);
  if (value === undefined) return null;
  const pair = ["ci", "ci95", "interval", "ci_95"].map((k) => v[k]).find((x): x is number[] => Array.isArray(x) && x.length === 2 && x.every((y) => typeof y === "number"));
  const lo = pair?.[0] ?? num(v.lo) ?? num(v.low) ?? num(v.ci_low) ?? num(v.lower), hi = pair?.[1] ?? num(v.hi) ?? num(v.high) ?? num(v.ci_high) ?? num(v.upper);
  return { value, lo, hi, n: num(v.n) ?? num(v.count) };
}

export interface Block { path: string[]; rows: { name: string; cells: Rec }[] }

/** Split a results file into facts and tables, without assuming which experiments it holds. */
export function readSummary(s: Rec): { facts: [string, unknown][]; blocks: Block[] } {
  const facts: [string, unknown][] = [], blocks: Block[] = [];
  const walk = (o: Rec, path: string[]) => {
    const kids = Object.entries(o).filter(([, v]) => isObj(v) && !asMeasure(v)) as [string, Rec][];
    const table = kids.length > 1 && kids.every(([, v]) => Object.values(v).some((x) => asMeasure(x) !== null)) && path.length > 0;
    if (table) blocks.push({ path, rows: kids.map(([name, cells]) => ({ name, cells })) });
    for (const [k, v] of Object.entries(o)) {
      if (k === "available") continue;
      if (Array.isArray(v) && v.length && v.every(isObj)) {
        const label = ["system", "condition", "method", "name", "variant", "config", "strategy", "policy", "signal", "case", "id", "label"].find((c) => v.every((r) => typeof r[c] === "string"));
        blocks.push({ path: [...path, k], rows: v.map((r, i) => { const { [label ?? ""]: name, ...cells } = r; return { name: label ? String(name) : `${i + 1}`, cells }; }) });
      } else if (isObj(v) && !asMeasure(v)) { if (!table) { if (Object.values(v).every((x) => !isObj(x) && !Array.isArray(x)) && path.length === 0) blocks.push({ path: [k], rows: [{ name: "", cells: v }] }); else walk(v, [...path, k]); } }
      else facts.push([[...path, k].map((p) => p.replace(/_/g, " ")).join(", "), v]);
    }
  };
  walk(s, []);
  return { facts, blocks };
}

const Cell = ({ k, v }: { k: string; v: unknown }) => {
  const m = asMeasure(v);
  if (!m || typeof v === "number") return typeof v === "number" ? <>{fmtNum(v)}</> : <Value k={k} v={v} />;
  return <>{m.value === null ? "none" : fmtNum(m.value)}{m.lo !== undefined && m.hi !== undefined && <span className="dim"> [{fmtNum(m.lo)}, {fmtNum(m.hi)}]</span>}{m.n !== undefined && <span className="dim"> n={m.n}</span>}</>;
};

function BlockView({ b }: { b: Block }) {
  const cols = [...new Set(b.rows.flatMap((r) => Object.keys(r.cells)))];
  const metrics = cols.filter((c) => b.rows.some((r) => asMeasure(r.cells[c])) && b.rows.every((r) => r.cells[c] == null || asMeasure(r.cells[c])));
  const [metric, setMetric] = useState(metrics[0] ?? "");
  const [as, setAs] = useState<"chart" | "table">("chart");
  const title = b.path.map(words).join(", ");
  if (b.rows.length === 1 && !b.rows[0].name) return <Section title={title}><Facts rows={Object.entries(b.rows[0].cells).map(([k, v]) => [words(k), <Cell key={k} k={k} v={v} />])} /></Section>;
  const chartable = metrics.length > 0 && b.rows.length <= 24 && b.rows.length > 1 && b.rows.every((r) => (asMeasure(r.cells[metric])?.value ?? 0) >= 0);
  const bars: BarRow[] = b.rows.map((r) => { const m = asMeasure(r.cells[metric]); return { label: r.name.replace(/_/g, " "), value: m?.value ?? null, lo: m?.lo, hi: m?.hi, note: m?.n !== undefined ? `n = ${m.n}` : undefined }; });
  return (
    <Section title={title} count={b.rows.length} aside={
      <div className="tools flat">{chartable && as === "chart" && <label>Measure <select value={metric} onChange={(e) => setMetric(e.target.value)}>{metrics.map((m) => <option key={m} value={m}>{words(m)}</option>)}</select></label>}
        {chartable && <Choice label="Show as" value={as} onChange={setAs} options={[["chart", "Chart"], ["table", "Table"]]} />}</div>}>
      {chartable && as === "chart" ? <Bars title={`${title}, ${words(metric)}`} rows={bars} /> : (
        <div className="scroll-x" tabIndex={0}><table className="table"><thead><tr><th>Name</th>{cols.map((c) => <th key={c} className={metrics.includes(c) ? "num" : ""}>{words(c)}</th>)}</tr></thead>
          <tbody>{b.rows.slice(0, 200).map((r, i) => <tr key={i}><th scope="row">{r.name.replace(/_/g, " ")}</th>{cols.map((c) => <td key={c} className={metrics.includes(c) ? "num" : ""}><Cell k={c} v={r.cells[c]} /></td>)}</tr>)}</tbody></table>
          {b.rows.length > 200 && <p className="dim">{plural(b.rows.length - 200, "row")} not shown.</p>}</div>
      )}
    </Section>
  );
}

export function ResearchView() {
  const q = useApi<Rec>("/benchmark");
  return (
    <Async q={q} what="benchmark results">{(s) => {
      if (s.available === false || !Object.keys(s).length) return <Empty title="No benchmark results on this machine">This page reads benchmark/results/summary.json. It shows what a run measured and nothing else, so it stays empty until there is one.</Empty>;
      const { facts, blocks } = readSummary(s);
      const long = facts.filter(([, v]) => (typeof v === "string" && v.length > 90) || (Array.isArray(v) && v.every((x) => typeof x === "string") && v.length > 0));
      const short = facts.filter((f) => !long.includes(f));
      return (
        <div className="page research">
          <header className="title"><div><h1>Benchmark</h1><p className="dim">Read from benchmark/results/summary.json as it is on disk</p></div></header>
          {short.length > 0 && <Facts rows={short.map(([k, v]) => [words(k), <Value key={k} k={k.split(", ").at(-1)!.replace(/ /g, "_")} v={v} />])} />}
          {long.map(([k, v]) => <Section key={k} title={words(k)}>{Array.isArray(v) ? <ul className="clauses">{v.map((x, i) => <li key={i}>{String(x)}</li>)}</ul> : <p className="prose">{String(v)}</p>}</Section>)}
          {blocks.map((b) => <BlockView key={b.path.join("/")} b={b} />)}
        </div>
      );
    }}</Async>
  );
}
