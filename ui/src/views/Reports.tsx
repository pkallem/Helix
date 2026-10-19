import { useState } from "react";
import { useApi } from "../api";
import { CMD } from "../commands";
import { Async, Choice, Empty, Facts, Prose, Section, Split, SymbolLink, Time, plural, words } from "../components";
import { Glyph, Mark, TermMark, outcome, verdict } from "../epistemics";
import { href, useRoute } from "../router";
import { Basis, Interactions } from "../Verdict";
import type { RunResult, TestOutcome, Transaction, VerificationReport } from "../types";

const COLUMN: Record<string, string> = { base: "Base", a: "A alone", b: "B alone", combined: "A and B" };
const RANK = ["base", "a", "b", "combined"];
export function colName(l: string, txs: string[]): string {
  const again = /^(?:replay:(\w+)|(.+):rerun)$/.exec(l);
  if (again && COLUMN[again[1] ?? again[2]]) return `${COLUMN[again[1] ?? again[2]]}, again`;
  const m = /^(revert|replay):(.+)$/.exec(l);
  if (!m) return COLUMN[l] ?? words(l);
  const i = txs.indexOf(m[2]);
  const side = txs.length > 1 && i >= 0 ? "AB"[i] : m[2];
  return m[1] === "revert" ? `${side} reverted` : `${side} replayed`;
}

const full = (v?: string) => (v ? <code>{v}</code> : <span className="dim">not recorded</span>);

export interface MatrixRow { test: string; cells: (TestOutcome | undefined)[]; regression: boolean; bad: boolean }

export function matrix(r: VerificationReport): { runs: RunResult[]; rows: MatrixRow[] } {
  const rank = (l: string) => { const i = RANK.indexOf(l); return i < 0 ? RANK.length : i; };
  const runs = [...r.runs].sort((x, y) => rank(x.label) - rank(y.label));
  const maps = runs.map((x) => new Map(x.outcomes.map((o) => [o.node_id, o])));
  const tests = [...new Set([...r.regressions, ...runs.flatMap((x) => x.outcomes.map((o) => o.node_id))])];
  const rows = tests.map((test) => {
    const cells = maps.map((m) => m.get(test));
    return { test, cells, regression: r.regressions.includes(test), bad: cells.some((c) => c && !["passed", "skipped"].includes(c.outcome)) };
  });
  rows.sort((x, y) => Number(y.regression) - Number(x.regression) || Number(y.bad) - Number(x.bad) || x.test.localeCompare(y.test));
  return { runs, rows };
}

