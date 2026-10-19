import { useMemo, useState, type ReactNode } from "react";
import { post, useAction, useApi } from "../api";
import { CMD } from "../commands";
import { Async, Capped, Code, Empty, Prose, Section, Split, SymbolLink, Time, splitId, words } from "../components";
import { Confidence, Mark, TermMark, assumptionStatus, conflictStatus, source } from "../epistemics";
import { go, href, useRoute } from "../router";
import type { Conflict, ConflictStatus, Signal, Transaction, VerificationReport } from "../types";
import { conflictNotes, conflictTerm, isWitnessed, tracedRun } from "../coverage";
import { Interactions, Verdict } from "../Verdict";
import { WitnessEvidence } from "../Witness";
import { State } from "./Transactions";

const ORDER: ConflictStatus[] = ["verified_regression", "detected", "suspected", "unverified", "verified_compatible", "resolved"];

const Pct = ({ v }: { v: number }) => <span className="num">{v.toFixed(2)}</span>;

/** value x weight, on one common scale, so the reader sees which signal carries the ranking. */
export function Signals({ signals }: { signals: Signal[] }) {
  const rows = [...signals].sort((a, b) => Math.abs(b.value * b.weight) - Math.abs(a.value * a.weight));
  const max = Math.max(...rows.map((s) => Math.abs(s.value * s.weight)), 1e-9);
  return (
    <table className="table signals">
      <thead><tr><th>Signal</th><th>Contribution</th><th className="num">Value</th><th className="num">Weight</th></tr></thead>
      <tbody>{rows.map((s, i) => {
        const c = s.value * s.weight;
        return (
          <tr key={i}>
            <td><b>{s.name === "witness" ? "Generated test" : words(s.name)}</b>{s.explanation && <span className="sub">{s.name === "witness" ? s.explanation : <Prose>{s.explanation}</Prose>}</span>}</td>
            <td><span className="contrib"><span className="bar"><i style={{ width: `${(Math.abs(c) / max) * 100}%` }} /></span><span className="num">{c.toFixed(2)}</span></span></td>
            <td className="num">{s.value.toFixed(2)}</td><td className="num">{s.weight.toFixed(2)}</td>
          </tr>
        );
      })}</tbody>
    </table>
  );
}

function Side({ role, tx, id, symbols, mode }: { role: string; tx?: Transaction; id: string; symbols: string[]; mode: "write" | "read" }) {
  const entries = tx ? (mode === "write" ? [...tx.actual_writes, ...tx.intended_writes] : [...tx.read_set, ...tx.actual_writes, ...tx.intended_writes]) : [];
  const seen = new Set<string>();
  const rows = entries.filter((e) => symbols.includes(e.symbol_id) && !seen.has(e.symbol_id) && seen.add(e.symbol_id));
  return (
    <div className="side-box">
      <p className="dim">{role}</p>
      <h3>{tx ? <a href={href("transactions", tx.id)}>{tx.title}</a> : id === "main" ? "Trunk" : id}</h3>
      {tx ? <p className="who">{tx.agent_id} <State tx={tx} /></p> : <p className="dim">{id === "main" ? "Already integrated" : "This transaction is not in the list"}</p>}
      <ul className="rows">{rows.map((e) => (
        <li key={e.symbol_id}><SymbolLink id={e.symbol_id} nameOnly />
          <span>{"change" in e && e.change ? words(e.change) : mode === "read" ? "Reads" : "Writes"}</span><TermMark t={source(e.source)} confidence={e.confidence} quiet /></li>
      ))}</ul>
      {tx && symbols.length > 0 && !rows.length && <p className="dim">No {mode === "write" ? "write" : "read"} of the affected symbols is recorded.</p>}
    </div>
  );
}

