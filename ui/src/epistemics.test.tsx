import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { LEVELS, Mark, TermMark, breaking, conflictStatus, provenance, verdict, type Level } from "./epistemics";

describe("the evidence vocabulary", () => {
  it("never calls passing checks safe, compatible or proven", () => {
    for (const t of [conflictStatus("verified_compatible"), verdict("verified_compatible")]) {
      expect(t.label).toBe("Checks passed");
      expect(`${t.label} ${t.title}`).not.toMatch(/\bsafe|proven|proof|compatible/i);
    }
  });
  it("draws every level differently without colour", () => {
    const shapes = (Object.keys(LEVELS) as Level[]).map((l) => { const { container } = render(<Mark level={l} />); return container.querySelector("svg")!.innerHTML; });
    expect(new Set(shapes).size).toBe(shapes.length);
  });
  it("keeps guesses and claims apart from what was read or observed", () => {
    expect(["ast", "resolver", "runtime"].map((p) => provenance(p).level)).toEqual(["verified", "verified", "verified"]);
    expect(["heuristic", "history", "llm"].map((p) => provenance(p).level)).toEqual(["inferred", "inferred", "inferred"]);
    expect(provenance("declared").level).toBe("unverified");
  });
  it("treats a value it does not know, and an undecidable break, as unverified", () => {
    expect(conflictStatus("brand_new").level).toBe("unverified");
    expect(conflictStatus("constructor").level).toBe("unverified");
    expect(breaking(null).level).toBe("unverified");
    expect(breaking(false).label).toBe("Not breaking");
  });
  it("prints confidence only when it is below certainty", () => {
    render(<><TermMark t={provenance("heuristic")} confidence={0.55} /><TermMark t={provenance("ast")} confidence={1} /></>);
    expect(screen.getByText("0.55")).toBeTruthy();
    expect(screen.queryByText("1.00")).toBeNull();
  });
});
