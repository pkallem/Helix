import { existsSync, readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";
import type { Plugin } from "vite";

const esc = (s: string) => s.replace(/[&<>"]/g, (c) => `&#${c.charCodeAt(0)};`);
const FILE = /^(licen[cs]e|copying|notice|ofl)([.-].*)?$/i;

/** The package directory a module came from, or null for our own source and virtual modules. */
export function packageDir(id: string): string | null {
  const m = /^(.*\/node_modules\/(?:@[^/]+\/)?[^/]+)\//.exec(id.replace(/^\0/, "").split("?")[0]);
  return m && existsSync(join(m[1], "package.json")) ? m[1] : null;
}

/**
 * Put the licence of every package that ends up in the bundle, fonts included, into dist/licenses.
 * The list comes from the module graph, so it cannot fall behind the dependencies. A package without a
 * licence text stops the build, because shipping it silently would break its terms.
 */
export function licences(): Plugin {
  return {
    name: "licences",
    apply: "build",
    generateBundle() {
      const dirs = [...new Set([...this.getModuleIds()].map(packageDir).filter((d): d is string => d !== null))];
      const rows = dirs.map((dir) => {
        const pkg = JSON.parse(readFileSync(join(dir, "package.json"), "utf8")) as { name: string; version: string; license?: string };
        const files = readdirSync(dir).filter((f) => FILE.test(f)).sort();
        if (!files.length) this.error(`${pkg.name} ships no licence text; add one before bundling it`);
        const name = `${pkg.name.replace(/^@/, "").replace(/\//g, "-")}-${pkg.version}.txt`;
        this.emitFile({ type: "asset", fileName: `licenses/${name}`, source: files.map((f) => readFileSync(join(dir, f), "utf8")).join("\n\n") });
        return { ...pkg, file: name };
      }).sort((a, b) => a.name.localeCompare(b.name));
      this.emitFile({ type: "asset", fileName: "licenses/index.html", source: `<!doctype html><html lang="en"><meta charset="utf-8"><meta name="color-scheme" content="light dark"><title>Licences | Helix</title>
<style>body{font:15px/1.5 system-ui,sans-serif;margin:32px;max-width:640px}td,th{text-align:left;padding:3px 24px 3px 0}</style>
<h1>Licences</h1><p>Open source fonts and libraries included in this page.</p>
<table><tr><th>Package</th><th>Version</th><th>Licence</th></tr>
${rows.map((r) => `<tr><td><a href="${esc(encodeURIComponent(r.file))}">${esc(r.name)}</a></td><td>${esc(r.version)}</td><td>${esc(r.license ?? "see text")}</td></tr>`).join("\n")}
</table></html>
` });
    },
  };
}
