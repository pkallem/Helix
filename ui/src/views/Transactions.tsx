import { useMemo, useState } from "react";
import { post, useAction, useApi } from "../api";
import { CMD } from "../commands";
import { Async, Capped, Choice, Code, Confirm, Empty, Facts, Prose, Section, Sha, Split, SymbolLink, Time, words } from "../components";
import { Glyph, Mark, TermMark, assumptionStatus, source, type Level } from "../epistemics";
import { conflictTerm, isWitnessed } from "../coverage";
import { useLive } from "../live";
import { href, useRoute } from "../router";
import { Verdict } from "../Verdict";
import { QuotedMessage } from "../Witness";
import type { AckResult, CommitResult, Conflict, Notification, RGEvent, Transaction, TxDetail, TxState, WriteEntry } from "../types";

const DONE: TxState[] = ["committed", "aborted"];
const PATH: TxState[] = ["registered", "active", "proposed", "validating", "approved", "committed"];
const STOPS: Partial<Record<TxState, string>> = {
  needs_revision: "The agent has to change its patch before proposing again.",
  deferred: "Waiting for another transaction to finish.",
  escalated: "A person has to decide.",
  aborted: "Withdrawn. Its changes were not integrated.",
};

/**
 * The state, and for approvals what the approval rests on. One that no test backs gets its own shape,
 * border and words, so it can never be read as a tested one.
 */
export function State({ tx }: { tx: Pick<Transaction, "state" | "evidence"> }) {
  if (tx.state === "approved" || tx.state === "committed") {
    if (tx.evidence === "untested") return <Mark level="unverified" title="No test ran for this approval. It rests on analysis alone."><b>{words(tx.state)}, not tested</b></Mark>;
    if (tx.evidence === "suite_only") return <Mark level="partial" title="Tests passed, but none of them is known to run any of the changed code."><b>{words(tx.state)}, not exercised</b></Mark>;
    if (tx.evidence === "tested") return <span className={`state s-${tx.state}`} title="The selected checks passed, and at least one of them ran changed code. That is evidence, not proof."><Glyph level="verified" size={13} />{words(tx.state)}, checks passed</span>;
    return <span className={`state s-${tx.state} bare`} title="The record does not say whether tests ran."><i aria-hidden="true" />{words(tx.state)}, basis not recorded</span>;
  }
  return <span className={`state s-${tx.state}`}><i aria-hidden="true" />{words(tx.state)}</span>;
}

/** The normal path, with the current state on it. States off the path are named beside it. */
function Track({ tx }: { tx: Transaction }) {
  const s = tx.state;
  const at = PATH.indexOf(s);
  return (
    <div className="track-wrap">
      <ol className="track-states" aria-label="Transaction states">
        {PATH.map((p, i) => <li key={p} className={i === at ? "now" : ""} aria-current={i === at ? "step" : undefined}>{words(p)}</li>)}
      </ol>
      {STOPS[s] && <p className="stop"><State tx={tx} /> {STOPS[s]}</p>}
    </div>
  );
}

/** Declared against observed: the gap between the two is what a reviewer needs to see. */
export function mergeWrites(intended: WriteEntry[], actual: WriteEntry[]) {
  const ids = [...new Set([...actual, ...intended].map((w) => w.symbol_id))];
  return ids.map((id) => {
    const i = intended.find((w) => w.symbol_id === id), a = actual.find((w) => w.symbol_id === id);
    return { id, i, a, gap: a && !i ? "Not declared" : i && !a ? "Not written yet" : "" };
  });
}

/** Events name their transactions in several fields, depending on the type. */
export const concerns = (e: RGEvent, id: string) =>
  e.ref === id || [e.data.tx, e.data.tx_id, e.data.tx_a, e.data.tx_b].includes(id) || (Array.isArray(e.data.tx_ids) && e.data.tx_ids.includes(id));

function eventText(e: RGEvent): string {
  const d = e.data;
  const s = (k: string) => (typeof d[k] === "string" || typeof d[k] === "number" ? String(d[k]) : "");
  if (e.type === "tx.state") { const from = s("from") || s("old"), to = s("to") || s("state") || s("new"); return `${from ? words(from) + " to " : ""}${to ? words(to) : "State changed"}${s("reason") ? `: ${s("reason")}` : ""}`; }
  return s("message") || s("title") || s("error") || s("reason") || s("status") || s("verdict") || words(e.type.replace(/\./g, " "));
}

