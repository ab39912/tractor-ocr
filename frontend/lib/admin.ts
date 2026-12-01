// Types and calls for the admin page. Requests go through the /backend/* proxy like the rest of the app.

export type Stats = {
  days: number;
  storage: "postgres" | "sqlite";
  retention_days: number;
  chats: number;
  visitors: number;
  thumbs_up: number;
  thumbs_down: number;
  helpful_rate: number | null;
  outcomes: Record<string, number>;
  latency_ms: { median: number | null; p95: number | null };
  per_day: { day: string; chats: number; down: number }[];
  per_manual: { manual_id: string; chats: number; up: number; down: number }[];
};

export type ChatRow = {
  id: string;
  ts: string;
  manual_id: string | null;
  question: string;
  outcome: string;
  rating: "up" | "down" | null;
  total_ms: number | null;
  n_sources: number | null;
};

export type ChatDetail = ChatRow & {
  answer: string;
  error: string | null;
  first_token_ms: number | null;
  sources: { heading: string; pages: number[]; score: number }[];
  feedback: { ts: string; rating: string; comment: string | null }[];
};

export const OUTCOME_LABELS: Record<string, string> = {
  answer: "Answered",
  excerpt: "Excerpts only",
  fallback: "LLM failed",
  not_found: "Not in manual",
  clarify: "Asked which tractor",
  missing_manual: "Manual not loaded",
  stopped: "Stopped by visitor",
  error: "Error",
};

const KEY = "tractchat-admin-token";

export const token = {
  get: () => (typeof window === "undefined" ? null : sessionStorage.getItem(KEY)),
  set: (t: string) => sessionStorage.setItem(KEY, t),
  clear: () => sessionStorage.removeItem(KEY),
};

export class AdminError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

async function detail(res: Response): Promise<string> {
  const body = await res.json().catch(() => null);
  return body?.detail || body?.error || `HTTP ${res.status}`;
}

export async function login(username: string, password: string): Promise<string> {
  const res = await fetch("/backend/admin/login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ username, password }),
  });
  if (!res.ok) throw new AdminError(res.status, await detail(res));
  return (await res.json()).token as string;
}

export async function get<T>(path: string): Promise<T> {
  const res = await fetch(`/backend/admin/${path}`, {
    headers: { Authorization: `Bearer ${token.get() ?? ""}` },
    cache: "no-store",
  });
  if (!res.ok) throw new AdminError(res.status, await detail(res));
  return res.json() as Promise<T>;
}

export const fmtMs = (ms: number | null | undefined) =>
  ms == null ? "–" : ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(1)} s`;

export const fmtTime = (iso: string) =>
  new Date(iso).toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
