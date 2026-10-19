import { Delta, Partial, Prose, Section, Sha, Time, plural, words } from "./components";
import { TermMark, breaking } from "./epistemics";
import type { LineageRow } from "./types";

/** A symbol's past, newest first, under whatever name it had. A shortened walk says where it stopped. */
export function Lineage({ rows, q }: { rows: LineageRow[]; q: { refetch: () => unknown; isFetching: boolean } }) {
  const cut = rows.find((r) => r.truncated || r.changes.includes("history_truncated"));
  const known = rows.filter((r) => !r.changes.includes("history_truncated"));
  return (
    <Section title="Lineage" count={known.length}>
      <ol className="changes">{known.map((r, i) => (
        <li key={i} className="change">
          <div className="l1"><b>{r.changes.map(words).join(", ")}</b><span className="meta"><Sha value={r.sha} /><span className="dim"><Time ts={r.ts} /></span></span></div>
          <p className="dim">{r.subject}, {r.author}</p>
          {r.previous_id && r.previous_id !== r.symbol_id && <p className="dim">Was <code>{r.previous_id}</code></p>}
          {(r.before || r.after) && <Delta before={r.before} after={r.after} />}
          {!r.changes.includes("added") && <TermMark t={breaking(r.breaking)} confidence={r.confidence} quiet />}
        </li>
      ))}</ol>
      {!known.length && <p className="dim">No change to this symbol was found in the {cut?.boundary ? "part of the history that this clone has" : cut ? "part of the history examined so far" : "history"}.</p>}
      {cut?.boundary && <p className="banner" role="status"><b>Where this symbol comes from is unknown.</b> This clone is shallow: it ends at <Sha value={cut.sha} />, and the commits before that are missing. The symbol may be older than that commit. Running <code>git fetch --unshallow</code> would provide them.</p>}
      {cut && !cut.boundary && <Partial q={q}>The earlier history was not examined{cut.detail ? <>: <Prose>{cut.detail}</Prose></> : null}. {known.length > 0 && `Only the latest ${plural(known.length, "change")} are listed.`}</Partial>}
    </Section>
  );
}
