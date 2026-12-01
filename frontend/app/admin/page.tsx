"use client";

import { FormEvent, useCallback, useEffect, useState } from "react";
import { AnimatePresence } from "motion/react";
import Answer from "@/components/Answer";
import PageSheet from "@/components/PageSheet";
import {
  AdminError, ChatDetail, ChatRow, OUTCOME_LABELS, Stats, fmtMs, fmtTime, get, login, token,
} from "@/lib/admin";
import type { ManualOption } from "@/lib/types";

const PAGE = 25;
const FILTERS: { key: string; label: string; query: string }[] = [
  { key: "all", label: "All", query: "" },
  { key: "down", label: "Thumbs down", query: "rating=down" },
  { key: "up", label: "Thumbs up", query: "rating=up" },
  { key: "fallback", label: "LLM failed", query: "outcome=fallback" },
  { key: "not_found", label: "Not in manual", query: "outcome=not_found" },
  { key: "clarify", label: "Asked which tractor", query: "outcome=clarify" },
  { key: "stopped", label: "Stopped", query: "outcome=stopped" },
];

function Brand({ sub }: { sub?: string }) {
  return (
    <div className="brand">
      <div className="brand-mark" aria-hidden="true">
        <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="#fff" strokeWidth="2"
          strokeLinecap="round" strokeLinejoin="round"><circle cx="7" cy="17" r="3" /><circle cx="18" cy="16" r="4" />
          <path d="M10 17h4M5 14V8h7l2 4h4" /></svg>
      </div>
      <span className="brand-name">TractChat</span>
      {sub && <span className="badge">{sub}</span>}
    </div>
  );
}

function Login({ onDone }: { onDone: () => void }) {
  const [user, setUser] = useState("");
  const [pass, setPass] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      token.set(await login(user, pass));
      onDone();
    } catch (err) {
      setError(err instanceof AdminError ? err.message : "The server isn't reachable. If it was asleep, try again in a minute.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <main className="admin-login">
      <form className="login-card" onSubmit={submit}>
        <Brand sub="Admin" />
        <label>Username<input value={user} onChange={(e) => setUser(e.target.value)} autoComplete="username" required autoFocus /></label>
        <label>Password<input type="password" value={pass} onChange={(e) => setPass(e.target.value)} autoComplete="current-password" required /></label>
        {error && <p className="error" role="alert">{error}</p>}
        <button type="submit" className="send press" disabled={busy}>{busy ? "Signing in…" : "Sign in"}</button>
      </form>
    </main>
  );
}

function Tile({ label, value, note }: { label: string; value: string; note?: string }) {
  return (
    <div className="tile">
      <span className="tile-label">{label}</span>
      <span className="tile-value">{value}</span>
      {note && <span className="tile-note">{note}</span>}
    </div>
  );
}

function DayBars({ days }: { days: Stats["per_day"] }) {
  const max = Math.max(1, ...days.map((d) => d.chats));
  return (
    <div className="daybars" role="img"
      aria-label={`Questions per day, highest ${max}`}>
      {days.map((d) => (
        <div key={d.day} className="daybar" title={`${d.day}: ${d.chats} questions, ${d.down} thumbs down`}>
          <div className="daybar-fill" style={{ height: `${(d.chats / max) * 100}%` }}>
            {d.down > 0 && <div className="daybar-down" style={{ height: `${(d.down / d.chats) * 100}%` }} />}
          </div>
        </div>
      ))}
    </div>
  );
}

