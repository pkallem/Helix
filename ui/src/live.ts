import { useSyncExternalStore } from "react";
import { get, invalidate, COORDINATION } from "./api";
import type { RGEvent } from "./types";

export type LiveState = "connecting" | "live" | "polling" | "offline";
interface Snap { state: LiveState; events: RGEvent[]; dropped: number }

const KEEP = 500;

let snap: Snap = { state: "connecting", events: [], dropped: 0 };
const listeners = new Set<() => void>();
const set = (s: Partial<Snap>) => { snap = { ...snap, ...s }; listeners.forEach((f) => f()); };

/** Which cached paths a given event type makes out of date. */
export function pathsFor(type: string): string[] {
  if (type.startsWith("genome")) return ["/repo", "/graph", "/symbol", "/timeline", "/health", "/impact", ...COORDINATION];
  if (type.startsWith("memory")) return ["/memory"];
  if (type.startsWith("commit")) return COORDINATION;
  if (type.startsWith("contract")) return ["/contracts", "/symbol"];
  if (type.startsWith("tx") || type.startsWith("conflict") || type.startsWith("verify") || type.startsWith("notif") || type.startsWith("schedule") || type.startsWith("witness"))
    return ["/transactions", "/conflicts", "/notifications", "/reports", "/schedule"];
  return [];
}

let pending = new Set<string>();
let timer: ReturnType<typeof setTimeout> | undefined;

export function receive(evs: RGEvent[], fresh = true) {
  const last = snap.events.at(-1)?.seq ?? 0;
  const next = evs.filter((e) => e && typeof e.seq === "number" && e.seq > last);
  if (!next.length) return;
  const all = [...snap.events, ...next];
  set({ events: all.slice(-KEEP), dropped: snap.dropped + Math.max(0, all.length - KEEP) });
  if (!fresh) return;
  next.forEach((e) => pathsFor(e.type).forEach((p) => pending.add(p)));
  // Bursts are normal (one commit revalidates everyone), so refetch once per burst.
  timer ??= setTimeout(() => { const p = [...pending]; pending = new Set(); timer = undefined; if (p.length) void invalidate(...p); }, 250);
}

export function startLive(): () => void {
  let stopped = false, es: EventSource | null = null, poll: ReturnType<typeof setTimeout> | undefined, failures = 0;
  const after = () => snap.events.at(-1)?.seq ?? 0;

  const catchUp = async (fresh: boolean) => {
    for (let page = 0; page < 40; page++) {
      const evs = await get<RGEvent[]>("/events", { after: after() });
      if (!Array.isArray(evs) || !evs.length) return;
      const before = after();
      receive(evs, fresh);
      if (after() === before) return;
    }
  };
  const startPolling = () => {
    clearTimeout(poll);
    const tick = async () => {
      if (stopped) return;
      try { await catchUp(true); set({ state: "polling" }); failures = 0; } catch { set({ state: "offline" }); failures++; }
      poll = setTimeout(tick, Math.min(15_000, 2_500 * (1 + failures)));
      // A recovered server gets its stream back.
      if (snap.state === "polling" && !es) connect();
    };
    void tick();
  };
  const onMsg = (m: MessageEvent) => {
    try { const d = JSON.parse(m.data); receive(Array.isArray(d) ? d : [d]); } catch { /* keep-alives and comments */ }
  };
  const connect = () => {
    if (stopped || typeof EventSource === "undefined") return;
    es = new EventSource(`/api/events/stream?after=${after()}`);
    es.onopen = () => { clearTimeout(poll); set({ state: "live" }); };
    es.onmessage = onMsg;
    es.onerror = () => { es?.close(); es = null; if (!stopped) { set({ state: "offline" }); clearTimeout(poll); poll = setTimeout(startPolling, 1000); } };
  };
  catchUp(false).then(connect, () => { set({ state: "offline" }); poll = setTimeout(startPolling, 2000); });
  return () => { stopped = true; es?.close(); clearTimeout(poll); };
}

export const useLive = () =>
  useSyncExternalStore((f) => { listeners.add(f); return () => listeners.delete(f); }, () => snap);
