import { QueryClient, keepPreviousData, useMutation, useQuery } from "@tanstack/react-query";

export class ApiError extends Error {
  constructor(public status: number, message: string) { super(message); }
}

type Params = Record<string, string | number | boolean | string[] | null | undefined>;

export function url(path: string, params: Params = {}): string {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (Array.isArray(v)) v.forEach((x) => q.append(k, x));
    else if (v !== null && v !== undefined && v !== "") q.set(k, String(v));
  }
  const s = q.toString();
  return `/api${path}${s ? "?" + s : ""}`;
}

async function request<T>(input: string, init?: RequestInit): Promise<T> {
  let r: Response;
  try {
    r = await fetch(input, init);
  } catch (e) {
    if ((e as Error).name === "AbortError") throw e;
    throw new ApiError(0, "The Helix server is not answering.");
  }
  const text = await r.text();
  let body: unknown = null;
  try { body = text ? JSON.parse(text) : null; } catch { /* a proxy or crash page; handled below */ }
  if (!r.ok) {
    const d = (body as { detail?: unknown } | null)?.detail;
    throw new ApiError(r.status, typeof d === "string" ? d : d ? JSON.stringify(d) : `Request failed with status ${r.status}.`);
  }
  if (text && body === null && text.trim() !== "null") throw new ApiError(r.status, "The server sent something other than JSON.");
  return body as T;
}

export const get = <T,>(path: string, params?: Params, signal?: AbortSignal) => request<T>(url(path, params), { signal });
export const post = <T,>(path: string, body: unknown = {}) =>
  request<T>(url(path), { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

export const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 15_000, refetchOnWindowFocus: false,
      // Client errors will not fix themselves; a restarting server might.
      retry: (n, e) => n < 1 && !(e instanceof ApiError && e.status >= 400 && e.status < 500),
      retryDelay: 400,
    },
  },
});

export function useApi<T>(path: string | null, params: Params = {}, opts: { keep?: boolean; staleTime?: number } = {}) {
  return useQuery<T, Error>({
    queryKey: [path, params],
    queryFn: ({ signal }) => get<T>(path!, params, signal),
    enabled: path !== null,
    placeholderData: opts.keep ? (keepPreviousData as never) : undefined,
    ...(opts.staleTime !== undefined ? { staleTime: opts.staleTime } : {}),
  });
}

/** Refetch every mounted query whose path starts with one of these prefixes. */
export const invalidate = (...prefixes: string[]) =>
  queryClient.invalidateQueries({
    predicate: (q) => typeof q.queryKey[0] === "string" && prefixes.some((p) => (q.queryKey[0] as string).startsWith(p)),
  });

export const COORDINATION = ["/transactions", "/conflicts", "/notifications", "/reports", "/schedule", "/contracts", "/memory"];

export function useAction<T, B = unknown>(fn: (b: B) => Promise<T>, onDone?: (r: T) => void) {
  return useMutation<T, Error, B>({
    mutationFn: fn,
    onSuccess: (r) => { void invalidate(...COORDINATION); onDone?.(r); },
  });
}