export function EventLog({ events, dropped }: { events: RGEvent[]; dropped?: number }) {
  if (!events.length) return <p className="dim">No events yet.</p>;
  return (
    <ul className="log">
      <Capped items={[...events].reverse()} cap={30} noun="event" render={(e) => (
        <li key={e.seq}><span className="num dim">{e.seq}</span><code>{e.type}</code><span className="grow">{eventText(e)}</span><Time ts={e.ts} /></li>
      )} />
      {!!dropped && <li className="dim">{dropped} older events are not kept on this page.</li>}
    </ul>
  );
}

/** A notice is some sentences and then, when the code is known, the changed lines. */
export function splitNotice(message: string): { text: string[]; code: string[] } {
  const lines = message.split("\n"), at = lines.indexOf("Changed code:");
  return { text: (at < 0 ? lines : lines.slice(0, at)).filter((l) => l.trim()), code: at < 0 ? [] : lines.slice(at + 1) };
}

/** `quote`: the message may contain a generated test, so none of it gets markup. */
export function Notice({ n, quote }: { n: Notification; quote?: boolean }) {
  if (quote) return (
    <div className="notice">
      <QuotedMessage text={n.message} />
      {n.action && <p className="step"><b>Do next</b><span>{n.action}</span></p>}
    </div>
  );
  const { text, code } = splitNotice(n.message);
  return (
    <div className="notice">
      {text.map((l, i) => <p key={i}><Prose>{l}</Prose></p>)}
      {code.length > 0 && <figure><figcaption>Changed code</figcaption><pre className="code" tabIndex={0}>{code.map((l, i) => <span key={i} className={l.startsWith("-") ? "gone" : undefined}>{l + "\n"}</span>)}</pre></figure>}
      {n.action && <p className="step"><b>Do next</b><span><Prose>{n.action}</Prose></span></p>}
    </div>
  );
}

/** The list shortens when a notice goes, which can leave the answer outside the visible part. */
const reveal = (el: HTMLElement | null) => el?.scrollIntoView?.({ block: "nearest" });

/** Stays mounted when the last notice goes, so that the answer to an acknowledgement is not lost with it. */
function Notes({ items, conflicts }: { items: Notification[]; conflicts: Conflict[] }) {
  // A message about a conflict this page does not know could quote anything, so it is treated the same way.
  const quote = (n: Notification) => { const c = conflicts.find((x) => x.id === n.conflict_id); return !!n.conflict_id && (!c || isWitnessed(c)); };
  const ack = useAction((id: string) => post<AckResult>(`/notifications/${encodeURIComponent(id)}/ack`));
  const lv: Record<string, Level> = { critical: "detected", warning: "suspected" };
  const gone = ack.data?.status === "already_resolved";
  if (!items.length && !gone && !ack.error) return null;
  return (
    <Section title="Messages to the agent" count={items.length}>
      {gone && <p className="banner" role="status" ref={reveal}>That message was withdrawn before you acknowledged it, because the situation it described has passed. Nothing is left to do for it.{items.length > 0 && " The messages below are current."}</p>}
      {ack.error && <p className="banner" role="alert">{ack.error.message}</p>}
      <ul className="notes">{items.map((n) => (
        <li key={n.id} className={n.acknowledged ? "acked" : ""}>
          <div className="meta">{lv[n.severity] ? <Mark level={lv[n.severity]} title={`Severity: ${n.severity}`}>{words(n.severity)}</Mark> : <span className="dim">{words(n.severity)}</span>}<Time ts={n.created_at} />
            {n.conflict_id && <a href={href("conflicts", n.conflict_id)}>Open the conflict</a>}</div>
          <Notice n={n} quote={quote(n)} />
          {n.acknowledged ? <span className="dim">Acknowledged</span>
            : <button type="button" className="btn small" disabled={ack.isPending} onClick={() => ack.mutate(n.id)}>Acknowledge</button>}
        </li>
      ))}</ul>
    </Section>
  );
}

/** An answered commit request is not always a commit, so the two outcomes never share a heading. */
export function CommitOutcome({ r }: { r: CommitResult }) {
  return r.committed
    ? <p className="banner" role="status"><b>Landed on the trunk.</b> <Prose>{r.message}</Prose></p>
    : <p className="banner" role="status"><b>Not integrated. The commit was sent back.</b> <Prose>{r.message}</Prose></p>;
}

