import { basisOf, exercise, type Exercise } from "./coverage";
import { Capped, Prose, Section, SymbolLink } from "./components";
import { href } from "./router";
import { Mark, TermMark, verdict, type Level } from "./epistemics";
import type { InteractionCoverage, VerificationReport } from "./types";

/** A verdict never stands alone: passing a full suite says more than passing a selection. */
export const Basis = ({ r, clip }: { r: VerificationReport; clip?: boolean }) => (
  <span className={`basis${clip ? " clip" : ""}`} title={clip ? `Basis: ${basisOf(r)}` : undefined}>Basis: <Prose>{basisOf(r)}</Prose></span>
);
export const Verdict = ({ r }: { r: VerificationReport }) => <span className="verdict"><TermMark t={verdict(r.verdict)} /><Basis r={r} clip /></span>;

const SAID: Record<Exercise, { level: Level; label: string; title: string }> = {
  open: { level: "partial", label: "Open", title: "The run was traced, and no passing test ran this use." },
  undecided: { level: "unverified", label: "Undecided", title: "It could not be traced, so the run says nothing about it." },
  exercised: { level: "settled", label: "Exercised", title: "A passing test ran this use. It may still have missed the changed behaviour." },
};
const ORDER: Exercise[] = ["open", "undecided", "exercised"];

export const tally = (rows: InteractionCoverage[]) => ORDER.map((o) => `${rows.filter((r) => exercise(r) === o).length} ${o}`).reverse().join(", ");

function Pairs({ rows, who, own }: { rows: InteractionCoverage[]; who: (id: string) => string; own?: boolean }) {
  const sorted = [...rows].sort((a, b) => ORDER.indexOf(exercise(a)) - ORDER.indexOf(exercise(b)));
  return (
    <ul className="pairs"><Capped items={sorted} cap={20} noun="use" render={(p) => {
      const s = SAID[exercise(p)], same = p.reader_symbol === p.changed_symbol;
      return (
        <li key={[p.writer_tx, p.reader_tx, p.changed_symbol, p.reader_symbol].join()}>
          <Mark level={s.level} title={s.title}><b>{s.label}</b></Mark>
          <div>
            <p>{own ? <><SymbolLink id={p.changed_symbol} />{!same && <> <span className="dim">run through</span> <SymbolLink id={p.reader_symbol} /></>}</>
              : <><SymbolLink id={p.reader_symbol} /> <span className="dim">of {who(p.reader_tx)} {same ? "is also changed by" : "relies on"}</span> {!same && <><SymbolLink id={p.changed_symbol} /> <span className="dim">changed by</span> </>}<span className="dim">{who(p.writer_tx)}</span></>}</p>
            {p.covered && p.changed_lines.length > 0 && <p className="dim">{p.lines_run.length} of {p.changed_lines.length} changed lines ran{own ? "" : " under it"}</p>}
            {p.tests.length > 0 && <details><summary>{p.tests.length === 1 ? "1 passing test ran it" : `${p.tests.length} passing tests ran it`}</summary><ul className="rows"><Capped items={p.tests} cap={15} noun="test" render={(t) => <li key={t}><SymbolLink id={t} /></li>} /></ul></details>}
          </div>
        </li>
      );
    }} /></ul>
  );
}

/** What passing tests ran of the suspected uses, and of each side's own changes. Evidence, not a judgement. */
export function Interactions({ rows, who, run }: { rows: InteractionCoverage[]; who: (id: string) => string; run?: string }) {
  const own = rows.filter((p) => p.writer_tx === p.reader_tx), between = rows.filter((p) => p.writer_tx !== p.reader_tx);
  return (
    <>
      {between.length > 0 && <Section title={run ? "What a run showed about it" : "Suspected uses in this run"} count={between.length} aside={<span className="dim">{tally(between)}</span>}>
        <p className="dim">Exercised does not mean compatible. It means that a passing test ran the use, and that test may never reach the behaviour that changed.{run && <> From <a href={href("reports", run)}>{run}</a>.</>}</p>
        <Pairs rows={between} who={who} /></Section>}
      {own.length > 0 && <Section title="Changed code that tests ran" count={own.length} aside={<span className="dim">{tally(own)}</span>}><Pairs rows={own} who={who} own /></Section>}
    </>
  );
}
