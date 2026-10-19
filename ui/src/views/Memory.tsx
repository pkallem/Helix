import { useState, type FormEvent } from "react";
import { post, useAction, useApi } from "../api";
import { CMD } from "../commands";
import { Async, Confirm, Empty, Facts, Prose, Section, Sha, Split, SymbolLink, SymbolSearch, Time, words } from "../components";
import { Mark, TermMark, memoryStatus, provenance } from "../epistemics";
import { go, href, useRoute } from "../router";
import type { MemoryEntry } from "../types";

const KINDS = ["decision", "pattern", "responsibility", "api_contract", "constraint", "attempt", "fix", "failure", "test", "convention"];
const EVIDENCE = ["commit", "symbol", "test_run", "file", "human", "conflict"];
const RANK: Record<string, number> = { stale: 0, suspect: 1, fresh: 2, retired: 3 };

function EvidenceRef({ kind, r }: { kind: string; r: string }) {
  if (kind === "symbol" || kind === "file") return <SymbolLink id={r} />;
  if (kind === "commit") return <Sha value={r} />;
  if (kind === "conflict") return <a href={href("conflicts", r)}>{r}</a>;
  if (kind === "test_run" && r.startsWith("vr_")) return <a href={href("reports", r)}>{r}</a>;
  return <span>{r}</span>;
}

function Detail({ m }: { m: MemoryEntry }) {
  const retire = useAction((reason: string) => post(`/memory/${encodeURIComponent(m.id)}/retire`, { reason }));
  return (
    <>
      <header className="title"><div><h1>{m.title}</h1><p className="dim">{words(m.kind)}{m.author && `, by ${m.author}`}</p></div><TermMark t={memoryStatus(m.status)} /></header>
      {m.stale_reason && <p className="reason"><Prose>{m.stale_reason}</Prose></p>}
      <p className="prose pre">{m.body}</p>
      <Facts rows={[["Known by", <TermMark key="p" t={provenance(m.provenance)} />], ["Applies when", m.applies_when || "not stated"], ["Written at", <Sha key="c" value={m.commit} />],
        ["Written", <Time key="w" ts={m.created_at} />], ["Last checked", <Time key="l" ts={m.last_checked} />]]} />
      <Section title="Evidence" count={m.evidence.length}><ul className="rows">{m.evidence.map((e, i) => <li key={i}><span className="dim">{words(e.kind)}</span><EvidenceRef kind={e.kind} r={e.ref} /><span>{e.detail}</span></li>)}</ul></Section>
      <Section title="Symbols it describes" count={Object.keys(m.symbols).length}>
        {Object.keys(m.symbols).length ? <ul className="rows">{Object.keys(m.symbols).map((s) => <li key={s}><SymbolLink id={s} /></li>)}</ul>
          : <p><Mark level="unverified">No symbol is attached, so staleness cannot be detected</Mark></p>}
      </Section>
      {m.status !== "retired" && <div className="actions"><Confirm danger label="Retire" title="Retire this entry?" reason="Why it no longer holds" onConfirm={(r) => retire.mutate(r)} disabled={retire.isPending}
        body={<p>Agents stop receiving it. The entry and your reason stay on record.</p>} /></div>}
      {retire.error && <p className="banner" role="alert">{retire.error.message}</p>}
    </>
  );
}

