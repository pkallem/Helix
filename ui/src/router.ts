import { useSyncExternalStore } from "react";

export interface Route { view: string; arg: string | null; q: URLSearchParams }

export function parseHash(hash: string): Route {
  const [path, query = ""] = hash.replace(/^#\/?/, "").split(/\?(.*)/s);
  const [view, ...rest] = path.split("/");
  let arg: string | null = rest.join("/") || null;
  try { arg = arg && decodeURIComponent(arg); } catch { arg = null; }
  return { view: view || "architecture", arg, q: new URLSearchParams(query) };
}

const subscribe = (f: () => void) => {
  window.addEventListener("hashchange", f);
  return () => window.removeEventListener("hashchange", f);
};

export function useRoute(): Route {
  return parseHash(useSyncExternalStore(subscribe, () => window.location.hash));
}

/** Link to a view. The open symbol panel (`sym`) survives navigation unless told otherwise. */
export function href(view: string, arg?: string | null, params: Record<string, string | null | undefined> = {}): string {
  const q = new URLSearchParams();
  const sym = parseHash(window.location.hash).q.get("sym");
  for (const [k, v] of Object.entries({ sym, ...params })) if (v) q.set(k, v);
  const s = q.toString();
  return `#/${view}${arg ? "/" + encodeURIComponent(arg) : ""}${s ? "?" + s : ""}`;
}

export const go = (...a: Parameters<typeof href>) => { window.location.hash = href(...a); };

/** Change query parameters of the current view, keeping the rest. */
export function setParams(params: Record<string, string | null>, replace = false) {
  const { view, arg, q } = parseHash(window.location.hash);
  const next: Record<string, string | null> = Object.fromEntries(q);
  const h = href(view, arg, { ...next, ...params });
  if (h === window.location.hash) return;
  if (replace) {
    window.history.replaceState(null, "", h);
    window.dispatchEvent(new HashChangeEvent("hashchange"));
  } else window.location.hash = h;
}

export const openSymbol = (id: string | null) => setParams({ sym: id });
