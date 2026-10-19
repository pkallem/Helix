import { useState } from "react";
import { useApi } from "../api";
import { Strip } from "../charts";
import { Async, Choice, Delta, Empty, Partial, Prose, Section, Sha, SymbolLink, Time, plural, rowKeys, shortRef, words } from "../components";
import { Mark, TermMark, breaking } from "../epistemics";
import { Records, Value, fmtNum } from "../records";
import { setParams, useRoute } from "../router";
import type { ChangeKind, GEdge, SemanticDiff, SymbolChange, TimelineRow } from "../types";

const METRICS = [
  ["coupling", "Coupling, dependencies per file"], ["cross_module_ratio", "Dependencies that cross folders"], ["mean_complexity", "Mean complexity"],
  ["complexity", "Total complexity"], ["nodes", "Symbols"], ["edges", "Relations"], ["source_files", "Source files"], ["parse_errors", "Files that did not parse"],
] as const;
type Metric = (typeof METRICS)[number][0];
const KIND_ORDER: ChangeKind[] = ["removed", "signature", "fields", "renamed", "moved", "value", "body", "added"];
const total = (r: TimelineRow) => (r.changes ? Object.values(r.changes).reduce((a, b) => a + (b ?? 0), 0) : null);

function Change({ c }: { c: SymbolChange }) {
  const id = c.new_symbol_id ?? c.symbol_id;
  return (
    <li className="change">
      <div className="l1">{c.kind === "removed" ? <span className="symlink static" title={c.symbol_id}><span className="name">{c.symbol_id.split("::").at(-1)}</span><span className="where">{c.symbol_id.split("::")[0]}</span></span> : <SymbolLink id={id} />}<span className="meta"><span className="dim">{words(c.node_kind)}</span><TermMark t={breaking(c.breaking)} confidence={c.confidence} quiet /></span></div>
      {c.new_symbol_id && c.new_symbol_id !== c.symbol_id && <p className="dim">Was <code>{c.symbol_id}</code></p>}
      {(c.before !== null || c.after !== null) && c.kind !== "body" && <Delta before={c.before} after={c.after} />}
      {c.detail && <p className="dim"><Prose>{c.detail}</Prose></p>}
    </li>
  );
}

function Diff({ base, head }: { base: string; head: string }) {
  const q = useApi<SemanticDiff>("/diff", { base, head }, { staleTime: Infinity });
  const [only, setOnly] = useState<"all" | "breaking" | "unknown">("all");
  const [cap, setCap] = useState(120);
  return (
    <Async q={q} what="semantic diff">{(d) => {
      const pick = d.changes.filter((c) => (only === "all" ? true : only === "breaking" ? c.breaking === true : c.breaking === null));
      const groups = KIND_ORDER.map((k) => [k, pick.filter((c) => c.kind === k)] as const).filter(([, v]) => v.length);
      let left = cap;
      return (
        <>
          <div className="tools flat"><Choice label="Which changes" value={only} onChange={setOnly} options={[
            ["all", `All (${d.changes.length})`], ["breaking", `Breaking (${d.changes.filter((c) => c.breaking === true).length})`], ["unknown", `Undecidable (${d.changes.filter((c) => c.breaking === null).length})`]]} />
            <span className="dim">{plural(d.files.length, "file")}</span></div>
          {!d.changes.length && <p className="dim">{d.files.length ? "Files changed, but no symbol did. Comments and formatting do not count as change." : "Nothing changed between these commits."}</p>}
          {d.changes.length > 0 && !pick.length && <p className="dim">No change of this kind.</p>}
          {groups.map(([k, v]) => {
            const show = v.slice(0, Math.max(0, left));
            left -= show.length;
            return <Section key={k} title={k === "body" ? "Behaviour" : words(k)} count={v.length}><ul className="changes">{show.map((c, i) => <Change key={i} c={c} />)}</ul></Section>;
          })}
          {pick.length > cap && <button type="button" className="btn" onClick={() => setCap(cap + 500)}>Show more ({plural(pick.length - cap, "change")} not shown)</button>}
        </>
      );
    }}</Async>
  );
}

