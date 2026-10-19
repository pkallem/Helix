import { Component, lazy, Suspense, useEffect, useRef, useState, type ReactNode } from "react";
import { useApi } from "./api";
import { Sha, SymbolSearch, rowKeys } from "./components";
import { Glyph, LEVELS, type Level } from "./epistemics";
import { startLive, useLive } from "./live";
import { go, href, openSymbol, useRoute } from "./router";
import { SymbolPanel } from "./SymbolPanel";
import type { Conflict, Health, RepoInfo, Transaction } from "./types";
import { ConflictsView } from "./views/Conflicts";
import { ContractsView } from "./views/Contracts";
import { ImpactView } from "./views/Impact";
import { MemoryView } from "./views/Memory";
import { ReportsView } from "./views/Reports";
import { ResearchView } from "./views/Research";
import { ScheduleView } from "./views/Schedule";
import { TimelineView } from "./views/Timeline";
import { TransactionsView } from "./views/Transactions";

const ArchitectureView = lazy(() => import("./views/Architecture"));

const VIEWS: { id: string; name: string; key: string; group: string; el: () => ReactNode }[] = [
  { id: "architecture", name: "Architecture", key: "a", group: "Code", el: () => <ArchitectureView /> },
  { id: "timeline", name: "Evolution", key: "e", group: "Code", el: () => <TimelineView /> },
  { id: "impact", name: "Impact", key: "i", group: "Code", el: () => <ImpactView /> },
  { id: "contracts", name: "Contracts", key: "k", group: "Code", el: () => <ContractsView /> },
  { id: "transactions", name: "Transactions", key: "t", group: "Agents", el: () => <TransactionsView /> },
  { id: "conflicts", name: "Conflicts", key: "c", group: "Agents", el: () => <ConflictsView /> },
  { id: "schedule", name: "Schedule", key: "s", group: "Agents", el: () => <ScheduleView /> },
  { id: "reports", name: "Verification", key: "v", group: "Agents", el: () => <ReportsView /> },
  { id: "memory", name: "Memory", key: "m", group: "Knowledge", el: () => <MemoryView /> },
  { id: "research", name: "Research", key: "r", group: "Knowledge", el: () => <ResearchView /> },
];

export type Theme = "auto" | "light" | "dark";
const THEMES: Theme[] = ["auto", "light", "dark"];
const readTheme = (): Theme => {
  try { const t = localStorage.getItem("rg-theme") as Theme; return THEMES.includes(t) ? t : "auto"; } catch { return "auto"; }
};

export function applyTheme(t: Theme) {
  const dark = t === "dark" || (t === "auto" && window.matchMedia?.("(prefers-color-scheme: dark)").matches);
  document.documentElement.dataset.theme = dark ? "dark" : "light";
  window.dispatchEvent(new Event("rg-theme"));
}

/** One broken view must not take the workspace down. */
class Guard extends Component<{ children: ReactNode }, { error: Error | null }> {
  state = { error: null as Error | null };
  static getDerivedStateFromError(error: Error) { return { error }; }
  render() {
    if (!this.state.error) return this.props.children;
    return (
      <div className="empty problem" role="alert"><h3>This view failed to draw</h3><p>{this.state.error.message}</p>
        <button type="button" className="btn" onClick={() => this.setState({ error: null })}>Draw it again</button></div>
    );
  }
}

const KEYS: [string, string][] = [
  ["/", "Find a symbol"], ["g then a letter", "Go to a view (letters are shown in the sidebar)"],
  ["j k or arrows", "Move through a list"], ["Enter", "Open the focused row"], ["Esc", "Close the symbol panel"], ["?", "Show this list"],
];

