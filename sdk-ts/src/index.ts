import type {
  AckResult, AdoptedSchedule, CommitResult,
  Conflict, ContextInput, ContextPackage, Contract, DeclareInput, Edge, Event, GraphView, Health, ImpactItem,
  MemoryEntry, MemoryEntryInput, Node, Notification, RegisterInput, RepoInfo, ScheduleInput, SchedulePlan,
  SemanticDiff, SymbolDetail, Transaction, TransactionDetail, VerificationReport,
} from "./types.js";

export type * from "./types.js";

/** A request the server refused, or `status` 0 when there was no usable answer. */
export class HelixError extends Error {
  readonly status: number;
  constructor(message: string, status: number, options?: ErrorOptions) {
    super(message, options);
    this.name = "HelixError";
    this.status = status;
  }
}

export interface ClientOptions {
  /** Default http://127.0.0.1:7461 */
  baseUrl?: string;
  /** Milliseconds for ordinary requests. Default 60 000. */
  timeoutMs?: number;
  /** Milliseconds for propose, commit, rebase and verify, which run tests. Default 30 minutes. */
  verifyTimeoutMs?: number;
  fetch?: typeof fetch;
}

type Query = Record<string, string | number | boolean | readonly string[] | null | undefined>;
type Row = Record<string, unknown>;
export interface HistoryRow extends Row { sha: string; analyzed?: boolean; truncated?: boolean; boundary?: boolean }

const seg = encodeURIComponent;

function queryString(query: Query): string {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(query)) {
    if (v === undefined || v === null) continue;
    if (Array.isArray(v)) for (const x of v) p.append(k, x);
    else p.append(k, String(v));
  }
  const s = p.toString();
  return s && `?${s}`;
}

export class Helix {
  readonly #base: string;
  readonly #timeout: number;
  readonly #slow: number;
  readonly #fetch: typeof fetch;

  constructor(options: ClientOptions = {}) {
    this.#base = (options.baseUrl ?? "http://127.0.0.1:7461").replace(/\/+$/, "") + "/api";
    this.#timeout = options.timeoutMs ?? 60_000;
    this.#slow = options.verifyTimeoutMs ?? 1_800_000;
    this.#fetch = options.fetch ?? ((...a) => fetch(...a));
  }

