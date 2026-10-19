import { useEffect, useRef } from "react";
import { useApi } from "./api";
import { Async, Capped, Code, Facts, Section, SignatureView, SymbolLink, plural, rowKeys, splitId, words } from "./components";
import { Confidence, Mark, TermMark, conflictStatus, memoryStatus, provenance } from "./epistemics";
import { href, openSymbol } from "./router";
import { Lineage } from "./Lineage";
import type { Conflict, ImpactItem, MemoryEntry, SymbolDetail, Transaction } from "./types";
import { ContractBody } from "./views/Contracts";

const Reach = ({ items, none }: { items: ImpactItem[]; none: string }) =>
  items.length === 0 ? <p className="dim">{none}</p> : (
    <ul className="rows">
      <Capped items={[...items].sort((a, b) => a.distance - b.distance || b.confidence - a.confidence)} cap={12} noun="symbol"
        render={(i) => (
          <li key={i.symbol_id}><SymbolLink id={i.symbol_id} /><span className="dim" title="Steps along the graph">{plural(i.distance, "step")}</span><Confidence value={i.confidence} /></li>
        )} />
    </ul>
  );

/** The one place a symbol is described. Every view opens it. */
export function SymbolPanel({ id }: { id: string }) {
  const q = useApi<SymbolDetail>("/symbol", { id });
  const txs = useApi<Transaction[]>("/transactions");
  const conflicts = useApi<Conflict[]>("/conflicts");
  const memory = useApi<MemoryEntry[]>("/memory");
  const box = useRef<HTMLElement>(null);
  const back = useRef<Element | null>(null);
  useEffect(() => {
    back.current = document.activeElement;
    box.current?.focus({ preventScroll: true });
    return () => {
      // Back to where the person was, except into a text field, which would swallow the shortcuts.
      const to = back.current instanceof HTMLElement && back.current.isConnected && !back.current.matches("input,textarea") ? back.current : document.getElementById("main");
      to?.focus({ preventScroll: true });
    };
  }, []);

  const { where, name } = splitId(id);
  const touching = (txs.data ?? []).flatMap((t) => {
    const w = t.actual_writes.some((x) => x.symbol_id === id) ? "writes" : t.intended_writes.some((x) => x.symbol_id === id) ? "intends to write" : "";
    const r = t.read_set.some((x) => x.symbol_id === id) ? "reads" : "";
    return w || r ? [{ t, how: [w, r].filter(Boolean).join(" and ") }] : [];
  });
  const cs = (conflicts.data ?? []).filter((c) => c.symbols.includes(id) || c.affected.some((a) => a.symbol_id === id));
  const ms = (memory.data ?? []).filter((m) => id in m.symbols);

  return (
    <aside className="panel" ref={box} tabIndex={-1} aria-label={`Symbol ${id}`} onKeyDown={rowKeys}>
      <header>
        <div><h2>{name}</h2>{where && <p className="where">{where}</p>}</div>
        <button type="button" className="btn quiet" onClick={() => openSymbol(null)}>Close</button>
      </header>
      <div className="actions">
        <a className="btn" href={href("architecture", null, { focus: id })}>Show in graph</a>
        <a className="btn" href={href("impact", null, { ids: JSON.stringify([id]) })}>Trace impact</a>
      </div>
      <Async q={q} what="symbol">{(d) => {
        const n = d.node;
        const prov = typeof n.attrs?.provenance === "string" ? provenance(n.attrs.provenance) : null;
        return (
          <>
            <Facts rows={[
              ["Kind", words(n.kind)],
              ...(n.path ? [["Location", <code key="l">{n.path}{n.start_line ? `:${n.start_line}` : ""}</code>] as [string, React.ReactNode]] : []),
              ...(prov ? [["Known by", <TermMark key="p" t={prov} />] as [string, React.ReactNode]] : []),
              ...(n.complexity ? [["Complexity", String(n.complexity)] as [string, React.ReactNode]] : []),
              ["Visibility", n.is_public ? "Public" : "Internal"],
            ]} />
            {n.signature && <SignatureView name={n.name} s={n.signature} />}
            {n.value != null && <Code text={`${n.name} = ${n.value}`} />}
            {n.doc && <p className="prose">{n.doc}</p>}
            {Object.keys(n.fields ?? {}).length > 0 && (
              <Section title="Members" count={Object.keys(n.fields).length}>
                <Facts rows={Object.entries(n.fields).map(([k, v]) => [k, <code key={k}>{v || "untyped"}</code>])} />
              </Section>
            )}
            {touching.length > 0 && (
              <Section title="Transactions" count={touching.length}>
                <ul className="rows">{touching.map(({ t, how }) => (
                  <li key={t.id}><a href={href("transactions", t.id)}>{t.title}</a><span className="dim">{t.agent_id} {how} it</span></li>
                ))}</ul>
              </Section>
            )}
            {cs.length > 0 && (
              <Section title="Conflicts" count={cs.length}>
                <ul className="rows">{cs.map((c) => (
                  <li key={c.id}><a href={href("conflicts", c.id)}>{words(c.kind)}</a><TermMark t={conflictStatus(c.status)} quiet /></li>
                ))}</ul>
              </Section>
            )}
            <Section title="Dependents" count={d.dependents.length}><Reach items={d.dependents} none="No dependents found. Dynamic uses are not visible to static analysis." /></Section>
            <Section title="Dependencies" count={d.dependencies.length}><Reach items={d.dependencies} none="No dependencies found." /></Section>
            <Section title="Tests that reach it" count={d.tests.length}>
              {d.tests.length ? <ul className="rows"><Capped items={d.tests} cap={12} noun="test" render={(t) => <li key={t}><SymbolLink id={t} /></li>} /></ul>
                : <p className="dim">No test is known to reach this symbol.</p>}
            </Section>
            {d.source && <Section title="Source"><Code text={d.source} start={n.start_line || 1} /></Section>}
            {d.contract && <Section title="Contract" aside={<a href={href("contracts", id)}>History</a>}><ContractBody c={d.contract} /></Section>}
            {ms.length > 0 && (
              <Section title="Memory" count={ms.length}>
                <ul className="rows">{ms.map((m) => <li key={m.id}><a href={href("memory", m.id)}>{m.title}</a><TermMark t={memoryStatus(m.status)} quiet /></li>)}</ul>
              </Section>
            )}
            {d.history?.length > 0 && <Lineage rows={d.history} q={q} />}
            {n.attrs && n.attrs.unresolved ? <Mark level="unverified">Some uses could not be resolved</Mark> : null}
          </>
        );
      }}</Async>
    </aside>
  );
}
