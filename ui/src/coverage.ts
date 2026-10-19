import type { Term } from "./epistemics";
import { conflictStatus } from "./epistemics";
import type { Conflict, InteractionCoverage, VerificationReport } from "./types";

/** What a passing run showed about a suspected use. */
export type Exercise = "exercised" | "open" | "undecided";
export const exercise = (p: Pick<InteractionCoverage, "covered">): Exercise => (p.covered === null ? "undecided" : p.covered ? "exercised" : "open");

/**
 * The status of a conflict. What closed it (`cleared`) is decided by the manager and only read here.
 * Records from before that was stored say nothing about it, so neither does the page.
 */
export function conflictTerm(c: Pick<Conflict, "status" | "cleared">): Term {
  const t = conflictStatus(c.status);
  if (c.status !== "verified_compatible") return t;
  if (c.cleared === "exercised") return { level: "verified", label: "Cleared: a passing test ran it", title: "That does not show that it is compatible." };
  if (c.cleared === "not_exercised") return { level: "partial", label: "Cleared, not exercised", title: "The checks passed, but none is known to run the suspected use." };
  return t;
}

/** A language model wrote a test that fails on the combination: the first sign of this conflict, or one more. */
export const isWitnessed = (c: Conflict) => c.first_seen_by === "witness" || c.witnesses.length > 0 || c.signals.some((s) => s.name === "witness");

/** How it was closed and who saw it first, in the words of the command line (`conflict_notes` in sdk/views.py). */
export const conflictNotes = (c: Conflict): string[] => [
  ...(c.cleared === "exercised" ? ["Cleared: a passing test ran it, which does not show that it is compatible."] : c.cleared === "not_exercised" ? ["Cleared, not exercised."] : []),
  ...(c.first_seen_by === "run" ? ["Known only because tests failed on the combination."] : []),
];

/** The latest run that was asked about this conflict, with what it said. */
export function tracedRun(c: Conflict, reports: VerificationReport[]): { report: VerificationReport; rows: InteractionCoverage[] } | undefined {
  return [...reports].sort((a, b) => b.created_at - a.created_at)
    .map((report) => ({ report, rows: report.interactions.filter((p) => p.conflict_id === c.id) })).find((x) => x.rows.length);
}

/** What a verdict rests on, from the report's own note. */
export function basisOf(r: VerificationReport): string {
  const said = r.notes.find((n) => n.startsWith("basis:"))?.slice(6).trim();
  return said || (r.runs.length ? "not recorded" : "no tests were run");
}