function Matrix({ r }: { r: VerificationReport }) {
  const { runs, rows } = matrix(r);
  const bad = rows.filter((x) => x.bad || x.regression);
  const [which, setWhich] = useState<"bad" | "all">(bad.length ? "bad" : "all");
  const [cap, setCap] = useState(100);
  const [open, setOpen] = useState<string | null>(null);
  if (!runs.length) return <p className="dim">No run was made.</p>;
  const shown = which === "bad" ? bad : rows;
  return (
    <>
      {rows.length > 0 && <div className="tools flat"><Choice label="Which tests" value={which} onChange={setWhich} options={[["bad", `Not passing (${bad.length})`], ["all", `All (${rows.length})`]]} /></div>}
      <div className="scroll-x" tabIndex={0}>
        <table className="table matrix">
          <thead>
            <tr><th>Test</th>{runs.map((x, i) => <th key={i}>{colName(x.label, r.tx_ids)}</th>)}</tr>
            <tr className="total"><th>Whole run</th>{runs.map((x, i) => (
              <td key={i}>{x.ok && !x.outcomes.length ? <Mark level="unverified" quiet title="No test ran here, so this column says nothing.">no tests</Mark> : <Mark level={x.ok ? "verified" : "failed"} quiet>{x.ok ? "passed" : "failed"}</Mark>}<span className="sub">{x.outcomes.filter((o) => o.outcome === "passed").length} of {x.outcomes.length} in {x.seconds.toFixed(1)}s</span></td>
            ))}</tr>
          </thead>
          <tbody>
            {shown.slice(0, cap).map((row) => {
              const msgs = row.cells.flatMap((c, i) => (c?.message ? [[colName(runs[i].label, r.tx_ids), c.message] as const] : []));
              return [
                <tr key={row.test} className={row.regression ? "regression" : ""}>
                  <th scope="row"><SymbolLink id={row.test} />{row.regression && <span className="sub">Fails only when combined</span>}
                    {msgs.length > 0 && <button type="button" className="btn small" aria-expanded={open === row.test} onClick={() => setOpen(open === row.test ? null : row.test)}>{open === row.test ? "Hide output" : "Show output"}</button>}</th>
                  {row.cells.map((c, i) => <td key={i}>{c ? <TermMark t={outcome(c.outcome)} quiet /> : <span className="dim">not run</span>}</td>)}
                </tr>,
                open === row.test && <tr key={row.test + "-out"}><td colSpan={runs.length + 1}>{msgs.map(([l, m]) => <div key={l}><b>{l}</b><pre className="code">{m}</pre></div>)}</td></tr>,
              ];
            })}
            {!shown.length && <tr><td colSpan={runs.length + 1} className="dim">{rows.length ? "Every test that ran passed." : "These runs reported no individual tests."}</td></tr>}
          </tbody>
        </table>
        {shown.length > cap && <button type="button" className="btn small" onClick={() => setCap(cap + 500)}>Show more ({shown.length - cap} not shown)</button>}
      </div>
    </>
  );
}