function Detail({ id, titles }: { id: string; titles: Map<string, string> }) {
  const q = useApi<TxDetail>(`/transactions/${encodeURIComponent(id)}`, {}, { staleTime: 2_000 });
  const live = useLive();
  const act = useAction(({ verb, body }: { verb: string; body?: unknown }) => post<Transaction | CommitResult>(`/transactions/${encodeURIComponent(id)}/${verb}`, body ?? {}));
  const events = useMemo(() => live.events.filter((e) => concerns(e, id)), [live.events, id]);
  return (
    <Async q={q} what="transaction">{({ transaction: t, conflicts, notifications, reports }) => {
      const over = DONE.includes(t.state);
      const writes = mergeWrites(t.intended_writes, t.actual_writes);
      const run = (verb: string, label: string) => (
        <button type="button" className="btn" disabled={act.isPending} onClick={() => act.mutate({ verb })}>{act.isPending && act.variables?.verb === verb ? `${label}, running` : label}</button>
      );
      return (
        <>
          <header className="title"><div><h1>{t.title}</h1><p className="dim">{t.agent_id}, revision {t.revision}, <code>{t.id}</code></p></div><State tx={t} /></header>
          <Track tx={t} />
          {t.decision_reason && <p className="reason"><Prose>{t.decision_reason}</Prose></p>}
          {!over && (
            <div className="actions">
              {run("observe", "Re-read worktree")}{run("rebase", "Rebase on trunk")}
              <button type="button" className="btn" disabled={act.isPending || t.state === "approved"} onClick={() => act.mutate({ verb: "propose", body: { verify: true } })}>{act.isPending && act.variables?.verb === "propose" ? "Propose, checking" : "Propose"}</button>
              <Confirm label="Commit" disabled={act.isPending || t.state !== "approved"} title="Commit this transaction?" onConfirm={() => act.mutate({ verb: "commit" })}
                body={<>{t.evidence !== "tested" && <p>{t.evidence === "suite_only" ? <Mark level="partial"><b>Tests passed, but none is known to run any changed code</b></Mark> : <Mark level="unverified"><b>{t.evidence === "untested" ? "No test ran for this approval" : "Nothing records whether tests ran"}</b></Mark>}</p>}<p>This integrates {t.agent_id}'s patch into the target branch and rechecks every other open transaction. If the trunk moved, the patch is validated again first and can be sent back.</p></>} />
              <Confirm danger label="Abort" disabled={act.isPending} title="Abort this transaction?" reason="Reason, shown to the agent" onConfirm={(reason) => act.mutate({ verb: "abort", body: { reason } })}
                body={<p>The transaction ends without being integrated.</p>} />
            </div>
          )}
          {act.error && <p className="banner" role="alert">{act.error.message}</p>}
          {act.data && "committed" in act.data && <CommitOutcome r={act.data} />}
          <Notes items={notifications} conflicts={conflicts} />
          {conflicts.length > 0 && (
            <Section title="Conflicts" count={conflicts.length}>
              <ul className="rows">{conflicts.map((c) => {
                const other = c.tx_a === t.id ? c.tx_b : c.tx_a;
                return <li key={c.id}><a href={href("conflicts", c.id)}>{c.first_seen_by === "witness" ? "Generated test fails" : words(c.kind)} with {titles.get(other) ?? (other === "main" ? "trunk" : other)}</a><TermMark t={conflictTerm(c)} /></li>;
              })}</ul>
            </Section>
          )}
          <div className="cols">
            <Section title="Writes" count={writes.length}>
              {writes.length ? (
                <table className="table"><thead><tr><th>Symbol</th><th>Change</th><th>Known by</th><th>Declared or done</th></tr></thead>
                  <tbody>{writes.map(({ id: s, i, a, gap }) => {
                    const w = a ?? i!;
                    return <tr key={s}><td><SymbolLink id={s} /></td><td>{w.change ? words(w.change) : <span className="dim">not stated</span>}</td><td><TermMark t={source(w.source)} confidence={w.confidence} quiet /></td><td className={gap === "Not declared" ? "strong" : "dim"}>{gap || "Both"}</td></tr>;
                  })}</tbody></table>
              ) : <p className="dim">Nothing declared or written yet.</p>}
            </Section>
            <Section title="Reads" count={t.read_set.length}>
              {t.read_set.length ? (
                <ul className="rows"><Capped items={t.read_set} cap={25} noun="read" render={(r) => <li key={r.symbol_id}><SymbolLink id={r.symbol_id} /><TermMark t={source(r.source)} confidence={r.confidence} quiet /></li>} /></ul>
              ) : <p className="dim">No reads recorded.</p>}
            </Section>
          </div>
          <Section title="Assumptions" count={t.assumptions.length}>
            {t.assumptions.length ? (
              <ul className="assumptions">{t.assumptions.map((a) => (
                <li key={a.id}>
                  <p><Prose>{a.statement}</Prose></p>
                  <div className="meta"><TermMark t={assumptionStatus(a.status)} /><TermMark t={source(a.source)} confidence={a.confidence} quiet /><span className="dim">{words(a.kind)}</span><SymbolLink id={a.symbol_id} /></div>
                  {a.check && <details><summary>Executable check</summary><Code text={a.check} /></details>}
                </li>
              ))}</ul>
            ) : <p className="dim">No assumptions recorded. Conflicts that depend on behaviour are harder to find without them.</p>}
          </Section>
          {reports.length > 0 && (
            <Section title="Verification" count={reports.length}>
              <ul className="rows">{reports.map((r) => <li key={r.id}><a href={href("reports", r.id)}>{r.id}</a><Verdict r={r} /><span className="dim"><Time ts={r.created_at} /></span></li>)}</ul>
            </Section>
          )}
          <Section title="Particulars">
            {t.objective && <p className="prose">{t.objective}</p>}
            <Facts rows={[
              ["Base", <Sha key="b" value={t.base_commit} />], ["Head", <Sha key="h" value={t.head_commit} />], ["Branch", t.branch ?? "none"],
              ["Worktree", t.worktree ? <code key="w">{t.worktree}</code> : "none"],
              ["Depends on", t.depends_on.length ? t.depends_on.map((d) => <a key={d} href={href("transactions", d)}>{titles.get(d) ?? d} </a>) : "nothing"],
              ["Priority", String(t.priority)],
              ["Tests", t.validation_tests.length ? t.validation_tests.map((v) => <SymbolLink key={v} id={v} />) : "none named"],
              ["Constraints", t.constraints.join("; ") || "none stated"], ["Expected", t.expected_behavior.join("; ") || "not stated"],
              ["Updated", <Time key="t" ts={t.updated_at} />],
            ]} />
          </Section>
          <Section title="Events" count={events.length}><EventLog events={events} /></Section>
        </>
      );
    }}</Async>
  );
}

export function TransactionsView() {
  const { arg } = useRoute();
  const q = useApi<Transaction[]>("/transactions");
  const live = useLive();
  const [show, setShow] = useState<"open" | "all">("all");
  const [tab, setTab] = useState<"tx" | "events">("tx");
  return (
    <Async q={q} what="transactions">{(all) => {
      if (!all.length) return (
        <Empty title="No transactions yet" command={CMD.register}>A transaction records what one agent reads, writes and assumes. Register one per agent.</Empty>
      );
      const titles = new Map(all.map((t) => [t.id, t.title]));
      const rows = all.filter((t) => show === "all" || !DONE.includes(t.state)).sort((a, b) => Number(DONE.includes(a.state)) - Number(DONE.includes(b.state)) || b.updated_at - a.updated_at);
      const id = arg ?? rows[0]?.id;
      return (
        <Split label="Transactions" list={
          <>
            <div className="tools">
              <Choice label="What to list" value={tab} onChange={setTab} options={[["tx", "Transactions"], ["events", "All events"]]} />
              {tab === "tx" && <Choice label="Which transactions" value={show} onChange={setShow} options={[["all", "All"], ["open", "Open"]]} />}
            </div>
            {tab === "events" ? <div className="pad"><EventLog events={live.events} dropped={live.dropped} /></div> : rows.map((t) => (
              <a key={t.id} data-row className="row" href={href("transactions", t.id)} aria-current={t.id === id}>
                <span className="l1"><b>{t.title}</b><State tx={t} /></span>
                <span className="l2"><span>{t.agent_id}</span><span>{t.read_set.length} read, {(t.actual_writes.length || t.intended_writes.length)} {t.actual_writes.length ? "written" : "planned"}</span><Time ts={t.updated_at} /></span>
              </a>
            ))}
            {tab === "tx" && !rows.length && <p className="dim pad">No open transactions.</p>}
          </>
        } detail={id ? <Detail key={id} id={id} titles={titles} /> : null} />
      );
    }}</Async>
  );
}