  async #send(path: string, init: RequestInit): Promise<Response> {
    let r: Response;
    try {
      r = await this.#fetch(this.#base + path, init);
    } catch (e) {
      throw new HelixError(`cannot reach Helix at ${this.#base}: ${String(e)}`, 0, { cause: e });
    }
    if (r.ok) return r;
    const text = await r.text().catch(() => "");
    let detail: unknown = text.slice(0, 500);
    try { detail = (JSON.parse(text) as { detail?: unknown }).detail ?? detail; } catch { /* not JSON */ }
    throw new HelixError(typeof detail === "string" ? detail : JSON.stringify(detail), r.status);
  }

  async #get<T>(path: string, query: Query = {}): Promise<T> {
    const r = await this.#send(path + queryString(query), { signal: AbortSignal.timeout(this.#timeout) });
    return (await r.json()) as T;
  }

  async #post<T>(path: string, body: object = {}, slow = false): Promise<T> {
    const r = await this.#send(path, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(body),
      signal: AbortSignal.timeout(slow ? this.#slow : this.#timeout),
    });
    return (await r.json()) as T;
  }

  // Repository. `ref` is a commit or branch, or "worktree:" for uncommitted files.
  health() { return this.#get<Health>("/health"); }
  repo() { return this.#get<RepoInfo>("/repo"); }
  graph(q: { ref?: string; level?: "file" | "symbol"; focus?: string; depth?: number; limit?: number } = {}) {
    return this.#get<GraphView>("/graph", q);
  }
  symbols(q: string, o: { ref?: string; limit?: number } = {}) { return this.#get<Node[]>("/symbols", { q, ...o }); }
  symbol(id: string, ref?: string) { return this.#get<SymbolDetail>("/symbol", { id, ref }); }
  impact(ids: readonly string[], o: { ref?: string; depth?: number } = {}) {
    return this.#get<ImpactItem[]>("/impact", { id: ids, ...o });
  }
  dependencies(ids: readonly string[], o: { ref?: string; depth?: number } = {}) {
    return this.#get<ImpactItem[]>("/dependencies", { id: ids, ...o });
  }
  diff(base: string, head = "HEAD") { return this.#get<SemanticDiff>("/diff", { base, head }); }
  // History calls analyse for at most `budgetS` seconds (default 5) and continue from there when repeated.
  // Rows with `analyzed: false` were not examined; `truncated` means that older history was left out.
  // `boundary` marks the edge of a shallow clone: calling again will not help there.
  timeline(limit?: number, budgetS?: number) { return this.#get<HistoryRow[]>("/timeline", { limit, budget_s: budgetS }); }
  track(id: string, ref?: string, budgetS?: number) { return this.#get<HistoryRow[]>("/track", { id, ref, budget_s: budgetS }); }
  suspects(target: string, good: string, bad?: string, budgetS?: number) {
    return this.#get<HistoryRow[]>("/suspects", { target, good, bad, budget_s: budgetS });
  }
  hotspots(limit?: number) { return this.#get<Row[]>("/hotspots", { limit }); }
  drift(limit?: number, budgetS?: number) {
    return this.#get<Row & { truncated: boolean }>("/drift", { limit, budget_s: budgetS });
  }
  cochange(limit?: number) { return this.#get<Edge[]>("/cochange", { limit }); }

  // Transactions
  transactions(activeOnly = false) { return this.#get<Transaction[]>("/transactions", { active_only: activeOnly }); }
  /** Ids of the open transactions behind the last decision about this one. */
  waitingFor(id: string) { return this.#get<string[]>(`/transactions/${seg(id)}/waiting_for`); }
  transaction(id: string) { return this.#get<TransactionDetail>(`/transactions/${seg(id)}`); }
  register(body: RegisterInput) { return this.#post<Transaction>("/transactions", body); }
  declare(id: string, body: DeclareInput) { return this.#post<Transaction>(`/transactions/${seg(id)}/declare`, body); }
  /** `head` names the commit to read for a transaction without a worktree. */
  observe(id: string, head?: string) { return this.#post<Transaction>(`/transactions/${seg(id)}/observe`, { head: head ?? null }); }
  propose(id: string, verify = true) { return this.#post<Transaction>(`/transactions/${seg(id)}/propose`, { verify }, true); }
  /** Check `committed`: if the trunk moved, the change is validated again and may be sent back. */
  commit(id: string, targetBranch?: string) {
    return this.#post<CommitResult>(`/transactions/${seg(id)}/commit`, { target_branch: targetBranch ?? null }, true);
  }
  abort(id: string, reason = "") { return this.#post<Transaction>(`/transactions/${seg(id)}/abort`, { reason }); }
  rebase(id: string) { return this.#post<Transaction>(`/transactions/${seg(id)}/rebase`, {}, true); }

  /** A person's decision about an escalated transaction. */
  reopen(id: string, reason: string) { return this.#post<Transaction>(`/transactions/${seg(id)}/reopen`, { reason }); }

  // Conflicts and coordination
  conflicts(tx?: string) { return this.#get<Conflict[]>("/conflicts", { tx }); }
  conflict(id: string) { return this.#get<Conflict>(`/conflicts/${seg(id)}`); }
  notifications(o: { tx?: string; unacknowledgedOnly?: boolean } = {}) {
    return this.#get<Notification[]>("/notifications", { tx: o.tx, unacknowledged_only: o.unacknowledgedOnly });
  }
  /** `already_resolved` means that the notice was withdrawn before it was read. */
  acknowledge(id: string) { return this.#post<AckResult>(`/notifications/${seg(id)}/ack`); }
  contracts(symbol?: string) { return this.#get<Contract[]>("/contracts", { symbol }); }
  memory(o: { q?: string; symbols?: readonly string[]; includeStale?: boolean; limit?: number } = {}) {
    return this.#get<MemoryEntry[]>("/memory", { q: o.q, symbols: o.symbols, include_stale: o.includeStale, limit: o.limit });
  }
  addMemory(entry: MemoryEntryInput) { return this.#post<MemoryEntry>("/memory", entry); }
  async retireMemory(id: string, reason: string): Promise<void> { await this.#post(`/memory/${seg(id)}/retire`, { reason }); }
  context(body: ContextInput) { return this.#post<ContextPackage>("/context", body); }
  schedule(body: ScheduleInput = {}) { return this.#post<SchedulePlan>("/schedule", body); }
  /** A symbol, or the symbols matching a few words, in a few lines. With `txId` it reads that worktree. */
  lookup(what: string, o: { txId?: string; limit?: number } = {}) {
    return this.#get<string>("/lookup", { what, tx_id: o.txId, limit: o.limit });
  }
  /** What other changes mean for a transaction. With `sync` (the default) it may merge into the worktree. */
  digest(id: string, sync = true) { return this.#post<string>(`/transactions/${seg(id)}/digest`, { sync }, true); }
  /**
   * Make a plan from `schedule` binding for who goes first: where two transactions overlap, the one that waits is told
   * to adapt, and unread notices to the other are withdrawn. `schedule` alone changes nothing.
   */
  /** The orders in force. `adopted_at` is null for one adopted before the time was recorded. */
  adoptedSchedule() { return this.#get<AdoptedSchedule>("/schedule/adopted"); }
  adoptSchedule(plan: SchedulePlan) { return this.#post<SchedulePlan>("/schedule/adopt", plan); }
  verify(txIds: readonly [string] | readonly [string, string]) {
    return this.#post<VerificationReport>("/verify", { tx_ids: txIds }, true);
  }
  reports() { return this.#get<VerificationReport[]>("/reports"); }
  benchmark() { return this.#get<Row>("/benchmark"); }
  events(after = 0, limit?: number) { return this.#get<Event[]>("/events", { after, limit }); }

  /**
   * Follow the event log, reconnecting from the last event seen. `after: -1` starts at the present.
   * Ends when `signal` aborts; throws only if the server refuses the request.
   */
  async *stream(o: { after?: number; signal?: AbortSignal; retryMs?: number } = {}): AsyncGenerator<Event, void, void> {
    let after = o.after ?? 0;
    while (!o.signal?.aborted) {
      const ctl = new AbortController();
      const stop = () => ctl.abort();
      o.signal?.addEventListener("abort", stop, { once: true });
      // The server sends a keep-alive every 15 s. Silence for longer means a dead connection.
      let watchdog = setTimeout(stop, 40_000);
      try {
        const r = await this.#send(`/events/stream?after=${after}`, { signal: ctl.signal });
        const decoder = new TextDecoder();
        const reader = r.body!.getReader();
        let buffer = "";
        for (;;) {
          const { done, value } = await reader.read();
          if (done) break;
          clearTimeout(watchdog);
          watchdog = setTimeout(stop, 40_000);
          buffer += decoder.decode(value, { stream: true });
          const lines = buffer.split("\n");
          buffer = lines.pop() ?? "";
          for (const line of lines) {
            if (line.startsWith("id:")) after = Number(line.slice(3));
            else if (line.startsWith("data:")) yield JSON.parse(line.slice(5)) as Event;
          }
        }
      } catch (e) {
        if (e instanceof HelixError && e.status !== 0) throw e;
      } finally {
        clearTimeout(watchdog);
        o.signal?.removeEventListener("abort", stop);
        ctl.abort(); // also reached when the consumer breaks out of its loop
      }
      if (!o.signal?.aborted) await new Promise((f) => setTimeout(f, o.retryMs ?? 1000));
    }
  }
}