export default function AdminPage() {
  const [authed, setAuthed] = useState<boolean | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [days, setDays] = useState(30);
  const [stats, setStats] = useState<Stats | null>(null);
  const [manuals, setManuals] = useState<ManualOption[]>([]);
  const [filter, setFilter] = useState("all");
  const [manual, setManual] = useState("");
  const [search, setSearch] = useState("");
  const [query, setQuery] = useState("");
  const [rows, setRows] = useState<ChatRow[]>([]);
  const [total, setTotal] = useState(0);
  const [open, setOpen] = useState<ChatDetail | null>(null);
  const [viewer, setViewer] = useState<{ manualId: string; page: number } | null>(null);

  useEffect(() => setAuthed(!!token.get()), []);

  const labelOf = (id: string | null) => manuals.find((m) => m.manual_id === id)?.label ?? id ?? "–";

  const fail = useCallback((e: unknown) => {
    if (e instanceof AdminError && e.status === 401) {
      token.clear();
      setAuthed(false);
    } else {
      setNotice(e instanceof Error ? e.message : String(e));
    }
  }, []);

  const loadRows = useCallback(async (offset: number) => {
    const params = new URLSearchParams(FILTERS.find((f) => f.key === filter)?.query ?? "");
    if (manual) params.set("manual_id", manual);
    if (query) params.set("q", query);
    params.set("limit", String(PAGE));
    params.set("offset", String(offset));
    try {
      const page = await get<{ total: number; items: ChatRow[] }>(`chats?${params}`);
      setTotal(page.total);
      setRows((prev) => (offset ? [...prev, ...page.items] : page.items));
    } catch (e) {
      fail(e);
    }
  }, [filter, manual, query, fail]);

  useEffect(() => {
    if (!authed) return;
    get<Stats>(`stats?days=${days}`).then(setStats).catch(fail);
  }, [authed, days, fail]);

  useEffect(() => {
    if (!authed) return;
    fetch("/backend/models").then((r) => r.json()).then((d) => setManuals(d.models)).catch(() => undefined);
  }, [authed]);

  useEffect(() => {
    if (authed) loadRows(0);
  }, [authed, loadRows]);

  const openChat = async (id: string) => {
    if (open?.id === id) return setOpen(null);
    try {
      setOpen(await get<ChatDetail>(`chats/${id}`));
    } catch (e) {
      fail(e);
    }
  };

  if (authed === null) return null;
  if (!authed) return <Login onDone={() => { setNotice(null); setAuthed(true); }} />;

  const rated = stats ? stats.thumbs_up + stats.thumbs_down : 0;
  const unanswered = stats ? stats.outcomes.not_found + stats.outcomes.fallback + stats.outcomes.error : 0;

  return (
    <div className="admin">
      <header className="topbar glass">
        <Brand sub="Admin" />
        <div className="spacer" />
        <label htmlFor="days" className="sr-only">Period</label>
        <select id="days" className="model-pill press" value={days} onChange={(e) => setDays(Number(e.target.value))}>
          <option value={7}>Last 7 days</option>
          <option value={30}>Last 30 days</option>
          <option value={90}>Last 90 days</option>
        </select>
        <button type="button" className="pill press" onClick={() => { token.clear(); setAuthed(false); }}>Sign out</button>
      </header>

      <main className="admin-body">
        {notice && <div className="banner" role="alert">{notice}</div>}
        {stats?.storage === "sqlite" && (
          <div className="banner info">
            Logs are in a local SQLite file. On Render that file is wiped on every deploy: set DATABASE_URL to keep them.
          </div>
        )}

        {stats && (
          <>
            <section className="tiles">
              <Tile label="Questions" value={String(stats.chats)} note={`${stats.visitors} visitors`} />
              <Tile label="Helpful"
                value={stats.helpful_rate == null ? "–" : `${Math.round(stats.helpful_rate * 100)}%`}
                note={`${rated} rated: ${stats.thumbs_up} up, ${stats.thumbs_down} down`} />
              <Tile label="Not answered" value={String(unanswered)}
                note={`${stats.outcomes.not_found} not in manual, ${stats.outcomes.fallback} LLM failed`} />
              <Tile label="Response time" value={fmtMs(stats.latency_ms.median)} note={`median; p95 ${fmtMs(stats.latency_ms.p95)}`} />
            </section>

            <section className="panel">
              <h2>Questions per day <span className="legend"><i className="dot down" /> thumbs down</span></h2>
              <DayBars days={stats.per_day} />
              <div className="daybar-axis"><span>{stats.per_day[0]?.day}</span><span>{stats.per_day.at(-1)?.day}</span></div>
            </section>

            {!!stats.per_manual.length && (
              <section className="panel">
                <h2>By manual</h2>
                <table className="admin-table">
                  <thead><tr><th>Manual</th><th>Questions</th><th>Up</th><th>Down</th></tr></thead>
                  <tbody>
                    {stats.per_manual.map((m) => (
                      <tr key={m.manual_id}>
                        <td>{m.manual_id === "(none)" ? "No tractor chosen" : labelOf(m.manual_id)}</td>
                        <td>{m.chats}</td><td>{m.up}</td><td>{m.down}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </section>
            )}
          </>
        )}

        <section className="panel">
          <h2>Conversations <span className="count">{total}</span></h2>
          <div className="filters">
            {FILTERS.map((f) => (
              <button key={f.key} type="button" className="chip press" aria-pressed={filter === f.key}
                onClick={() => { setFilter(f.key); setOpen(null); }}>{f.label}</button>
            ))}
          </div>
          <form className="filters" onSubmit={(e) => { e.preventDefault(); setQuery(search.trim()); setOpen(null); }}>
            <label htmlFor="manual" className="sr-only">Manual</label>
            <select id="manual" className="model-pill" value={manual} onChange={(e) => { setManual(e.target.value); setOpen(null); }}>
              <option value="">All manuals</option>
              {manuals.map((m) => <option key={m.manual_id} value={m.manual_id}>{m.label}</option>)}
            </select>
            <label htmlFor="search" className="sr-only">Search questions and answers</label>
            <input id="search" className="search" value={search} onChange={(e) => setSearch(e.target.value)}
              placeholder="Search questions and answers" />
            <button type="submit" className="pill press">Search</button>
          </form>

          {!rows.length && <p className="empty">No conversations match.</p>}
          <ul className="chat-list">
            {rows.map((r) => (
              <li key={r.id} className={open?.id === r.id ? "open" : ""}>
                <button type="button" className="chat-row" aria-expanded={open?.id === r.id} onClick={() => openChat(r.id)}>
                  <span className="when">{fmtTime(r.ts)}</span>
                  <span className="q">{r.question}</span>
                  <span className="meta">
                    {r.manual_id && <span className="badge">{labelOf(r.manual_id)}</span>}
                    <span className={`badge outcome-${r.outcome}`}>{OUTCOME_LABELS[r.outcome] ?? r.outcome}</span>
                    {r.rating && <span className={`badge rating-${r.rating}`}>{r.rating === "up" ? "Helpful" : "Not helpful"}</span>}
                    <span className="ms">{fmtMs(r.total_ms)}</span>
                  </span>
                </button>
                {open?.id === r.id && (
                  <div className="chat-detail">
                    {open.answer ? (
                      <div className="answer">
                        <Answer text={open.answer}
                          onCite={(page) => open.manual_id && setViewer({ manualId: open.manual_id, page })} />
                      </div>
                    ) : <p className="empty">No answer text.</p>}
                    {open.error && <p className="error">{open.error}</p>}
                    <p className="detail-meta">
                      First text after {fmtMs(open.first_token_ms)}, finished after {fmtMs(open.total_ms)}.
                    </p>
                    {!!open.sources.length && (
                      <ul className="detail-sources">
                        {open.sources.map((s, i) => (
                          <li key={i}>
                            <span>{s.heading}</span>
                            {s.pages.map((p) => (
                              <button key={p} type="button" className="cite press"
                                onClick={() => open.manual_id && setViewer({ manualId: open.manual_id, page: p })}>p. {p}</button>
                            ))}
                          </li>
                        ))}
                      </ul>
                    )}
                    {open.feedback.filter((f) => f.comment).map((f, i) => (
                      <blockquote key={i}>&ldquo;{f.comment}&rdquo;</blockquote>
                    ))}
                  </div>
                )}
              </li>
            ))}
          </ul>
          {rows.length < total && (
            <button type="button" className="pill press more" onClick={() => loadRows(rows.length)}>Show more</button>
          )}
        </section>

        {stats && (
          <p className="fine">
            Stored in {stats.storage === "postgres" ? "Postgres" : "SQLite"}; conversations are kept for {stats.retention_days} days.
          </p>
        )}
      </main>

      <AnimatePresence>
        {viewer && (
          <PageSheet key="sheet" manualId={viewer.manualId} label={labelOf(viewer.manualId)} page={viewer.page}
            onPage={(page) => setViewer({ ...viewer, page })} onClose={() => setViewer(null)} />
        )}
      </AnimatePresence>
    </div>
  );
}