function Commits({ rows, limit, onLimit, query }: { rows: TimelineRow[]; limit: number; query: { refetch: () => unknown; isFetching: boolean }; onLimit: (n: number) => void }) {
  const { q } = useRoute();
  const [metric, setMetric] = useState<Metric>("coupling");
  const head = q.get("head") ?? rows[0].sha;
  const at = rows.findIndex((r) => r.sha === head);
  const row = rows[at] as TimelineRow | undefined;
  const edge = !!row?.boundary, isRoot = !!row && !edge && at === rows.length - 1 && !row.truncated;
  const chosen = q.get("base");
  const base = chosen ?? (isRoot || edge ? null : `${head}^`);
  const baseSha = chosen ?? (edge ? undefined : rows[at + 1]?.sha);
  const asc = [...rows].reverse();
  const waiting = rows.filter((r) => !r.analyzed && !r.boundary).length, edges = rows.filter((r) => r.boundary);
  const pick = (sha: string) => setParams({ head: sha, base: null });
  const tip = (r: TimelineRow, main: string) => <><strong>{main}</strong><span>{r.subject}</span><span className="dim">{shortRef(r.sha)}, {r.author}</span></>;
  return (
    <div className="timeline">
      <div className="strips">
        <figure><figcaption><b>Symbol changes per commit</b> <span className="swatch part" /> breaking <span className="swatch bar" /> other {(waiting > 0 || edges.length > 0) && <><span className="swatch gap" /> {[waiting > 0 && "not analysed yet", edges.length > 0 && "unknown"].filter(Boolean).join(" or ")}</>}</figcaption>
          <Strip title="Symbol changes per commit" kind="columns" selected={head} base={baseSha} onPick={pick} slots={asc.map((r) => ({ key: r.sha, label: r.subject, value: total(r), part: r.breaking,
            tip: tip(r, r.analyzed ? `${plural(total(r) ?? 0, "change")}, ${r.breaking ?? 0} breaking` : r.boundary ? "Changes unknown, the clone ends here" : "Not analysed yet") }))} /></figure>
        <figure><figcaption><select aria-label="Measure to plot" value={metric} onChange={(e) => setMetric(e.target.value as Metric)}>{METRICS.map(([k, n]) => <option key={k} value={k}>{n}</option>)}</select></figcaption>
          <Strip title={metric} kind="line" selected={head} base={baseSha} onPick={pick} slots={asc.map((r) => ({ key: r.sha, label: r.subject, value: r[metric] ?? null, tip: tip(r, r[metric] === undefined ? "Not analysed yet" : fmtNum(r[metric]!)) }))} /></figure>
      </div>
      {waiting > 0 && <Partial q={query}>{plural(waiting, "commit")} not analysed yet, so their changes are unknown. The first analysis of a history takes time.</Partial>}
      {edges.length > 0 && <p className="banner">This clone is shallow. It ends at {edges.slice(0, 3).map((r, i) => <span key={r.sha}>{i > 0 && ", "}<Sha value={r.sha} /></span>)}{edges.length > 3 && ` and ${edges.length - 3} more`}, so what {edges.length === 1 ? "that commit" : "those commits"} changed and all earlier history are unknown. Running <code>git fetch --unshallow</code> would provide them.</p>}
      <div className="split">
        <nav className="master" aria-label="Commits" onKeyDown={rowKeys}>
          {rows.map((r) => (
            <div key={r.sha} className={`row commit${r.sha === baseSha ? " is-base" : ""}`} aria-current={r.sha === head}>
              <button type="button" data-row aria-current={r.sha === head} onClick={() => pick(r.sha)}>
                <span className="l1"><b className="clip">{r.subject || "No subject"}</b><Sha value={r.sha} /></span>
                <span className="l2"><span>{r.author}{r.merge && ", merge"}</span>
                  {r.analyzed ? <span>{plural(total(r) ?? 0, "change")}{!!r.breaking && <>, <b className="lv-detected">{r.breaking} breaking</b></>}{!!r.breaking_unknown && `, ${r.breaking_unknown} undecidable`}</span> : r.boundary ? <Mark level="unverified" quiet title="Its parents are missing from this shallow clone.">Clone ends here, changes unknown</Mark> : <span>Not analysed yet</span>}
                  <Time ts={r.ts} /></span>
              </button>
              {r.sha !== head && <button type="button" className="btn small" onClick={() => setParams({ head, base: r.sha })}>{r.sha === baseSha && chosen ? "Base" : "Compare from here"}</button>}
            </div>
          ))}
          {rows.at(-1)?.truncated && <div className="pad">{rows.length < limit ? <span className="dim">Older commits are not in this clone, because it is shallow.</span> : <button type="button" className="btn" onClick={() => onLimit(limit * 2)}>Load older commits</button>}</div>}
        </nav>
        <div className="detail">
          <header className="title"><div><h1>{row?.subject ?? shortRef(head)}</h1>
            <p className="dim">{base ? <>Meaning that changed from {chosen ? <Sha value={chosen} /> : "its parent"} to <Sha value={head} /></> : edge ? <><Sha value={head} />, the edge of a shallow clone</> : "First commit"} {chosen && <button type="button" className="btn small" onClick={() => setParams({ base: null })}>Compare with parent</button>}</p></div></header>
          {base ? <Diff key={base + head} base={base} head={head} /> : edge ? <div className="flow"><Mark level="unverified"><b>What this commit changed is unknown</b></Mark><p>Its parent is not in this clone. This is not the first commit of the project, and the symbols in it were not necessarily added here.</p></div>
            : <p className="dim">This is the first commit, so there is nothing to compare it with.</p>}
        </div>
      </div>
    </div>
  );
}

