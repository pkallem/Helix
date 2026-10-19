import type { ReactNode } from "react";
import type { Provenance } from "./types";

/**
 * How we know something, in one vocabulary used by every view.
 *
 * Each level has its own glyph, line style and words, so colour is always the third cue and
 * never the only one. Colour is used for nothing else in the interface.
 */
export type Level = "verified" | "partial" | "failed" | "detected" | "suspected" | "inferred" | "unverified" | "settled";

export const LEVELS: Record<Level, { name: string; line: "solid" | "dashed" | "dotted"; means: string }> = {
  verified: { name: "Verified", line: "solid", means: "Read from the code or observed in a run. For checks: they ran and passed, which is evidence and not proof." },
  partial: { name: "Not exercised", line: "dashed", means: "Tests passed, but none is known to run the code in question. They say nothing about it." },
  failed: { name: "Failed in a run", line: "solid", means: "We ran it and it failed." },
  detected: { name: "Found statically", line: "solid", means: "Certain from the code, without running it." },
  suspected: { name: "Suspected", line: "dashed", means: "Signals point to a problem. Nothing has confirmed it." },
  inferred: { name: "Inferred", line: "dashed", means: "A guess from names, history or a model. Comes with a confidence." },
  unverified: { name: "Unverified", line: "dotted", means: "Stated by someone or not checkable. Nobody has checked it." },
  settled: { name: "Settled", line: "solid", means: "No longer open." },
};

const GLYPH: Record<Level, ReactNode> = {
  verified: <><circle cx="8" cy="8" r="6.5" fill="currentColor" /><path d="M5 8.3l2.1 2.1L11 6.2" className="knock" /></>,
  partial: <><circle cx="8" cy="8" r="6.2" className="line" /><path d="M8 1.8a6.2 6.2 0 0 1 0 12.4z" fill="currentColor" /></>,
  failed: <><rect x="1.8" y="1.8" width="12.4" height="12.4" rx="2" fill="currentColor" /><path d="M5.5 5.5l5 5M10.5 5.5l-5 5" className="knock" /></>,
  detected: <><rect x="2.5" y="2.5" width="11" height="11" rx="1.5" className="line" /><path d="M8 5v3.6M8 10.6v.6" className="line" /></>,
  suspected: <><path d="M8 1.6L14.6 13.6H1.4z" className="line" strokeDasharray="3 1.6" /><path d="M8 6v3.4M8 11v.5" className="line" /></>,
  inferred: <><circle cx="8" cy="8" r="6.2" className="line" strokeDasharray="3.2 1.7" /><path d="M5 8.8c1-1.8 2-1.8 3-.8s2 1 3-.8" className="line" /></>,
  unverified: <circle cx="8" cy="8" r="6.2" className="line" strokeDasharray=".2 2.58" strokeLinecap="round" strokeWidth="1.9" />,
  settled: <path d="M3 8.5l3.2 3.2L13 5" className="line" />,
};

export const Glyph = ({ level, size = 14 }: { level: Level; size?: number }) => (
  <svg className={`glyph lv-${level}`} viewBox="0 0 16 16" width={size} height={size} aria-hidden="true">{GLYPH[level]}</svg>
);

/** The mark: glyph, words, border style. Confidence is printed when it says anything. */
export function Mark({ level, children, confidence, title, quiet }: {
  level: Level; children?: ReactNode; confidence?: number; title?: string; quiet?: boolean;
}) {
  const conf = confidence !== undefined && confidence < 0.995 ? fmtConf(confidence) : null;
  return (
    <span className={`mark lv-${level}${quiet ? " quiet" : ""}`} data-level={level} title={title ?? LEVELS[level].means}>
      <Glyph level={level} />
      <span>{children ?? LEVELS[level].name}{conf && <span className="conf" aria-label={`confidence ${conf}`}> {conf}</span>}</span>
    </span>
  );
}

export const fmtConf = (c: number) => (c < 0.005 && c > 0 ? "<0.01" : c.toFixed(2));

export interface Term { level: Level; label: string; title?: string }
const unknown = (v: string): Term => ({ level: "unverified", label: v || "unknown", title: "The server sent a value this page does not know." });

