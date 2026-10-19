import type { ReactElement } from "react";
import { Sha, SymbolLink, Time, plural, words } from "./components";
import { TermMark, breaking, fmtConf, provenance } from "./epistemics";

type Rec = Record<string, unknown>;
const isObj = (v: unknown): v is Rec => typeof v === "object" && v !== null && !Array.isArray(v);
export const fmtNum = (n: number) => (Number.isInteger(n) ? n.toLocaleString("en") : Math.abs(n) >= 100 ? n.toFixed(0) : Math.abs(n) >= 10 ? n.toFixed(1) : n.toFixed(Math.abs(n) < 0.01 && n !== 0 ? 4 : 2));

const SYMBOL_KEYS = /^(symbol_id|symbol|src|dst|id|file|path|new_symbol_id|old_id|new_id|source|target)$/;

/** Print one server value by what it is, without inventing meaning for it. */
export function Value({ k, v }: { k: string; v: unknown }): ReactElement {
  if (v === null || v === undefined || v === "") return <span className="dim">none</span>;
  if (typeof v === "boolean") return k === "breaking" ? <TermMark t={breaking(v)} quiet /> : <>{v ? "yes" : "no"}</>;
  if (typeof v === "number") return /^(ts|created_at|updated_at|time)$/.test(k) ? <Time ts={v} /> : k === "confidence" ? <>{fmtConf(v)}</> : <>{fmtNum(v)}</>;
  if (Array.isArray(v)) return v.every((x) => !isObj(x)) ? <>{v.map(String).join(", ") || "none"}</> : <Records rows={v as Rec[]} />;
  if (isObj(v)) return <>{Object.entries(v).map(([a, b]) => `${a.replace(/_/g, " ")} ${isObj(b) || Array.isArray(b) ? JSON.stringify(b) : String(b)}`).join(", ") || "none"}</>;
  const s = String(v);
  if (/^[0-9a-f]{40}$/.test(s)) return <Sha value={s} />;
  if (k === "provenance") return <TermMark t={provenance(s)} quiet />;
  if (SYMBOL_KEYS.test(k) && /[/.:]/.test(s)) return <SymbolLink id={s} />;
  return <>{s}</>;
}

/** A plain table for rows whose exact columns belong to the server. */
export function Records({ rows, cap = 25 }: { rows: Rec[]; cap?: number }) {
  const objs = rows.filter(isObj);
  if (!objs.length) return <p className="dim">No rows.</p>;
  const keys = [...new Set(objs.slice(0, 50).flatMap(Object.keys))].filter((k) => objs.some((r) => r[k] !== null && r[k] !== "" && r[k] !== undefined));
  const numeric = new Set(keys.filter((k) => objs.every((r) => r[k] == null || typeof r[k] === "number")));
  return (
    <div className="scroll-x" tabIndex={0}>
      <table className="table">
        <thead><tr>{keys.map((k) => <th key={k} className={numeric.has(k) ? "num" : ""}>{words(k)}</th>)}</tr></thead>
        <tbody>{objs.slice(0, cap).map((r, i) => (
          <tr key={i}>{keys.map((k) => <td key={k} className={numeric.has(k) ? "num" : ""}><Value k={k} v={r[k]} /></td>)}</tr>
        ))}</tbody>
      </table>
      {objs.length > cap && <p className="dim">{plural(objs.length - cap, "row")} not shown.</p>}
    </div>
  );
}