interface Hotspot { path: string; churn: number; complexity: number; score: number; authors: number; last_changed: number; top_symbols: { id: string; complexity: number }[]; commits_considered: number; truncated: boolean }
function Hotspots() {
  const q = useApi<Hotspot[]>("/hotspots", { limit: 50 });
  return <Async q={q} what="hotspots">{(rows) => !rows.length ? <Empty title="No hotspots">No source file with functions has changed in the history considered.</Empty> : (
    <><p className="lead">Files that change often and are complex. From {plural(rows[0].commits_considered, "commit")}. A place to look first, not a defect.{rows[0].truncated && " Older commits were not counted."}</p>
      <table className="table"><thead><tr><th>File</th><th className="num">Commits</th><th className="num">Complexity</th><th>Commits times complexity</th><th className="num">Authors</th><th>Most complex in it</th><th>Last changed</th></tr></thead>
        <tbody>{rows.map((r) => <tr key={r.path}><td><SymbolLink id={r.path} /></td><td className="num">{r.churn}</td><td className="num">{r.complexity}</td>
          <td><span className="contrib"><span className="bar"><i style={{ width: `${(r.score / rows[0].score) * 100}%` }} /></span><span className="num">{fmtNum(r.score)}</span></span></td>
          <td className="num">{r.authors}</td><td><span className="inline-list">{r.top_symbols.map((s) => <SymbolLink key={s.id} id={s.id} nameOnly />)}</span></td><td><Time ts={r.last_changed} /></td></tr>)}</tbody></table></>
  )}</Async>;
}

interface Drift { mode: string; points: (TimelineRow & { violations: number })[]; current: Record<string, unknown>[]; introduced: { sha: string; ts: number; subject: string; violation: Record<string, unknown> }[];
  resolved: { sha: string; ts: number; subject: string; violation: Record<string, unknown> }[]; trend: Record<string, { start: number; end: number; change: number }> | null; commits_analyzed: number; truncated: boolean }
