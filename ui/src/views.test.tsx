// @vitest-environment-options {"url": "http://localhost/"}
import { QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
// @ts-expect-error plain JavaScript used only in development
import { startMock } from "../dev/mock-server.mjs";
import { queryClient } from "./api";
import { Lineage } from "./Lineage";
import { SymbolPanel } from "./SymbolPanel";
import { ConflictsView } from "./views/Conflicts";
import { ContractsView } from "./views/Contracts";
import { MemoryView } from "./views/Memory";
import { ReportsView } from "./views/Reports";
import { ResearchView } from "./views/Research";
import { ScheduleView } from "./views/Schedule";
import { TimelineView } from "./views/Timeline";
import { State, TransactionsView, splitNotice } from "./views/Transactions";

let full: { port: number; close(): void }, empty: typeof full, port = 0;
const real = globalThis.fetch;
beforeAll(async () => {
  full = await startMock({ port: 0 }); empty = await startMock({ port: 0, mode: "empty" });
  vi.stubGlobal("fetch", (u: string, init?: RequestInit) => real(`http://127.0.0.1:${port}${u}`, { method: init?.method, headers: init?.headers, body: init?.body }));
});
afterAll(() => { full.close(); empty.close(); vi.unstubAllGlobals(); });
beforeEach(() => { port = full.port; });
afterEach(() => queryClient.clear());
const show = (el: React.ReactElement, hash = "") => { window.location.hash = hash; return render(<QueryClientProvider client={queryClient}>{el}</QueryClientProvider>); };

/** A server of its own, for tests that change its state. */
async function own(run: (s: any) => Promise<void>) {
  const s = await startMock({ port: 0 });
  port = s.port;
  try { await run(s); } finally { s.close(); }
}

describe("states that rest on evidence", () => {
  it("marks an approval no test backs in words and shape", () => {
    const { container: a } = render(<State tx={{ state: "approved", evidence: "untested" }} />);
    const { container: b } = render(<State tx={{ state: "approved", evidence: "tested" }} />);
    const { container: c } = render(<State tx={{ state: "committed", evidence: "" }} />);
    expect(a.textContent).toBe("Approved, not tested");
    expect(a.querySelector("[data-level=unverified]")).toBeTruthy();
    expect(b.textContent).toBe("Approved, checks passed");
    expect(a.querySelector("svg")!.innerHTML).not.toBe(b.querySelector("svg")!.innerHTML);
    expect(c.textContent).toBe("Committed, basis not recorded");
    const { container: d } = render(<State tx={{ state: "approved", evidence: "suite_only" }} />);
    expect(d.textContent).toBe("Approved, not exercised");
    expect(new Set([a, b, d].map((x) => x.querySelector("svg")!.innerHTML)).size).toBe(3);
  });
  it("shows it in the list and warns before committing", async () => {
    show(<TransactionsView />, "#/transactions/tx_e5f6");
    expect(await screen.findByText("No test ran for this approval")).toBeTruthy();
    expect(screen.getAllByText("Approved, not tested").length).toBe(2); // the list and the detail
  });
});

it("puts both sides and the assumption of a conflict on one page", async () => {
  show(<ConflictsView />, "#/conflicts/cf_01");
  expect(await screen.findByText("Changes it")).toBeTruthy();
  expect(screen.getByText("Relies on it")).toBeTruthy();
  expect(await screen.findByText("get_user returns None when the user does not exist")).toBeTruthy();
  expect(screen.getAllByText("Regression confirmed").length).toBeGreaterThan(1);
  expect(screen.getByText(/not a probability/)).toBeTruthy();
});

it("says exactly which commits a report covers, and when the code moved on", async () => {
  show(<ReportsView />, "#/reports/vr_01");
  const box = (await screen.findByText("Exactly what was tested")).closest("section")!;
  expect(box.querySelectorAll("code").length).toBe(4);
  expect(await within(box).findByText(/Changed since/)).toBeTruthy();
  expect(screen.getAllByText("not run").length).toBeGreaterThan(0);
});

it("never shows an unexamined commit as unchanged", async () => {
  show(<TimelineView />);
  expect(await screen.findByText(/2 commits not analysed yet/)).toBeTruthy();
  const rows = [...document.querySelectorAll(".row.commit")].slice(-2);
  for (const r of rows) { expect(r.textContent).toContain("Not analysed yet"); expect(r.textContent).not.toMatch(/0 changes/); }
  expect(screen.getByRole("button", { name: "Continue analysis" })).toBeTruthy();
});

it("says where a shortened lineage stopped, without listing the stop as a change", async () => {
  show(<SymbolPanel id="shop/core/users.py::get_user" />);
  const box = (await screen.findByText("Lineage")).closest("section")!;
  expect(box.querySelectorAll("li.change").length).toBe(2);
  expect(box.textContent).toMatch(/earlier history was not examined.*stopped after 10 of 13/);
  expect(box.textContent).not.toMatch(/history truncated/i);
});

it("shows what a contract raises, and marks a new exception between versions", async () => {
  const { container } = show(<ContractsView />, `#/contracts/${encodeURIComponent("shop/core/users.py::get_user")}`);
  await screen.findByText("Version 1");
  expect(container.querySelector(".raises")!.textContent).toBe("Raises UserNotFound");
  expect([...container.querySelectorAll(".versions > li:first-child ins mark")].map((x) => x.textContent)).toContain("raises UserNotFound");
});

it("says when an approval rests on tests that never ran the change", async () => {
  show(<TransactionsView />, "#/transactions/tx_a7b8");
  expect(await screen.findByText("Tests passed, but none is known to run any changed code")).toBeTruthy();
  expect(screen.queryByText(/Nothing records/)).toBeNull();
});

it("shows a suspicion that no test ran as cleared, not exercised, with every pair", async () => {
  const { container } = show(<ConflictsView />, "#/conflicts/cf_04");
  await screen.findByText("What a run showed about it");
  expect(screen.getAllByText("Cleared, not exercised").length).toBe(2); // the list and the heading
  expect([...container.querySelectorAll(".pairs > li > .mark")].map((x) => x.textContent)).toEqual(["Open", "Undecided", "Exercised"]);
  expect(screen.getByText(/Exercised does not mean compatible/)).toBeTruthy();
  expect(screen.getByText("1 exercised, 1 undecided, 1 open")).toBeTruthy();
});

it("quotes generated tests as unchecked plain text that blocks nothing", async () => {
  const { container } = show(<ConflictsView />, "#/conflicts/cf_wit1");
  await screen.findByText("Generated tests");
  const [one, two] = container.querySelectorAll(".quoted");
  expect(one.querySelector("blockquote")!.textContent).toBe("The digest <img src=x onerror=alert(1)> reads `percent` as a fraction.");
  expect(one.querySelector("pre")!.textContent).toContain("<script>alert(1)</script>");
  expect(container.querySelector(".quoted img, .quoted script, .quoted code, .lead b, .lead code")).toBeNull();
  expect(one.textContent).toMatch(/One-sided.*cannot run with the other alone/);
  expect(two.textContent).toMatch(/passes with each change alone/);
  expect(two.textContent).not.toMatch(/One-sided/);
  expect(screen.getByText(/A language model wrote 2 tests that fail on the combination/).textContent).toMatch(/blocks nothing/);
  expect(screen.queryByText("Relies on it")).toBeNull();
});

it("shows an agent's message about a generated test whole, as one quotation", async () => {
  const { container } = show(<TransactionsView />, "#/transactions/tx_c3d8");
  await screen.findByText(/may contain a language model's words/);
  const said = container.querySelector(".quoted pre")!;
  expect(said.textContent).toMatch(/^Advice: a generated test.*[^]*\| {5}assert discount\(100, 40\) == 60$/);
  expect(said.children.length).toBe(0);
  expect(screen.getByText("Open the conflict").getAttribute("href")).toContain("cf_wit1");
});

it("puts what it rests on beside every verdict", async () => {
  const { container } = show(<ReportsView />, "#/reports/vr_02");
  await screen.findByText("Changed code that tests ran");
  expect([...container.querySelectorAll("[data-row] .basis")].map((r) => r.textContent)).toEqual([
    expect.stringContaining("static selection only"), "Basis: full suite (measured at 5 s, under 60 s)", "Basis: no tests were run"]);
  expect(container.querySelector(".basis-line")!.textContent).toContain("full suite");
});

it("never shows the edge of a shallow clone as a first commit", () => own(async (s) => {
  const last = s.data.timeline.at(-1);
  for (const r of s.data.timeline) r.analyzed = true;
  Object.assign(last, { boundary: true, analyzed: false, truncated: true });
  show(<TimelineView />, `#/timeline?head=${last.sha}`);
  expect(await screen.findByText("What this commit changed is unknown")).toBeTruthy();
  expect(screen.getByText("Clone ends here, changes unknown")).toBeTruthy();
  expect(document.body.textContent).not.toMatch(/First commit|This is the first commit|\b0 changes/);
  expect(screen.queryByRole("button", { name: "Continue analysis" })).toBeNull(); // it would not help
}));

it("does not present a shallow clone's edge as the origin of a symbol", () => {
  const row = { sha: "a".repeat(40), ts: 1, author: "x", subject: "y", symbol_id: "f.py::g", previous_id: null, changes: ["history_truncated"], before: null, after: null, breaking: null, detail: "d", confidence: 1, truncated: true, boundary: true };
  render(<Lineage rows={[row]} q={{ refetch: () => 0, isFetching: false }} />);
  expect(screen.getByText("Where this symbol comes from is unknown.")).toBeTruthy();
  expect(screen.queryByRole("button")).toBeNull();
});

it("lays a notice out as sentences, code and one step, all as text", async () => {
  const { container } = show(<TransactionsView />, "#/transactions/tx_b2c9");
  await screen.findByText("Do next");
  const pre = container.querySelector(".notice pre")!;
  expect(pre.textContent!.split("\n")[0]).toBe("-def get_user(user_id: int) -> User | None:");
  expect(pre.textContent).toContain("<b>{user_id}</b>");
  expect(pre.querySelector("b")).toBeNull();
  expect(container.querySelectorAll(".notice > p:not(.step)").length).toBe(2);
  expect(splitNotice("Only this.")).toEqual({ text: ["Only this."], code: [] });
});

const click = (name: string) => fireEvent.click(screen.getByRole("button", { name }));

it("treats a notice withdrawn before it was acknowledged as settled, not as an error", () => own(async (s) => {
  show(<TransactionsView />, "#/transactions/tx_b2c9");
  await screen.findByText("Do next");
  s.withdraw("ntf_1");
  click("Acknowledge");
  expect((await screen.findByText(/withdrawn before you acknowledged it/)).getAttribute("role")).toBe("status");
  await waitFor(() => expect(screen.queryByText("Do next")).toBeNull());
  expect(screen.getByText(/withdrawn before you acknowledged it/)).toBeTruthy();
  expect(screen.queryByRole("alert")).toBeNull();
}));

describe("a commit request", () => {
  // jsdom has no modal dialogs.
  beforeAll(() => { HTMLDialogElement.prototype.showModal = function () { this.open = true; }; HTMLDialogElement.prototype.close = function () { this.open = false; }; });
  const commit = async () => {
    const { container } = show(<TransactionsView />, "#/transactions/tx_e5f6");
    await screen.findByText("No test ran for this approval");
    fireEvent.submit(screen.getByText("Commit this transaction?").closest("form")!);
    return container;
  };
  it("that was sent back never reads as a commit", () => own(async (s) => {
    s.moveTrunk();
    await commit();
    const said = (await screen.findByText(/The commit was sent back/)).closest("p")!;
    expect(said.textContent).toMatch(/^Not integrated\..*not committed: needs_revision\. The trunk moved/);
    expect(screen.queryByText("Landed on the trunk.")).toBeNull();
  }));
  it("that landed says so in the server's words", () => own(async () => {
    await commit();
    expect((await screen.findByText("Landed on the trunk.")).closest("p")!.textContent).toBe("Landed on the trunk. committed, not tested");
  }));
});

describe("adopting a schedule", () => {
  it("shows the order in force on a page that did not adopt it", () => own(async (s) => {
    s.data.adopted = [{ tx_id: "tx_b2c9", wait_for: ["tx_c3d8"], adopted_at: null }];
    const { container } = show(<ScheduleView />);
    expect(await screen.findByText("Not the plan below")).toBeTruthy();
    expect(container.querySelector(".adopt .rows")!.textContent).toBe("Reject orders from unknown users waits for Cap discounts at 40 percenttime not recorded");
  }));
  it("explains itself, then confirms", () => own(async () => {
    show(<ScheduleView />);
    expect(await screen.findByText(/changes nothing until it is adopted/)).toBeTruthy();
    click("Adopt this order");
    expect(await screen.findByText("Same as the plan below")).toBeTruthy();
  }));
  it.each([
    [409, "The order was not adopted. this plan is out of date", (s: any) => { s.data.transactions.find((t: any) => t.id === "tx_c3d8").state = "aborted"; }],
    [404, "A transaction in this plan no longer exists.", (s: any) => { s.data.transactions = s.data.transactions.filter((t: any) => t.id !== "tx_c3d8"); }],
    [400, "This order cannot be adopted.", null],
  ])("explains a %i refusal and offers a new plan", (status, text, change) => own(async (s) => {
    show(<ScheduleView />);
    await screen.findByText("Adopt this order");
    const before = globalThis.fetch;
    if (change) change(s);
    else vi.stubGlobal("fetch", ((f) => (u: string, i?: RequestInit) => (u.endsWith("/adopt") ? Promise.resolve(new Response('{"detail":"these transactions wait for each other: a, b"}', { status: status as number })) : f(u, i)))(globalThis.fetch));
    click("Adopt this order");
    const said = await screen.findByRole("alert");
    vi.stubGlobal("fetch", before);
    expect(said.textContent).toContain(text);
    expect(screen.queryByText("Adopted order")).toBeNull();
    click("Make a new plan");
    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
  }));
});

it("labels schedule lengths as estimates", async () => {
  show(<ScheduleView />);
  expect(await screen.findByText("Model estimate, not a measured time")).toBeTruthy();
  expect(document.body.textContent).not.toMatch(/speedup|faster/i);
});

it("shows source as text, whatever it contains", async () => {
  const { container } = show(<SymbolPanel id="shop/core/users.py::get_user" />);
  await screen.findByText("Dependents");
  expect(container.textContent).toContain("<b>not markup</b>");
  expect(container.querySelector("pre b")).toBeNull();
});

it("lists stale memory first and explains it", async () => {
  show(<MemoryView />);
  const rows = await waitFor(() => { const r = document.querySelectorAll("[data-row]"); expect(r.length).toBe(3); return r; });
  expect(rows[0].textContent).toContain("Stale");
  expect(screen.getByText(/changed its interface since/)).toBeTruthy();
});

it("moves through a list with j and k", async () => {
  show(<ConflictsView />);
  await screen.findByText("Suggested action");
  const rows = document.querySelectorAll<HTMLElement>("[data-row]");
  act(() => rows[0].focus());
  fireEvent.keyDown(rows[0], { key: "j" });
  expect(document.activeElement).toBe(rows[1]);
  fireEvent.keyDown(rows[1], { key: "k" });
  expect(document.activeElement).toBe(rows[0]);
});

it("gives a command, and no numbers, when there is nothing", async () => {
  port = empty.port;
  for (const [el, text] of [[<TransactionsView />, "tx register"], [<ReportsView />, "helix verify"], [<ConflictsView />, "tx register"]] as const) {
    const { unmount } = show(el);
    await waitFor(() => expect(document.querySelector(".command code")?.textContent).toContain(text));
    unmount();
  }
});

it("shows no benchmark figures before there is a benchmark", async () => {
  port = empty.port;
  show(<ResearchView />);
  expect((await screen.findByText("No benchmark results on this machine")).closest(".empty")!.textContent).not.toMatch(/\d/);
});

it("says so when the server is gone", async () => {
  port = 1;
  show(<ReportsView />);
  expect(await screen.findByText("No connection to the server", {}, { timeout: 4000 })).toBeTruthy();
  expect(screen.getByText("helix serve")).toBeTruthy();
});
