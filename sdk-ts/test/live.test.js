// Runs against a live server: set HELIX_URL, or let tests/interfaces/test_ts_sdk.py start one.
import assert from "node:assert/strict";
import { test } from "node:test";
import { Helix, HelixError } from "../dist/index.js";

const url = process.env.HELIX_URL;
if (!url) throw new Error("HELIX_URL is not set; run pytest tests/interfaces/test_ts_sdk.py");
const symbol = process.env.HELIX_SYMBOL ?? "a.py::price";
const rg = new Helix({ baseUrl: url });

/** @param {number} status */
const refused = (status) => (/** @type {unknown} */ e) => e instanceof HelixError && e.status === status;

test("reads the repository", async () => {
  assert.equal((await rg.health()).ok, true);
  assert.ok((await rg.repo()).nodes["file"]);
  assert.ok((await rg.graph({ level: "symbol", focus: symbol })).nodes.length > 0);
  assert.equal((await rg.symbol(symbol)).node.id, symbol);
  assert.ok(Array.isArray(await rg.impact([symbol], { depth: 2 })));
  assert.equal((await rg.symbols("price"))[0]?.id.includes("price"), true);
});

test("runs a transaction and follows its events", async () => {
  const stop = new AbortController();
  const seen = /** @type {string[]} */ ([]);
  const following = (async () => {
    for await (const e of rg.stream({ after: -1, signal: stop.signal })) seen.push(e.ref);
  })();
  await new Promise((f) => setTimeout(f, 300));
  const a = await rg.register({ agent_id: "ts", title: "from TypeScript", intended_writes: [symbol], create_worktree: false });
  assert.equal((await rg.transaction(a.id)).transaction.title, "from TypeScript");
  for (let i = 0; i < 60 && !seen.includes(a.id); i++) await new Promise((f) => setTimeout(f, 50));
  stop.abort();
  await following;
  assert.ok(seen.includes(a.id));
  assert.ok((await rg.lookup("price")).length > 0);
  assert.ok(Array.isArray(await rg.waitingFor(a.id)));
  assert.ok(Array.isArray((await rg.adoptedSchedule()).orders));
  assert.equal(typeof (await rg.digest(a.id, false)), "string");
  assert.equal((await rg.abort(a.id, "done")).state, "aborted");
  assert.ok((await rg.context({ task: "change the price", token_budget: 500 })).rendered.length > 0);
});

test("breaking out of a stream releases the connection", async () => {
  for await (const e of rg.stream()) { assert.ok(e.seq > 0); break; }
});

test("reports refusals and unreachable servers", async () => {
  await assert.rejects(rg.symbol("missing.py::nothing"), refused(404));
  await assert.rejects(rg.diff("--output=x"), refused(400));
  // @ts-expect-error agent_id is required
  await assert.rejects(rg.register({ title: "x" }), refused(422));
  await assert.rejects(new Helix({ baseUrl: "http://127.0.0.1:9" }).health(), refused(0));
});