function Detail({ r, txs }: { r: VerificationReport; txs: Transaction[] }) {
  const v = verdict(r.verdict), notes = r.notes.filter((n) => !n.startsWith("basis:"));
  const name = (id: string) => { const t = txs.find((x) => x.id === id); return <a href={href("transactions", id)}>{t ? `${t.title} (${t.agent_id})` : id}</a>; };
  const boxes = [...new Set(r.runs.map((x) => x.sandbox).filter(Boolean))];
  const weak = boxes.filter((b) => /^bare|NOT enforced/.test(b));
  return (
    <>
      <header className="title"><div><h1>Verification of {plural(r.tx_ids.length, "transaction")}</h1><p className="dim"><code>{r.id}</code>, <Time ts={r.created_at} /></p></div><TermMark t={v} /></header>
      <p className="basis-line"><Basis r={r} /></p>
      {r.verdict === "verified_compatible" && <p className="lead">The {r.selected_tests} selected checks passed on the combination. This is evidence about what they cover and says nothing about the rest.</p>}
      {r.verdict === "verified_regression" && <p className="lead">{plural(r.regressions.length, "test")} failed on the combination and in no run of one side alone.</p>}
      {r.verdict === "unverified" && <p className="lead">The checks could not run, so nothing is known either way. The notes below say why.</p>}
      <Facts rows={[
        ...r.tx_ids.map((id, i) => [r.tx_ids.length > 1 ? `Side ${"AB"[i] ?? i + 1}` : "Transaction", name(id)] as [string, React.ReactNode]),
        ["Coverage", r.total_tests ? `${r.selected_tests} of ${r.total_tests} known tests selected` : `${r.selected_tests} tests selected`],
        ["Isolation", boxes.length ? <details key="i"><summary>{[...new Set(boxes.map((b) => b.split(":")[0]))].join(", ")}</summary>{boxes.map((b) => <p key={b} className="dim">{b}</p>)}</details> : "not reported"],
        ["Time", `${r.seconds.toFixed(1)}s`],
        ...(r.blamed_tx ? [["Singled out", <span key="x">{name(r.blamed_tx)} <span className="dim">by reverting one side at a time</span></span>] as [string, React.ReactNode]] : []),
      ]} />
      <Section title="Exactly what was tested">
        <table className="table narrow tested"><tbody>
          <tr><th scope="row">Base</th><td>{full(r.base_commit)}</td><td /></tr>
          {r.target_commit && <tr><th scope="row">Trunk</th><td>{full(r.target_commit)}</td><td /></tr>}
          {r.tx_ids.map((id, i) => {
            const tested = r.subject_commits?.[id], t = txs.find((x) => x.id === id);
            const moved = tested && t?.head_commit && t.head_commit !== tested && !["committed", "aborted"].includes(t.state);
            return <tr key={id}><th scope="row">{r.tx_ids.length > 1 ? `Side ${"AB"[i] ?? i + 1}` : "Transaction"}</th><td>{full(tested)}</td><td>{moved && <Mark level="suspected" title="This result does not cover the newer commit.">Changed since, now {t.head_commit!.slice(0, 8)}</Mark>}</td></tr>;
          })}
          <tr><th scope="row">Combined tree</th><td>{full(r.combined_tree)}</td><td className="dim">{r.combined_tree && "Git tree that was run"}</td></tr>
        </tbody></table>
      </Section>
      {weak.map((b) => <p key={b} className="banner">The isolation had gaps. {b}</p>)}
      <Section title="Test matrix"><Matrix key={r.id} r={r} /></Section>
      <Interactions rows={r.interactions} who={(id) => txs.find((x) => x.id === id)?.agent_id ?? (id === "main" ? "the trunk" : id)} />
      {r.textual_conflict_files.length > 0 && <Section title="Files Git could not merge" count={r.textual_conflict_files.length}><ul className="rows">{r.textual_conflict_files.map((f) => <li key={f}><SymbolLink id={f} /></li>)}</ul></Section>}
      {r.static_issues.length > 0 && <Section title="Found without running" count={r.static_issues.length}><ul className="clauses">{r.static_issues.map((s, i) => <li key={i}><Glyph level="detected" /> <Prose>{s}</Prose></li>)}</ul></Section>}
      {notes.length > 0 && <Section title="Notes" count={notes.length}><ul className="clauses">{notes.map((s, i) => <li key={i}><Prose>{s}</Prose></li>)}</ul></Section>}
      {r.runs.some((x) => x.log_tail) && <Section title="Logs">{r.runs.filter((x) => x.log_tail).map((x, i) => <details key={i}><summary>{colName(x.label, r.tx_ids)}, last lines</summary><pre className="code">{x.log_tail}</pre></details>)}</Section>}
    </>
  );
}

export function ReportsView() {
  const { arg } = useRoute();
  const q = useApi<VerificationReport[]>("/reports");
  const txs = useApi<Transaction[]>("/transactions");
  return (
    <Async q={q} what="reports">{(all) => {
      if (!all.length) return <Empty title="Nothing has been verified yet" command={CMD.verify}>Verification runs the relevant tests on the base, on each side alone and on the combination, and keeps the result here.</Empty>;
      const rows = [...all].sort((a, b) => b.created_at - a.created_at);
      const sel = arg ? rows.find((r) => r.id === arg) : rows[0];
      return <Split label="Verification reports" list={rows.map((r) => (
        <a key={r.id} data-row className="row" href={href("reports", r.id)} aria-current={r.id === sel?.id}>
          <span className="l1"><TermMark t={verdict(r.verdict)} /><Time ts={r.created_at} /></span>
          <span className="l2"><span>{r.tx_ids.map((i) => txs.data?.find((t) => t.id === i)?.agent_id ?? i).join(" and ")}</span><span>{plural(r.selected_tests, "test")}</span></span>
          <span className="l2"><Basis r={r} clip /></span>
        </a>
      ))} detail={sel ? <Detail r={sel} txs={txs.data ?? []} /> : <Empty title="This report is not in the store">{arg}</Empty>} />;
    }}</Async>
  );
}
