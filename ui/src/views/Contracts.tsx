import { useMemo, useState } from "react";
import { useApi } from "../api";
import { CMD } from "../commands";
import { Async, Code, Delta, Empty, Facts, Section, Sha, SignatureView, Split, SymbolLink, Time, plural, raisesOf, renderSignature, splitId } from "../components";
import { Mark, TermMark, provenance } from "../epistemics";
import { href, useRoute } from "../router";
import type { Contract } from "../types";

export function ContractBody({ c }: { c: Contract }) {
  return (
    <>
      {c.signature && <SignatureView name={splitId(c.symbol_id).name.split(".").at(-1)!} s={c.signature} />}
      {Object.keys(c.fields).length > 0 && <Facts rows={Object.entries(c.fields).map(([k, v]) => [k, <code key={k}>{v || "untyped"}</code>])} />}
      {c.behaviors.length > 0 && <ul className="clauses">{c.behaviors.map((b, i) => <li key={i}>{b}</li>)}</ul>}
      {c.checks.length > 0
        ? c.checks.map((k, i) => <Code key={i} text={k} />)
        : c.behaviors.length > 0 && <p><Mark level="unverified">No executable check backs these clauses</Mark></p>}
    </>
  );
}

const sig = (c: Contract) => (c.signature ? renderSignature("", c.signature) : null);

export interface TermChange { before: string | null; after: string | null }

/** What changed between two versions, term by term: the call, each exception, each member, each clause. */
export function contractDelta(a: Contract, b: Contract): TermChange[] {
  const out: TermChange[] = [];
  if (sig(a) !== sig(b)) out.push({ before: sig(a), after: sig(b) });
  const field = (c: Contract, k: string) => (Object.hasOwn(c.fields, k) ? `${k}: ${c.fields[k]}` : null);
  for (const k of new Set([...Object.keys(a.fields), ...Object.keys(b.fields)]))
    if (field(a, k) !== field(b, k)) out.push({ before: field(a, k), after: field(b, k) });
  const x = [...raisesOf(a.signature), ...a.behaviors], y = [...raisesOf(b.signature), ...b.behaviors];
  out.push(...x.filter((l) => !y.includes(l)).map((l) => ({ before: l, after: null })), ...y.filter((l) => !x.includes(l)).map((l) => ({ before: null, after: l })));
  return out;
}

function History({ symbol, known }: { symbol: string; known: Contract[] }) {
  const q = useApi<Contract[]>("/contracts", { symbol });
  const vs = [...(q.data?.length ? q.data : known)].sort((a, b) => b.version - a.version);
  const cur = vs[0];
  return (
    <>
      <header className="title"><h1><SymbolLink id={symbol} /></h1><TermMark t={provenance(cur.provenance)} /></header>
      <Facts rows={[["Version", String(cur.version)], ["Commit", <Sha key="s" value={cur.commit} />],
        ["Owner", cur.owner_tx ? <a key="o" href={href("transactions", cur.owner_tx)}>{cur.owner_tx}</a> : "Trunk"], ["Published", <Time key="t" ts={cur.created_at} />]]} />
      <Section title="Current terms"><ContractBody c={cur} /></Section>
      <Section title="Versions" count={vs.length}>
        {q.error && <p className="banner" role="alert">Older versions could not be loaded: {q.error.message}</p>}
        <ol className="versions">{vs.map((c, i) => {
          const d = vs[i + 1] ? contractDelta(vs[i + 1], c) : null;
          return (
            <li key={c.id}>
              <p><strong>Version {c.version}</strong> <Sha value={c.commit} /> <span className="dim"><Time ts={c.created_at} /></span></p>
              {d ? (d.length ? (
                d.map((t, j) => <Delta key={j} whole {...t} />)
              ) : <p className="dim">Same terms as the version before.</p>) : <p className="dim">{q.data ? "First recorded version." : q.error ? "Earlier versions unknown." : "Loading earlier versions"}</p>}
            </li>
          );
        })}</ol>
      </Section>
    </>
  );
}

export function ContractsView() {
  const { arg } = useRoute();
  const q = useApi<Contract[]>("/contracts");
  const [filter, setFilter] = useState("");
  const groups = useMemo(() => {
    const m = new Map<string, Contract[]>();
    for (const c of q.data ?? []) m.set(c.symbol_id, [...(m.get(c.symbol_id) ?? []), c]);
    return [...m].sort((a, b) => a[0].localeCompare(b[0]));
  }, [q.data]);
  return (
    <Async q={q} what="contracts">{() => {
      if (!groups.length) return <Empty title="No contracts published" command={CMD.contracts}>A contract records the interface and behaviour that other code relies on, so a change to it can be checked against every reader. Committing a transaction publishes the contracts of the public symbols it changed.</Empty>;
      const shown = groups.filter(([id]) => id.toLowerCase().includes(filter.toLowerCase()));
      const sel = groups.find(([id]) => id === arg) ?? shown[0];
      return (
        <Split label="Contracts" list={
          <>
            <div className="tools"><input type="search" placeholder="Filter contracts" aria-label="Filter contracts" value={filter} onChange={(e) => setFilter(e.target.value)} /><span className="dim">{plural(shown.length, "symbol")}</span></div>
            {shown.map(([id, cs]) => {
              const top = cs.reduce((a, b) => (b.version > a.version ? b : a));
              return (
                <a key={id} data-row className="row" href={href("contracts", id)} aria-current={sel?.[0] === id}>
                  <span className="l1"><b className="mono">{splitId(id).name}</b><span className="dim">v{top.version}</span></span>
                  <span className="l2"><span>{splitId(id).where}</span><TermMark t={provenance(top.provenance)} quiet /></span>
                </a>
              );
            })}
            {!shown.length && <p className="dim pad">No contract matches the filter.</p>}
          </>
        } detail={arg && !groups.some(([id]) => id === arg)
          ? <Empty title="No contract for this symbol" command={CMD.contracts}>{arg}</Empty>
          : sel && <History key={sel[0]} symbol={sel[0]} known={sel[1]} />} />
      );
    }}</Async>
  );
}