function Detail({ c, txs }: { c: Conflict; txs: Map<string, Transaction> }) {
  const a = txs.get(c.tx_a), b = txs.get(c.tx_b);
  const assumptions = [a, b].flatMap((t) => t?.assumptions ?? []).filter((x) => c.assumption_ids.includes(x.id));
  const missing = c.assumption_ids.filter((i) => !assumptions.some((x) => x.id === i));
  const ids = [c.tx_a, c.tx_b].filter((t) => t !== "main");
  const run = useAction(() => post<VerificationReport>("/verify", { tx_ids: ids }), (r) => { if (r?.id) go("reports", r.id); });
  const reports = useApi<VerificationReport[]>("/reports");
  const mine = (reports.data ?? []).filter((r) => r.tx_ids.length === ids.length && ids.every((i) => r.tx_ids.includes(i)));
  const st = conflictTerm(c), traced = tracedRun(c, reports.data ?? []), notes = conflictNotes(c), witness = c.first_seen_by === "witness";
  const who = (id: string) => txs.get(id)?.agent_id ?? (id === "main" ? "the trunk" : id);
  const caveat: Partial<Record<ConflictStatus, string>> = {
    suspected: isWitnessed(c) ? "Nothing but generated tests has failed. That is advice and blocks nothing." : "Signals only. No run has confirmed it.",
    verified_compatible: c.cleared ? undefined : st.title,
    unverified: "Verification could not run, so this is still open.",
  };
  return (
    <>
      <header className="title"><div><h1>{words(c.kind)}{c.symbols[0] ? <> on <span className="mono">{splitId(c.symbols[0]).name}</span></> : null}</h1></div><TermMark t={st} /></header>
      <p className="lead">{witness ? c.explanation : <Prose>{c.explanation || "The server gave no explanation."}</Prose>}</p>
      {notes.map((n) => <p key={n}>{n}</p>)}
      {caveat[c.status] && <p className="dim">{caveat[c.status]}</p>}
      <div className={`versus lv-${st.level}`}>
        <Side role={witness ? "One change" : "Changes it"} tx={a} id={c.tx_a} symbols={c.symbols} mode="write" />
        <div className="stake">
          <p className="dim">{assumptions.length === 1 ? "Assumption at stake" : "Assumptions at stake"}</p>
          {assumptions.map((x) => (
            <blockquote key={x.id}><p>{x.statement}</p>
              <div className="meta"><TermMark t={assumptionStatus(x.status)} /><TermMark t={source(x.source)} confidence={x.confidence} quiet /></div>
              {x.check && <details><summary>Executable check</summary><Code text={x.check} /></details>}
            </blockquote>
          ))}
          {missing.map((m) => <p key={m} className="dim">Assumption <code>{m}</code> is no longer in either transaction.</p>)}
          {!c.assumption_ids.length && <p>{witness ? "No recorded assumption or symbol is involved. The test fails on the combination as a whole." : "No recorded assumption is involved. The conflict comes from the symbols both sides touch."}</p>}
        </div>
        <Side role={witness ? "The other change" : c.kind === "write_write" || c.kind === "textual" ? "Changes it too" : "Relies on it"} tx={b} id={c.tx_b} symbols={c.symbols} mode="read" />
      </div>
      <div className="next">
        <div><h3>Suggested action</h3><p><Prose>{c.suggested_action || "None given."}</Prose></p></div>
        <button type="button" className="btn primary" disabled={run.isPending || !ids.length} onClick={() => run.mutate(undefined)}>{run.isPending ? "Running checks" : mine.length ? "Verify again" : "Verify the combination"}</button>
      </div>
      {run.error && <p className="banner" role="alert">{run.error.message}</p>}
      {mine.length > 0 && <ul className="rows">{mine.map((r) => <li key={r.id}><a href={href("reports", r.id)}>Report {r.id}</a><Verdict r={r} /><span className="dim"><Time ts={r.created_at} /></span></li>)}</ul>}
      {traced && <Interactions rows={traced.rows} who={who} run={traced.report.id} />}
      <WitnessEvidence c={c} />
      <Section title="Why it was raised" count={c.signals.length} aside={<span className="dim">Ranking score <Pct v={c.risk} />, not a probability</span>}>
        {c.signals.length ? <Signals signals={c.signals} /> : <p className="dim">No signals were recorded.</p>}
      </Section>
      <div className="cols">
        <Section title="Symbols involved" count={c.symbols.length}><ul className="rows">{c.symbols.map((s) => <li key={s}><SymbolLink id={s} /></li>)}</ul></Section>
        <Section title="Reached downstream" count={c.affected.length} aside={c.symbols.length ? <a href={href("impact", null, { ids: JSON.stringify(c.symbols) })}>Trace impact</a> : undefined}>
          {c.affected.length ? <ul className="rows"><Capped items={c.affected} cap={15} noun="symbol" render={(i) => <li key={i.symbol_id}><SymbolLink id={i.symbol_id} /><Confidence value={i.confidence} /></li>} /></ul> : <p className="dim">No downstream symbols recorded.</p>}
        </Section>
      </div>
      {c.suggested_tests.length > 0 && <Section title="Suggested tests" count={c.suggested_tests.length}><ul className="rows">{c.suggested_tests.map((t) => <li key={t}><SymbolLink id={t} /></li>)}</ul></Section>}
    </>
  );
}