function Add({ onDone }: { onDone: () => void }) {
  const [f, setF] = useState({ kind: "decision", title: "", body: "", applies_when: "", author: "" });
  const [ev, setEv] = useState({ kind: "commit", ref: "", detail: "" });
  const [symbols, setSymbols] = useState<string[]>([]);
  const add = useAction(() => post<MemoryEntry>("/memory", { ...f, evidence: [ev], symbols: Object.fromEntries(symbols.map((s) => [s, ""])) }), (m) => { onDone(); if (m?.id) go("memory", m.id); });
  const field = (k: keyof typeof f) => ({ value: f[k], onChange: (e: { target: { value: string } }) => setF({ ...f, [k]: e.target.value }) });
  return (
    <form className="form" onSubmit={(e: FormEvent) => { e.preventDefault(); add.mutate(undefined); }}>
      <header className="title"><h1>Add to memory</h1></header>
      <label className="field">Kind<select {...field("kind")}>{KINDS.map((k) => <option key={k} value={k}>{words(k)}</option>)}</select></label>
      <label className="field">Title<input required {...field("title")} autoFocus /></label>
      <label className="field">What to remember<textarea required rows={4} {...field("body")} /></label>
      <label className="field">Applies when<input {...field("applies_when")} /></label>
      <label className="field">Author<input {...field("author")} /></label>
      <fieldset><legend>Evidence, required</legend>
        <div className="inline"><select aria-label="Evidence kind" value={ev.kind} onChange={(e) => setEv({ ...ev, kind: e.target.value })}>{EVIDENCE.map((k) => <option key={k} value={k}>{words(k)}</option>)}</select>
          <input required aria-label="Evidence reference" placeholder="Commit, test, path or name" value={ev.ref} onChange={(e) => setEv({ ...ev, ref: e.target.value })} /></div>
        <label className="field">What it shows<input value={ev.detail} onChange={(e) => setEv({ ...ev, detail: e.target.value })} /></label>
      </fieldset>
      <fieldset><legend>Symbols it describes</legend>
        <SymbolSearch onPick={(s) => setSymbols((x) => (x.includes(s) ? x : [...x, s]))} label="Attach a symbol" placeholder="Attach a symbol" />
        <ul className="chips">{symbols.map((s) => <li key={s}><code>{s}</code><button type="button" aria-label={`Remove ${s}`} onClick={() => setSymbols(symbols.filter((x) => x !== s))}>Remove</button></li>)}</ul>
        <p className="dim">The entry is marked stale when one of these changes.</p>
      </fieldset>
      {add.error && <p className="banner" role="alert">{add.error.message}</p>}
      <div className="actions"><button className="btn primary" disabled={add.isPending}>Add entry</button><button type="button" className="btn" onClick={onDone}>Cancel</button></div>
    </form>
  );
}

export function MemoryView() {
  const { arg } = useRoute();
  const q = useApi<MemoryEntry[]>("/memory", { include_stale: true, limit: 2000 });
  const [text, setText] = useState("");
  const [status, setStatus] = useState("");
  const [adding, setAdding] = useState(false);
  return (
    <Async q={q} what="memory">{(all) => {
      if (!all.length && !adding) return <Empty title="Nothing remembered yet" command={CMD.memory}>Memory holds decisions, constraints and past failures. Each entry needs evidence and is marked stale when the code it describes changes. <button type="button" className="btn" onClick={() => setAdding(true)}>Add an entry here</button></Empty>;
      const t = text.toLowerCase();
      const rows = all.filter((m) => (!status || m.status === status) && (!t || `${m.title} ${m.body} ${Object.keys(m.symbols).join(" ")}`.toLowerCase().includes(t)))
        .sort((a, b) => (RANK[a.status] ?? 9) - (RANK[b.status] ?? 9) || b.created_at - a.created_at);
      const sel = arg ? all.find((m) => m.id === arg) : rows[0];
      return <Split label="Memory" list={
        <>
          <div className="tools"><input type="search" aria-label="Filter memory" placeholder="Filter memory" value={text} onChange={(e) => setText(e.target.value)} />
            <select aria-label="Filter by status" value={status} onChange={(e) => setStatus(e.target.value)}><option value="">All ({all.length})</option>{Object.keys(RANK).map((s) => <option key={s} value={s}>{memoryStatus(s).label} ({all.filter((m) => m.status === s).length})</option>)}</select>
            <button type="button" className="btn" onClick={() => setAdding(true)}>Add</button></div>
          {rows.map((m) => (
            <a key={m.id} data-row className="row" href={href("memory", m.id)} aria-current={!adding && m.id === sel?.id} onClick={() => setAdding(false)}>
              <span className="l1"><b>{m.title}</b></span>
              <span className="l2"><TermMark t={memoryStatus(m.status)} quiet /><span>{words(m.kind)}</span><Time ts={m.created_at} /></span>
            </a>
          ))}
          {!rows.length && <p className="dim pad">No entry matches.</p>}
        </>
      } detail={adding ? <Add onDone={() => setAdding(false)} /> : sel ? <Detail key={sel.id} m={sel} /> : arg ? <Empty title="This entry is not in memory">{arg}</Empty> : null} />;
    }}</Async>
  );
}
