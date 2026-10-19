// Opens every view of the built UI in the installed Chrome and saves a picture of each.
// node dev/screenshots.mjs [outDir]            against invented data
// URL=http://127.0.0.1:7461 node dev/...       against a running server
import { mkdirSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { chromium } from "playwright-core";
import { startMock } from "./mock-server.mjs";

const out = process.argv[2] ?? join(tmpdir(), "helix-shots");
mkdirSync(out, { recursive: true });
const only = process.env.ONLY?.split(",");
const U = encodeURIComponent("shop/core/users.py::get_user");
const VIEWS = {
  architecture: "#/architecture", focus: `#/architecture?focus=${U}`, timeline: "#/timeline", hotspots: "#/timeline?tab=hotspots", drift: "#/timeline?tab=drift", cochange: "#/timeline?tab=cochange",
  impact: `#/impact?ids=${encodeURIComponent('["shop/core/users.py::get_user"]')}`, contracts: `#/contracts/${U}`, transactions: "#/transactions/tx_b2c9", conflicts: "#/conflicts", schedule: "#/schedule",
  reports: "#/reports", memory: "#/memory", research: "#/research", symbol: `#/conflicts?sym=${U}`,
};
const browser = await chromium.launch({ channel: "chrome", headless: true });
let problems = 0;
async function shoot(label, url, views, viewport, colorScheme) {
  const page = await (await browser.newContext({ viewport, colorScheme })).newPage();
  page.on("console", (m) => { if (["error", "warning"].includes(m.type())) { problems++; console.log(`[${label}] ${m.type()}: ${m.text()}`); } });
  page.on("pageerror", (e) => { problems++; console.log(`[${label}] ${e.message}`); });
  page.on("request", (r) => { if (!r.url().startsWith(url) && !/^(data|blob):/.test(r.url())) { problems++; console.log(`[${label}] outside request: ${r.url()}`); } });
  for (const [name, hash] of Object.entries(views)) {
    if (only && !only.includes(name)) continue;
    await page.goto(`${url}/${hash}`);
    await page.waitForSelector("main > *");
    // Polled from outside: waitForFunction needs eval, which the page's security policy rightly refuses.
    const until = Date.now() + 60_000;
    while (await page.evaluate(() => !!document.querySelector(".loading, .busy"))) {
      if (Date.now() > until) { problems++; console.log(`[${label}] ${name}: still loading`); break; }
      await page.waitForTimeout(100);
    }
    await page.waitForTimeout(name === "architecture" || name === "focus" ? 900 : 250);
    const wide = await page.evaluate(() => { const m = document.querySelector("main"); return [document.documentElement.scrollWidth - innerWidth, m.scrollWidth - m.clientWidth]; });
    if (wide.some((x) => x > 0)) { problems++; console.log(`[${label}] ${name}: overflows sideways by ${wide}`); }
    await page.screenshot({ path: join(out, `${label}-${name}.png`) });
  }
  await page.close();
}
if (process.env.URL) {
  // Use what is really there: a symbol in conflict if any, and the transactions' own default.
  const get = async (p) => (await fetch(process.env.URL + "/api" + p)).json();
  const id = (await get("/conflicts"))[0]?.symbols[0] ?? (await get("/graph?level=symbol&limit=1")).nodes[0].id;
  const swap = (h) => h.replace("/tx_b2c9", "").replaceAll(U, encodeURIComponent(id)).replace(encodeURIComponent('["shop/core/users.py::get_user"]'), encodeURIComponent(JSON.stringify([id])));
  await shoot("real", process.env.URL, Object.fromEntries(Object.entries(VIEWS).map(([k, v]) => [k, swap(v)])), { width: 1440, height: 900 }, "light");
} else {
  const s = await startMock({ port: 0 }), e = await startMock({ port: 0, mode: "empty" }), l = await startMock({ port: 0, mode: "large" });
  const at = (x) => `http://127.0.0.1:${x.port}`;
  await shoot("light", at(s), VIEWS, { width: 1440, height: 900 }, "light");
  await shoot("dark", at(s), VIEWS, { width: 1440, height: 900 }, "dark");
  await shoot("small", at(s), VIEWS, { width: 1280, height: 680 }, "light");
  await shoot("empty", at(e), Object.fromEntries(Object.entries(VIEWS).filter(([k]) => !["focus", "symbol", "impact"].includes(k)).map(([k, v]) => [k, v.replace(/\/(tx_|shop).*$/, "")])), { width: 1280, height: 680 }, "light");
  await shoot("large", at(l), { architecture: "#/architecture" }, { width: 1440, height: 900 }, "light");
  s.close(); e.close(); l.close();
}
await browser.close();
console.log(`${out}: ${problems} problems`);
process.exit(problems ? 1 : 0);