export function ConflictsView() {
  const { arg } = useRoute();
  const q = useApi<Conflict[]>("/conflicts");
  const tx = useApi<Transaction[]>("/transactions");
  const [status, setStatus] = useState<"" | ConflictStatus>("");
  const txs = useMemo(() => new Map((tx.data ?? []).map((t) => [t.id, t])), [tx.data]);
  const who = (id: string): ReactNode => txs.get(id)?.agent_id ?? (id === "main" ? "trunk" : id);
  return (
    <Async q={q} what="conflicts">{(all) => {
      if (!all.length) return tx.data?.length
        ? <Empty title="No conflicts recorded" command={CMD.propose}>Nothing has been raised between the registered transactions so far. That covers only what the agents declared and what analysis could see. Propose a transaction to check it again.</Empty>
        : <Empty title="No conflicts recorded" command={CMD.register}>Conflicts are found between transactions, and none are registered yet.</Empty>;
      const rows = all.filter((c) => !status || c.status === status).sort((x, y) => ORDER.indexOf(x.status) - ORDER.indexOf(y.status) || y.risk - x.risk);
      const sel = arg ? all.find((c) => c.id === arg) : rows[0];
      return (
        <Split label="Conflicts" list={
          <>
            <div className="tools"><select aria-label="Filter by status" value={status} onChange={(e) => setStatus(e.target.value as ConflictStatus)}>
              <option value="">All statuses ({all.length})</option>
              {ORDER.map((s) => { const n = all.filter((c) => c.status === s).length; return n ? <option key={s} value={s}>{conflictStatus(s).label} ({n})</option> : null; })}
            </select></div>
            {rows.map((c) => (
              <a key={c.id} data-row className="row" href={href("conflicts", c.id)} aria-current={c.id === sel?.id}>
                <span className="l1"><TermMark t={conflictTerm(c)} /><span className="num dim" title="Ranking score, not a probability">{c.risk.toFixed(2)}</span></span>
                <span className="l1"><b>{words(c.kind)}</b> <span className="mono clip">{c.symbols[0] ? splitId(c.symbols[0]).name : ""}</span></span>
                <span className="l2"><span>{who(c.tx_a)} {c.first_seen_by === "witness" ? "and" : "against"} {who(c.tx_b)}{isWitnessed(c) && ", generated test"}</span><Time ts={c.updated_at} /></span>
              </a>
            ))}
            {!rows.length && <p className="dim pad">No conflict has this status.</p>}
          </>
        } detail={sel ? <Detail key={sel.id} c={sel} txs={txs} /> : arg ? <Empty title="This conflict is not in the store"><Mark level="unverified">{arg}</Mark></Empty> : null} />
      );
    }}</Async>
  );
}