export function App() {
  const route = useRoute();
  const live = useLive();
  const health = useApi<Health>("/health");
  const repo = useApi<RepoInfo>("/repo");
  const conflicts = useApi<Conflict[]>("/conflicts");
  const txs = useApi<Transaction[]>("/transactions");
  const [theme, setTheme] = useState<Theme>(readTheme);
  const search = useRef<HTMLDivElement>(null);
  const help = useRef<HTMLDialogElement>(null);
  const main = useRef<HTMLElement>(null);
  const view = VIEWS.find((v) => v.id === route.view);
  const sym = route.q.get("sym");

  useEffect(() => startLive(), []);
  useEffect(() => {
    applyTheme(theme);
    try { localStorage.setItem("rg-theme", theme); } catch { /* private mode */ }
    const m = window.matchMedia?.("(prefers-color-scheme: dark)");
    const f = () => applyTheme(theme);
    m?.addEventListener("change", f);
    return () => m?.removeEventListener("change", f);
  }, [theme]);
  useEffect(() => { document.title = `${view?.name ?? "Not found"} | Helix`; }, [view]);

  useEffect(() => {
    let g = 0;
    const onKey = (e: globalThis.KeyboardEvent) => {
      const t = e.target as HTMLElement;
      if (e.defaultPrevented || e.metaKey || e.ctrlKey || e.altKey || document.querySelector("dialog[open]")) return;
      if (t.closest?.("input:not([type=radio]):not([type=checkbox]):not([type=range]),textarea,select")) { if (e.key === "Escape") t.blur(); return; }
      if (g && Date.now() - g < 1200) {
        g = 0;
        const v = VIEWS.find((x) => x.key === e.key);
        if (v) { e.preventDefault(); go(v.id); main.current?.focus(); return; }
      }
      if (e.key === "g") g = Date.now();
      else if (e.key === "/") { e.preventDefault(); search.current?.querySelector("input")?.focus(); }
      else if (e.key === "?") help.current?.showModal();
      else if (e.key === "Escape") openSymbol(null);
      else if (e.key === "j" || e.key === "k") {
        // Nothing in the list has focus yet: enter it at the selected row.
        const list = main.current?.querySelector<HTMLElement>(".master");
        (list?.querySelector<HTMLElement>("[data-row][aria-current=true]") ?? list?.querySelector<HTMLElement>("[data-row]"))?.focus();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const OPEN = ["suspected", "detected", "verified_regression", "unverified"];
  const badge: Record<string, [number, string]> = {
    conflicts: [conflicts.data?.filter((c) => OPEN.includes(c.status)).length ?? 0, "open"],
    transactions: [txs.data?.filter((t) => !["committed", "aborted"].includes(t.state)).length ?? 0, "in progress"],
  };
  const root = health.data?.root ?? "";
  const branch = repo.data?.branch;

  return (
    <div className={`app${sym ? " with-panel" : ""}`}>
      <a className="skip" href="#main" onClick={(e) => { e.preventDefault(); main.current?.focus(); }}>Skip to content</a>
      <aside className="side">
        <div className="brand"><img src="/icon.svg" width="20" height="20" alt="" />Helix</div>
        <nav aria-label="Views" onKeyDown={rowKeys}>
          {["Code", "Agents", "Knowledge"].map((g) => (
            <div key={g} className="group"><h2>{g}</h2>
              {VIEWS.filter((v) => v.group === g).map((v) => (
                <a key={v.id} data-row href={href(v.id)} aria-current={v.id === route.view ? "page" : undefined} aria-keyshortcuts={`g ${v.key}`}>
                  {v.name}
                  {badge[v.id]?.[0] > 0 && <span className="count" title={`${badge[v.id][0]} ${badge[v.id][1]}`}>{badge[v.id][0]}</span>}
                  <kbd aria-hidden="true">{v.key}</kbd>
                </a>
              ))}
            </div>
          ))}
        </nav>
        <details className="key" open>
          <summary>How we know</summary>
          <ul>{(Object.keys(LEVELS) as Level[]).filter((l) => l !== "settled").map((l) => (
            <li key={l} title={LEVELS[l].means} className={`lv-${l}`}><Glyph level={l} /><span>{LEVELS[l].name}</span><i className={LEVELS[l].line} /></li>
          ))}</ul>
        </details>
      </aside>
      <header className="top">
        <div className="repo" title={root}>
          <strong>{root.split("/").filter(Boolean).at(-1) ?? "No repository"}</strong>
          {branch && <span>{branch}</span>}
          {health.data && <Sha value={health.data.head} />}
        </div>
        <div className="find" ref={search}><SymbolSearch onPick={openSymbol} placeholder="Find a symbol  ( / )" /></div>
        <span className={`live ${live.state}`} role="status" title={{
          live: "Events arrive as they happen.", connecting: "Opening the event stream.",
          polling: "The event stream is not available, so this page asks every few seconds.", offline: "The server is not answering. What you see may be old.",
        }[live.state]}><i aria-hidden="true" />{{ live: "Live", connecting: "Connecting", polling: "Polling", offline: "Offline" }[live.state]}</span>
        <button type="button" className="btn quiet" onClick={() => setTheme(THEMES[(THEMES.indexOf(theme) + 1) % 3])}>Theme: {theme}</button>
        <button type="button" className="btn quiet" aria-label="Keyboard shortcuts" onClick={() => help.current?.showModal()}>?</button>
      </header>
      <main id="main" ref={main} tabIndex={-1}>
        <Guard key={route.view}>
          <Suspense fallback={<p className="loading">Loading view</p>}>
            {view ? view.el() : <div className="empty"><h3>There is no view at this address</h3><p><a href={href("architecture")}>Open the architecture graph</a></p></div>}
          </Suspense>
        </Guard>
      </main>
      {sym && <Guard key={sym}><SymbolPanel id={sym} /></Guard>}
      <dialog ref={help} className="dialog">
        <h2>Keyboard shortcuts</h2>
        <dl className="keys">{KEYS.map(([k, v]) => <div key={k}><dt><kbd>{k}</kbd></dt><dd>{v}</dd></div>)}</dl>
        <p className="dim about">Fonts and libraries in this page are open source. <a href="/licenses/index.html" target="_blank" rel="noreferrer">Read their licences</a></p>
        <form method="dialog"><footer><button className="btn primary">Close</button></footer></form>
      </dialog>
    </div>
  );
}
