// The browser half of record_dashboard.py: does what it is told on stdin, one JSON object per line, and answers each with one line.
import { createRequire } from "node:module";
import { createInterface } from "node:readline";

const { chromium } = createRequire(new URL("../ui/package.json", import.meta.url))("playwright-core");
const [width, height, scale] = process.argv.slice(2).map(Number);
const browser = await chromium.launch({ channel: "chrome", headless: true });
const page = await (await browser.newContext({ viewport: { width, height }, deviceScaleFactor: scale, colorScheme: "dark" })).newPage();
const problems = [];
page.on("pageerror", (e) => problems.push(e.message));
page.on("console", (m) => { if (["error", "warning"].includes(m.type())) problems.push(m.text()); });

const center = async (l) => { await l.waitFor({ timeout: 15_000 }); const b = await l.boundingBox(); return [b.x + b.width / 2, b.y + b.height / 2]; };
const find = (c) => (c.name ? page.getByRole(c.role ?? "link", { name: new RegExp(c.name) }) : page.locator(c.css)).first();
const DO = {
  goto: async (c) => { await page.goto(c.url); await page.waitForSelector("main > *"); },
  where: async (c) => center(find(c)),
  move: async (c) => page.mouse.move(c.x, c.y),
  click: async (c) => page.mouse.click(c.x, c.y),
  // Polled from outside, because the page's security policy refuses the eval that waitForFunction needs.
  see: async (c) => {
    const until = Date.now() + (c.ms ?? 60_000);
    while (!(await page.locator("body").innerText()).includes(c.text)) {
      if (Date.now() > until) throw new Error(`never saw: ${c.text}`);
      await page.waitForTimeout(60);
    }
  },
  scroll: async (c) => { await page.evaluate((h) => [...document.querySelectorAll("h3")].find((e) => e.textContent.startsWith(h))?.scrollIntoView({ block: "start" }), c.to); },
  wait: async (c) => page.waitForTimeout(c.ms),
  shot: async (c) => { await page.screenshot({ path: c.path }); },
  text: async () => page.locator("body").innerText(),
  problems: async () => problems,
};
for await (const line of createInterface({ input: process.stdin })) {
  const c = JSON.parse(line);
  let out;
  try { out = { ok: (await DO[c.do](c)) ?? null }; } catch (e) { out = { error: String(e.message ?? e) }; }
  console.log(JSON.stringify(out));
}
// Chrome sometimes takes very long to say goodbye; playwright kills it when this process exits.
await Promise.race([browser.close(), new Promise((r) => setTimeout(r, 5000))]);
process.exit(0);
