import { Section, plural } from "./components";
import { isWitnessed } from "./coverage";
import { Mark } from "./epistemics";
import type { Conflict, ConflictWitness } from "./types";

/**
 * A generated test comes from a model that has read repository content. Its reason and its source are therefore
 * strangers' words: always shown as a quotation, as plain text, and without the markup that other texts get.
 */
function Quotation({ w }: { w: ConflictWitness }) {
  return (
    <div className="quoted">
      <div className="meta"><Mark level="unverified" title="Written by a language model that read this repository. Nobody has checked it."><b>The model's words, unchecked</b></Mark>
        {w.one_sided && <Mark level="suspected" title="Only one side could run the test."><b>One-sided</b></Mark>}</div>
      <blockquote>{w.reason || "It gave no reason."}</blockquote>
      <figure><figcaption>The test it wrote, unchecked</figcaption><pre className="code" tabIndex={0}>{w.test}</pre></figure>
      <p className="dim">{w.one_sided ? "One-sided: the test passes with one change alone and cannot run with the other alone, so it may object to something that was changed on purpose." : "The test passes with each change alone."}</p>
    </div>
  );
}

export function WitnessEvidence({ c }: { c: Conflict }) {
  if (!isWitnessed(c)) return null;
  const n = c.witnesses.length;
  return (
    <Section title={n > 1 ? "Generated tests" : "Generated test"} count={n > 1 ? n : undefined}>
      <p>A language model wrote {n > 1 ? `${plural(n, "test")} that fail` : "a test that fails"} on the combination. This is advice and blocks nothing. The change, the other one or the test may be wrong.</p>
      {c.witnesses.map((w, i) => <Quotation key={i} w={w} />)}
      {!n && <p className="dim">The server did not send the test.</p>}
    </Section>
  );
}

/** A message that may contain a model's words. Its parts cannot be told apart reliably, so it stays in one piece. */
export const QuotedMessage = ({ text }: { text: string }) => (
  <div className="quoted">
    <Mark level="unverified" title="Shown exactly as sent, as plain text."><b>Quoted, may contain a language model's words, unchecked</b></Mark>
    <pre className="code" tabIndex={0}>{text}</pre>
  </div>
);