function DriftTab() {
  const q = useApi<Drift>("/drift", { limit: 100 });
  const flat = (xs: Drift["introduced"]) => xs.map((x) => { const { key: _k, ...v } = x.violation; return { sha: x.sha, ts: x.ts, ...v }; });
  return <Async q={q} what="architecture drift">{(d) => !d.points.length ? (d.truncated ? <Partial q={q}>No commit has been analysed yet.</Partial> : <Empty title="No history to measure">There are no commits yet.</Empty>) : (
    <>
      <p className="lead">{d.mode === "rules" ? `Today's layer rules, applied to ${plural(d.commits_analyzed, "past commit")}.` : `No layer rules are set, so only coupling is tracked, over ${plural(d.commits_analyzed, "commit")}. Add layers to .helix.yml to check boundaries.`}</p>
      {d.truncated && <Partial q={q}>Older trunk commits are not included, so "first" below is the oldest one examined. They are waiting for analysis, beyond the last 100, or missing from a shallow clone.</Partial>}
      {d.trend && <table className="table narrow"><thead><tr><th>Measure</th><th className="num">First</th><th className="num">Now</th><th className="num">Change</th></tr></thead>
        <tbody>{Object.entries(d.trend).filter(([k]) => k !== "violations" || d.mode === "rules").map(([k, v]) => <tr key={k}><td>{words(k)}</td><td className="num">{fmtNum(v.start)}</td><td className="num">{fmtNum(v.end)}</td><td className="num">{v.change > 0 ? "+" : ""}{fmtNum(v.change)}</td></tr>)}</tbody></table>}
      {d.mode === "rules" && <>
        <Section title="Violations now" count={d.current.length}>{d.current.length ? <Records rows={d.current.map(({ key: _k, ...v }) => v)} /> : <p className="dim">None of the rules is broken at this commit.</p>}</Section>
        {d.introduced.length > 0 && <Section title="Introduced" count={d.introduced.length}><Records rows={flat(d.introduced)} /></Section>}
        {d.resolved.length > 0 && <Section title="Resolved" count={d.resolved.length}><Records rows={flat(d.resolved)} /></Section>}
      </>}
    </>
  )}</Async>;
}

function CoChange() {
  const q = useApi<GEdge[]>("/cochange", { limit: 100 });
  return <Async q={q} what="co-changing files">{(rows) => !rows.length ? <Empty title="No files change together often enough">A pair is listed once it has changed in the same commit at least three times.</Empty> : (
    <><p className="lead">Of the commits that change the first file, the share that also change the second. Each direction is its own row. <Mark level="inferred">A correlation, not a dependency</Mark>{rows[0].attrs.truncated === true && " Older commits were not counted."}</p>
      <table className="table"><thead><tr><th>When this changes</th><th>This often does too</th><th className="num">Share</th><th>Evidence</th></tr></thead>
        <tbody>{rows.map((e, i) => <tr key={i}><td><SymbolLink id={e.src} /></td><td><SymbolLink id={e.dst} /></td><td className="num"><Value k="confidence" v={e.confidence} /></td><td className="dim">{e.evidence}</td></tr>)}</tbody></table></>
  )}</Async>;
}

type Tab = "commits" | "hotspots" | "drift" | "cochange";
export function TimelineView() {
  const { q: params } = useRoute();
  const tab = (params.get("tab") as Tab) || "commits";
  const [limit, setLimit] = useState(100);
  const q = useApi<TimelineRow[]>(tab === "commits" ? "/timeline" : null, { limit }, { keep: true });
  return (
    <div className="tabbed">
      <div className="tabs"><Choice label="Section" value={tab} onChange={(t) => setParams({ tab: t === "commits" ? null : t })} options={[["commits", "Commits"], ["hotspots", "Hotspots"], ["drift", "Architecture drift"], ["cochange", "Changes together"]]} /></div>
      {tab === "commits" ? <Async q={q} what="history">{(rows) => rows.length ? <Commits rows={rows} limit={limit} onLimit={setLimit} query={q} /> : <Empty title="No commits yet">Commit something in this repository and its history appears here.</Empty>}</Async>
        : <div className="page">{tab === "hotspots" ? <Hotspots /> : tab === "drift" ? <DriftTab /> : <CoChange />}</div>}
    </div>
  );
}
