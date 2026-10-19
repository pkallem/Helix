import { useEffect, useId, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import type { UseQueryResult } from "@tanstack/react-query";
import { ApiError, useApi } from "./api";
import { CMD } from "./commands";
import { openSymbol } from "./router";
import type { GNode, Signature } from "./types";

// ---------------------------------------------------------------- text helpers

const PREFIX = /^(endpoint|config|package|table|target|build):(?!:)/;

/** Split an id into the dim part (where) and the part people read (what). */
export function splitId(id: string): { where: string; name: string } {
  const at = id.indexOf("::");
  if (at >= 0) return { where: id.slice(0, at), name: id.slice(at + 2) };
  const m = PREFIX.exec(id);
  if (m) return { where: m[1], name: id.slice(m[0].length) };
  const slash = id.lastIndexOf("/");
  return { where: slash >= 0 ? id.slice(0, slash) : "", name: id.slice(slash + 1) };
}

export const words = (s: string) => {
  const t = s.replace(/_/g, " ").replace(/\b(api|db|sha|llm|ci)\b/gi, (m) => m.toUpperCase());
  return t.charAt(0).toUpperCase() + t.slice(1);
};
export const plural = (n: number, one: string, many = one + "s") => `${n.toLocaleString("en")} ${n === 1 ? one : many}`;
export const shortRef = (r: string) => (/^[0-9a-f]{12,}$/i.test(r) ? r.slice(0, 8) : r);

export function ago(ts: number, now = Date.now() / 1000): string {
  if (!ts) return "never";
  const s = Math.max(0, now - ts);
  if (s < 60) return `${Math.floor(s)}s ago`;
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`;
  if (s < 86400 * 60) return `${Math.floor(s / 86400)}d ago`;
  return new Date(ts * 1000).toISOString().slice(0, 10);
}

export function renderSignature(name: string, s: Signature): string {
  let star = false;
  const ps = s.params.flatMap((p) => {
    const lead: string[] = [];
    if (p.kind === "keyword" && !star) { lead.push("*"); star = true; }
    if (p.kind === "vararg") star = true;
    const pre = p.kind === "vararg" ? "*" : p.kind === "kwarg" ? "**" : "";
    const bare = p.name.replace(/^\*+/, "");
    return [...lead, `${pre}${bare}${p.annotation ? `: ${p.annotation}` : ""}${p.default != null ? (p.annotation ? " = " : "=") + p.default : ""}`];
  });
  return `${s.is_async ? "async " : ""}${name}(${ps.join(", ")})${s.returns ? ` -> ${s.returns}` : ""}`;
}

/** Exceptions the analysis saw a function raise, one term each so that a change to one stands out. */
export const raisesOf = (s: Signature | null | undefined): string[] => (s?.raises ?? []).map((r) => `raises ${r}`);

/** The part of two lines that differs, after the common start and end, cut at word boundaries. */
export function changedPart(a: string, b: string): { start: number; endA: number; endB: number } {
  const word = (s: string, i: number) => i > 0 && i < s.length && /\w/.test(s[i - 1]) && /\w/.test(s[i]);
  const n = Math.min(a.length, b.length);
  let start = 0, tail = 0;
  while (start < n && a[start] === b[start]) start++;
  while (word(a, start) || word(b, start)) start--;
  while (tail < n - start && a[a.length - 1 - tail] === b[b.length - 1 - tail]) tail++;
  while (tail > 0 && (word(a, a.length - tail) || word(b, b.length - tail))) tail--;
  return { start, endA: a.length - tail, endB: b.length - tail };
}

// ---------------------------------------------------------------- small pieces

/** One term before and after, with the differing part marked. `whole` marks a term that is entirely new or gone. */
export function Delta({ before, after, whole }: { before?: string | null; after?: string | null; whole?: boolean }) {
  const c = before && after ? changedPart(before, after) : null;
  const line = (s: string, end: number) => (c && end > c.start ? <>{s.slice(0, c.start)}<mark>{s.slice(c.start, end)}</mark>{s.slice(end)}</> : whole && !c ? <mark>{s}</mark> : s);
  return <div className="delta">{before && <del>{line(before, c?.endA ?? 0)}</del>}{after && <ins>{line(after, c?.endB ?? 0)}</ins>}</div>;
}

/** A signature and, below it, what the function raises. */
export const SignatureView = ({ name, s }: { name: string; s: Signature }) => (
  <>
    <Code text={renderSignature(name, s)} />
    {s.raises.length > 0 && <p className="raises"><span className="dim">Raises</span> {s.raises.map((r, i) => <code key={i}>{r}</code>)}</p>}
  </>
);

/** Server prose. `Backticks` become code; everything stays text. */
export const Prose = ({ children }: { children: string }) => (
  <>{children.split(/`([^`\n]+)`/).map((s, i) => (i % 2 ? <code key={i}>{s}</code> : s))}</>
);

export const Sha = ({ value }: { value: string | null | undefined }) =>
  value ? <code className="sha" title={value}>{shortRef(value)}</code> : <span className="dim">none</span>;

export function Time({ ts }: { ts: number }) {
  const [, tick] = useState(0);
  useEffect(() => { const t = setInterval(() => tick((n) => n + 1), 20_000); return () => clearInterval(t); }, []);
  return ts ? <time dateTime={new Date(ts * 1000).toISOString()} title={new Date(ts * 1000).toLocaleString()}>{ago(ts)}</time> : <span className="dim">never</span>;
}

export function SymbolLink({ id, wrap, nameOnly }: { id: string; wrap?: boolean; nameOnly?: boolean }) {
  const { where, name } = splitId(id);
  return (
    <button type="button" className={`symlink${wrap ? " wrap" : ""}`} title={id}
      onClick={(e) => { e.stopPropagation(); openSymbol(id); }}>
      <span className="name">{name}</span>{!nameOnly && where && <span className="where">{where}</span>}
    </button>
  );
}

export function Command({ children }: { children: string }) {
  const [done, setDone] = useState("");
  return (
    <span className="command">
      <code>{children}</code>
      <button type="button" className="btn small" onClick={async () => {
        try { await navigator.clipboard.writeText(children); setDone("Copied"); } catch { setDone("Select it to copy"); }
        setTimeout(() => setDone(""), 1600);
      }}>{done || "Copy"}</button>
    </span>
  );
}

export const Empty = ({ title, children, command }: { title: string; children?: ReactNode; command?: string }) => (
  <div className="empty" role="status">
    <h3>{title}</h3>
    {children && <p>{children}</p>}
    {command && <Command>{command}</Command>}
  </div>
);

export function Problem({ error, retry }: { error: Error; retry?: () => void }) {
  const offline = error instanceof ApiError && error.status === 0;
  return (
    <div className="empty problem" role="alert">
      <h3>{offline ? "No connection to the server" : "The server could not answer"}</h3>
      <p>{offline ? "Start it in the repository you want to look at." : error.message}</p>
      {offline && <Command>{CMD.serve}</Command>}
      {retry && <button type="button" className="btn" onClick={retry}>Try again</button>}
    </div>
  );
}

/** Loading, failure and data for one query. Old data stays on screen while new data loads. */
export function Async<T>({ q, children, what }: { q: UseQueryResult<T, Error>; children: (d: T) => ReactNode; what: string }) {
  if (q.data !== undefined && q.data !== null) {
    return (
      <>
        {q.error && <p className="banner" role="alert">Showing the last known {what}. Refresh failed: {q.error.message}</p>}
        {children(q.data)}
      </>
    );
  }
  if (q.error) return <Problem error={q.error} retry={() => void q.refetch()} />;
  return <p className="loading" role="status">Loading {what}</p>;
}

/** History is analysed within a time budget, so an answer can be partial. Asking again continues it. */
export const Partial = ({ q, children }: { q: { refetch: () => unknown; isFetching: boolean }; children: ReactNode }) => (
  <div className="banner partial" role="status"><span>{children}</span>
    <button type="button" className="btn small" disabled={q.isFetching} onClick={() => void q.refetch()}>{q.isFetching ? "Analysing" : "Continue analysis"}</button></div>
);

export const Section = ({ title, count, children, aside }: { title: string; count?: number; children: ReactNode; aside?: ReactNode }) => (
  <section className="section">
    <header><h3>{title}{count !== undefined && <span className="count">{count}</span>}</h3>{aside}</header>
    {children}
  </section>
);

export const Facts = ({ rows }: { rows: [string, ReactNode][] }) => (
  <dl className="facts">{rows.map(([k, v]) => <div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}</dl>
);

export function Choice<T extends string>({ label, value, options, onChange }: {
  label: string; value: T; options: readonly (readonly [T, string])[]; onChange: (v: T) => void;
}) {
  const name = useId();
  return (
    <fieldset className="choice"><legend className="vh">{label}</legend>
      {options.map(([v, text]) => (
        <label key={v}><input type="radio" name={name} checked={v === value} onChange={() => onChange(v)} /><span>{text}</span></label>
      ))}
    </fieldset>
  );
}

/** A button that opens a small panel of controls. Closes on Escape and on outside clicks. */
export function Popover({ label, children }: { label: ReactNode; children: ReactNode }) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const out = (e: PointerEvent) => { if (!ref.current?.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("pointerdown", out);
    return () => document.removeEventListener("pointerdown", out);
  }, [open]);
  return (
    <div className="popover" ref={ref} onKeyDown={(e) => {
      if (e.key === "Escape" && open) { e.stopPropagation(); setOpen(false); ref.current?.querySelector("button")?.focus(); }
    }}>
      <button type="button" className="btn" aria-expanded={open} onClick={() => setOpen(!open)}>{label}</button>
      {open && <div className="pop">{children}</div>}
    </div>
  );
}

/** Irreversible or outward-facing actions ask first. */
export function Confirm({ label, title, body, onConfirm, disabled, reason, danger }: {
  label: string; title: string; body: ReactNode; onConfirm: (reason: string) => void; disabled?: boolean; reason?: string; danger?: boolean;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const [text, setText] = useState("");
  return (
    <>
      <button type="button" className="btn" disabled={disabled} onClick={() => ref.current?.showModal()}>{label}</button>
      <dialog ref={ref} className="dialog" onKeyDown={(e) => e.stopPropagation()}>
        <form method="dialog" onSubmit={(e) => { e.preventDefault(); ref.current?.close(); onConfirm(text.trim()); setText(""); }}>
          <h2>{title}</h2>
          <div className="prose">{body}</div>
          {reason && <label className="field">{reason}<input value={text} onChange={(e) => setText(e.target.value)} autoFocus /></label>}
          <footer>
            <button type="button" className="btn" onClick={() => ref.current?.close()}>Cancel</button>
            <button type="submit" className={`btn primary${danger ? " danger" : ""}`} disabled={!!reason && !text.trim()}>{label}</button>
          </footer>
        </form>
      </dialog>
    </>
  );
}

/** Arrow keys, j and k, Home and End move between `[data-row]` elements inside the container. */
export function rowKeys(e: KeyboardEvent<HTMLElement>) {
  if ((e.target as HTMLElement).closest("input,textarea,select") || e.metaKey || e.ctrlKey || e.altKey) return;
  const step = { ArrowDown: 1, j: 1, ArrowUp: -1, k: -1, Home: -Infinity, End: Infinity }[e.key];
  if (step === undefined) return;
  const rows = [...e.currentTarget.querySelectorAll<HTMLElement>("[data-row]")];
  if (!rows.length) return;
  const at = rows.findIndex((r) => r === document.activeElement || r.contains(document.activeElement));
  const to = rows[Math.max(0, Math.min(rows.length - 1, at < 0 ? 0 : at + step))];
  e.preventDefault();
  to.focus();
  to.scrollIntoView?.({ block: "nearest" });
}

/** List on the left, detail on the right. The first row is shown when nothing is chosen. */
export const Split = ({ list, detail, label, wide }: { list: ReactNode; detail: ReactNode; label: string; wide?: boolean }) => (
  <div className={`split${wide ? " wide" : ""}`}>
    <nav className="master" aria-label={label} onKeyDown={rowKeys}>{list}</nav>
    <div className="detail" tabIndex={-1}>{detail}</div>
  </div>
);

export const Code = ({ text, start }: { text: string; start?: number }) => (
  <pre className="code" tabIndex={0}>
    {text.replace(/\n$/, "").split("\n").map((l, i) => (
      <span key={i} className="ln">{start !== undefined && <i>{start + i}</i>}{l || " "}{"\n"}</span>
    ))}
  </pre>
);

/** Long lists are cut, and the cut is stated. */
export function Capped<T>({ items, cap = 40, render, noun = "row" }: { items: T[]; cap?: number; render: (t: T, i: number) => ReactNode; noun?: string }) {
  const [n, setN] = useState(cap);
  return (
    <>
      {items.slice(0, n).map(render)}
      {items.length > n && (
        <li className="more"><button type="button" className="btn small" onClick={() => setN(n + cap * 5)}>
          Show more ({plural(items.length - n, noun)} not shown)
        </button></li>
      )}
    </>
  );
}

// ---------------------------------------------------------------- symbol search

export function useDebounced<T>(v: T, ms = 180): T {
  const [d, setD] = useState(v);
  useEffect(() => { const t = setTimeout(() => setD(v), ms); return () => clearTimeout(t); }, [v, ms]);
  return d;
}

export function SymbolSearch({ onPick, placeholder = "Find a symbol", label = "Find a symbol", autoFocus }: {
  onPick: (id: string) => void; placeholder?: string; label?: string; autoFocus?: boolean;
}) {
  const [text, setText] = useState("");
  const [open, setOpen] = useState(false);
  const [at, setAt] = useState(0);
  const q = useDebounced(text.trim());
  const res = useApi<GNode[]>(q ? "/symbols" : null, { q, limit: 12 }, { keep: true });
  const list = useId();
  const rows = q && res.data ? res.data : [];
  const pick = (id: string) => { onPick(id); setText(""); setOpen(false); };
  return (
    <div className="combo" onBlur={(e) => { if (!e.currentTarget.contains(e.relatedTarget)) setOpen(false); }}>
      <input type="search" role="combobox" aria-expanded={open && !!q} aria-controls={list} aria-label={label} placeholder={placeholder}
        aria-activedescendant={open && rows[at] ? `${list}-${at}` : undefined}
        value={text} autoFocus={autoFocus} spellCheck={false} autoComplete="off"
        onFocus={() => setOpen(true)}
        onChange={(e) => { setText(e.target.value); setAt(0); setOpen(true); }}
        onKeyDown={(e) => {
          if (e.key === "ArrowDown") { e.preventDefault(); setAt(Math.min(rows.length - 1, at + 1)); }
          else if (e.key === "ArrowUp") { e.preventDefault(); setAt(Math.max(0, at - 1)); }
          else if (e.key === "Enter" && rows[at] && q === text.trim()) { e.preventDefault(); pick(rows[at].id); }
          else if (e.key === "Escape" && text) { e.stopPropagation(); e.preventDefault(); setText(""); }
        }} />
      {open && q && (
        <ul id={list} role="listbox" className="combo-list">
          {rows.map((n, i) => (
            <li key={n.id} id={`${list}-${i}`} role="option" aria-selected={i === at}
              onPointerDown={(e) => { e.preventDefault(); pick(n.id); }} onPointerMove={() => setAt(i)}>
              <span className="name">{splitId(n.id).name}</span><span className="where">{splitId(n.id).where}</span><span className="kind">{words(n.kind)}</span>
            </li>
          ))}
          {!rows.length && <li className="none">{res.error ? res.error.message : res.isFetching ? "Searching" : `No symbol matches "${q}".`}</li>}
        </ul>
      )}
    </div>
  );
}