const PROVENANCE: Record<Provenance, Term> = {
  ast: { level: "verified", label: "Read from syntax" },
  resolver: { level: "verified", label: "Resolved statically" },
  runtime: { level: "verified", label: "Observed at run time" },
  heuristic: { level: "inferred", label: "Matched by name", title: "A name match or other heuristic. It can be wrong." },
  history: { level: "inferred", label: "Mined from history", title: "Changed together in past commits. That is a correlation." },
  llm: { level: "inferred", label: "Model inference", title: "Written by a language model. Nothing has checked it." },
  declared: { level: "unverified", label: "Declared", title: "Stated by an agent or a person. Nothing has checked it." },
};
const SOURCE: Record<string, Term> = {
  observed: { level: "verified", label: "Observed", title: "Instrumentation saw it happen." },
  inferred: { level: "inferred", label: "Inferred", title: "Derived by static analysis." },
  declared: { level: "unverified", label: "Declared", title: "The agent said so. Nothing has checked it." },
};
const CONFLICT: Record<string, Term> = {
  suspected: { level: "suspected", label: "Suspected", title: "Signals only. No run has confirmed it." },
  detected: { level: "detected", label: "Found statically", title: "Certain from the code, for example a removed symbol that is still called. Not run." },
  verified_regression: { level: "failed", label: "Regression confirmed", title: "Tests failed on the combination that failed on neither side alone." },
  verified_compatible: { level: "verified", label: "Checks passed", title: "The selected checks passed on the combination. Behaviour they do not cover is unknown." },
  unverified: { level: "unverified", label: "Not verified", title: "Verification could not run." },
  resolved: { level: "settled", label: "Resolved" },
};
const VERDICT: Record<string, Term> = {
  verified_regression: CONFLICT.verified_regression,
  verified_compatible: CONFLICT.verified_compatible,
  textual_conflict: { level: "detected", label: "Text conflict", title: "Git cannot merge the two patches." },
  individual_failure: { level: "failed", label: "Fails on its own", title: "At least one side already fails without the other." },
  unverified: CONFLICT.unverified,
};
const ASSUMPTION: Record<string, Term> = {
  valid: { level: "settled", label: "Not contradicted", title: "Nothing seen so far contradicts it. That does not make it true." },
  suspect: { level: "suspected", label: "In doubt" },
  violated: { level: "detected", label: "Violated", title: "Another change contradicts it." },
};
const MEMORY: Record<string, Term> = {
  fresh: { level: "settled", label: "Code unchanged", title: "The symbols it describes have not changed since it was written." },
  suspect: { level: "suspected", label: "May be stale" },
  stale: { level: "detected", label: "Stale", title: "The code it describes has changed or is gone." },
  retired: { level: "unverified", label: "Retired", title: "Withdrawn. Kept for the record." },
};
const OUTCOME: Record<string, Term> = {
  passed: { level: "verified", label: "passed" },
  failed: { level: "failed", label: "failed" },
  error: { level: "failed", label: "error" },
  timeout: { level: "failed", label: "timed out" },
  skipped: { level: "unverified", label: "skipped", title: "It did not run, so it says nothing." },
};

const term = (t: Record<string, Term>) => (v: string): Term => (Object.hasOwn(t, v) ? t[v] : unknown(v));
export const provenance = term(PROVENANCE);
export const source = term(SOURCE);
export const conflictStatus = term(CONFLICT);
export const verdict = term(VERDICT);
export const assumptionStatus = term(ASSUMPTION);
export const memoryStatus = term(MEMORY);
export const outcome = term(OUTCOME);
export const PROVENANCES = Object.keys(PROVENANCE) as Provenance[];

export const breaking = (b: boolean | null): Term =>
  b === null ? { level: "unverified", label: "Undecidable statically", title: "Static analysis cannot tell whether this breaks callers." }
  : b ? { level: "detected", label: "Breaking" } : { level: "settled", label: "Not breaking", title: "The interface change is compatible. Behaviour may still differ." };

export const TermMark = ({ t, confidence, quiet }: { t: Term; confidence?: number; quiet?: boolean }) => (
  <Mark level={t.level} title={t.title} confidence={confidence} quiet={quiet}>{t.label}</Mark>
);

/** Confidence as a short bar, whole only at certainty. Neutral, because a number alone does not say how we know. */
export const Confidence = ({ value }: { value: number }) => (
  <span className="confbar" title={value >= 0.995 ? "Every link on the best path is certain" : "Product of the link confidences on the best path"}>
    <span className="track"><i className={value >= 0.995 ? "full" : ""} style={{ width: `${Math.max(3, Math.min(1, value) * 100)}%` }} /></span>
    <span className="num">{fmtConf(value)}</span>
  </span>
);
