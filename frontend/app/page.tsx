"use client";

import { FormEvent, KeyboardEvent, useCallback, useEffect, useRef, useState } from "react";
import { AnimatePresence } from "motion/react";
import Answer from "@/components/Answer";
import PageSheet from "@/components/PageSheet";
import { hasSafetyNote } from "@/lib/markdown";
import { readNdjson } from "@/lib/stream";
import type { ManualOption, Message } from "@/lib/types";

const SUGGESTIONS = [
  "What does the charge warning lamp mean?",
  "How often should I change the engine oil?",
  "How do I engage 4WD?",
  "Engine won't start — what should I check?",
  "How do I jump start it?",
];

const uid = () => Math.random().toString(36).slice(2);

// The conversation lives in this browser tab (sessionStorage): it survives a refresh and is gone
// when the tab closes. Nothing extra is sent to the server.
const SESSION_KEY = "tractchat-chat-v1";
type Saved = { messages: Message[]; selected: string };

function loadSession(): Saved | null {
  try {
    const raw = sessionStorage.getItem(SESSION_KEY);
    if (!raw) return null;
    const saved = JSON.parse(raw) as Saved;
    // an answer that was still streaming when the page closed is kept as far as it got
    const messages = (saved.messages || []).map((m) =>
      m.pending ? { ...m, pending: false, content: m.content ? m.content + " …(interrupted)" : "", error: m.content ? undefined : "interrupted" } : m,
    );
    return { messages, selected: saved.selected || "" };
  } catch {
    return null;
  }
}

function saveSession(saved: Saved) {
  try {
    // only ever writes; clearing happens in clearSession (the logo), never as a side effect
    if (saved.messages.length) sessionStorage.setItem(SESSION_KEY, JSON.stringify(saved));
  } catch {
    // storage full or blocked (private mode): the chat still works, it just won't survive a refresh
  }
}

function clearSession() {
  try {
    sessionStorage.removeItem(SESSION_KEY);
  } catch {
    // nothing to clear
  }
}

export default function ChatPage() {
  const [manuals, setManuals] = useState<ManualOption[]>([]);
  const [llm, setLlm] = useState<string>("");
  const [selected, setSelected] = useState<string>("");
  const [messages, setMessages] = useState<Message[]>([]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [viewer, setViewer] = useState<{ manualId: string; page: number } | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const logRef = useRef<HTMLElement>(null);
  const messagesRef = useRef<Message[]>([]);
  messagesRef.current = messages;
  const restored = useRef(false);

  // restore after the first render (sessionStorage only exists in the browser)
  useEffect(() => {
    const saved = loadSession();
    if (saved) {
      setMessages(saved.messages);
      if (saved.selected) setSelected(saved.selected);
    }
    restored.current = true;
  }, []);

  useEffect(() => {
    if (!restored.current) return;
    // skip the writes while an answer streams in; it is saved once it finishes
    if (messages.some((m) => m.pending && m.content)) return;
    saveSession({ messages, selected });
  }, [messages, selected]);

  // refreshing in the middle of an answer: keep what has arrived so far
  const selectedRef = useRef(selected);
  selectedRef.current = selected;
  useEffect(() => {
    const onHide = () => restored.current && saveSession({ messages: messagesRef.current, selected: selectedRef.current });
    window.addEventListener("pagehide", onHide);
    return () => window.removeEventListener("pagehide", onHide);
  }, []);

  const newChat = () => {
    abortRef.current?.abort();
    setMessages([]);
    setInput("");
    setViewer(null);
    clearSession();
    logRef.current?.scrollTo({ top: 0 });
    document.getElementById("q")?.focus();
  };

  const labelOf = (id: string) => manuals.find((m) => m.manual_id === id)?.label ?? id;

  const update = (id: string, patch: Partial<Message> | ((m: Message) => Partial<Message>)) =>
    setMessages((ms) => ms.map((m) => (m.id === id ? { ...m, ...(typeof patch === "function" ? patch(m) : patch) } : m)));

  const ask = useCallback(
    async (question: string) => {
      question = question.trim();
      if (!question || busy) return;
      const history = messagesRef.current
        .filter((m) => !m.pending && !m.error && m.content)
        .map((m) => ({ role: m.role, content: m.content }));
      const botId = uid();
      setMessages((ms) => [
        ...ms,
        { id: uid(), role: "user", content: question },
        { id: botId, role: "assistant", content: "", question, pending: true },
      ]);
      setInput("");
      setBusy(true);
      const ctrl = new AbortController();
      abortRef.current = ctrl;
      try {
        const res = await fetch("/api/chat", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ question, manual_id: selected || null, history }),
          signal: ctrl.signal,
        });
        if (res.status === 429) {
          // per-visitor limit: show the friendly message as the reply, not as an error
          const e = await res.json().catch(() => ({ error: "Too many questions for now. Please try again later." }));
          update(botId, { pending: false, content: e.error, mode: "clarify" });
          return;
        }
        if (!res.ok || !res.body) {
          const err = await res.json().catch(() => ({ error: `HTTP ${res.status}` }));
          throw new Error(err.error || `HTTP ${res.status}`);
        }
        await readNdjson(res.body, (ev) => {
          if (ev.type === "meta") {
            update(botId, { sources: ev.sources, manualId: ev.manual_id, mode: ev.mode, chatId: ev.chat_id });
            if (ev.manual_id) setSelected(ev.manual_id); // show which manual answered
          } else if (ev.type === "delta") {
            update(botId, (m) => ({ content: m.content + ev.text }));
          }
        });
        update(botId, { pending: false });
      } catch (e) {
        const aborted = e instanceof DOMException && e.name === "AbortError";
        update(botId, (m) => ({
          pending: false,
          content: m.content + (aborted ? " …(stopped)" : ""),
          error: aborted ? undefined : String((e as Error).message || e),
        }));
      } finally {
        setBusy(false);
        abortRef.current = null;
      }
    },
    [busy, selected],
  );

  // load the model list once; support demo links like /?q=How+do+I+engage+4WD
  useEffect(() => {
    // A free hosted backend sleeps when idle and takes up to a minute to wake: keep retrying
    // for ~2 minutes, telling the visitor what is happening, before giving up.
    let cancelled = false;
    const load = async () => {
      const started = Date.now();
      for (let attempt = 0; !cancelled; attempt++) {
        try {
          const r = await fetch("/backend/models", { cache: "no-store" });
          if (!r.ok) throw new Error(`HTTP ${r.status}`);
          const d: { llm: string; models: ManualOption[] } = await r.json();
          if (cancelled) return;
          setManuals(d.models);
          setLlm(d.llm);
          setLoadError(null);
          if (d.models.length === 1) setSelected(d.models[0].manual_id);
          return;
        } catch {
          if (Date.now() - started > 120_000) {
            setLoadError("The answer service isn't responding. Please refresh the page in a minute.");
            return;
          }
          if (attempt >= 1) setLoadError("Starting the answer service… this can take up to a minute after it has been idle.");
          await new Promise((res) => setTimeout(res, 4000));
        }
      }
    };
    load();
    return () => {
      cancelled = true;
    };
  }, []);

  const demoAsked = useRef(false);
  useEffect(() => {
    if (demoAsked.current || !manuals.length) return;
    const q = new URLSearchParams(window.location.search).get("q");
    if (q) {
      demoAsked.current = true;
      // drop ?q= from the address so a refresh doesn't ask it again
      window.history.replaceState(null, "", window.location.pathname);
      ask(q);
    }
  }, [manuals, ask]);

  useEffect(() => {
    logRef.current?.scrollTo({ top: logRef.current.scrollHeight });
  }, [messages]);

  const sendFeedback = async (m: Message, rating: "up" | "down") => {
    update(m.id, { rating });
    await fetch("/backend/feedback", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        chat_id: m.chatId ?? null, question: m.question ?? "", answer: m.content, manual_id: m.manualId ?? null, rating,
      }),
    }).catch(() => undefined);
  };

  const onSubmit = (e: FormEvent) => {
    e.preventDefault();
    ask(input);
  };
  const onKey = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      ask(input);
    }
  };

  const categories = Array.from(new Set(manuals.map((m) => m.category)));
  const manualName = selected ? `the ${labelOf(selected)} operator manual` : "your tractor's operator manual";

  return (
    <div className="app">
      <header className="topbar glass">
        <button type="button" className="brand brand-button press" onClick={newChat}
          title="New chat" aria-label="TractChat: start a new chat">
          <div className="brand-mark" aria-hidden="true">
            <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="#fff" strokeWidth="2"
              strokeLinecap="round" strokeLinejoin="round"><circle cx="7" cy="17" r="3" /><circle cx="18" cy="16" r="4" />
              <path d="M10 17h4M5 14V8h7l2 4h4" /></svg>
          </div>
          <span className="brand-name">TractChat</span>
        </button>
        <div className="spacer" />
        {llm === "none" && <span className="badge">Excerpt mode</span>}
        <label htmlFor="model" className="sr-only">Tractor model</label>
        <select id="model" className="model-pill press" value={selected} onChange={(e) => setSelected(e.target.value)}>
          <option value="">Choose tractor…</option>
          {categories.map((cat) => (
            <optgroup key={cat} label={cat}>
              {manuals.filter((m) => m.category === cat).map((m) => (
                <option key={m.manual_id} value={m.manual_id}>{m.label}</option>
              ))}
            </optgroup>
          ))}
        </select>
      </header>

      <main className={`thread ${viewer ? "with-sheet" : ""}`} ref={logRef}>
        <div className="intro">
          <h1>Ask your manual</h1>
          <p>Every answer comes from {manualName}, with the page it came from.</p>
          <p className="fineprint">Questions and ratings are saved for 90 days to improve answers. Please don&rsquo;t include personal details.</p>
        </div>

        {loadError && (
          <div className={`banner ${loadError.startsWith("Starting") ? "info" : ""}`} role="status">{loadError}</div>
        )}

        {!messages.length && (
          <div className="suggest">
            {SUGGESTIONS.map((s) => (
              <button key={s} type="button" className="chip press" onClick={() => ask(s)}>{s}</button>
            ))}
          </div>
        )}

        {messages.map((m) =>
          m.role === "user" ? (
            <div key={m.id} className="bubble-user">{m.content}</div>
          ) : (
            <section key={m.id} className={`answer ${hasSafetyNote(m.content) ? "safety" : ""}`} aria-live="polite">
              {m.content ? (
                <Answer text={m.content} onCite={(page) => m.manualId && setViewer({ manualId: m.manualId, page })} />
              ) : m.pending ? (
                <p className="typing">Looking it up in the manual…</p>
              ) : null}
              {m.error && <p className="error">Something went wrong: {m.error}</p>}

              {!m.pending && !!m.sources?.length && (
                <details className="sources">
                  <summary>{m.sources.length} manual sections used</summary>
                  <ul>
                    {m.sources.map((s) => (
                      <li key={s.id}>
                        <span>{s.heading}</span>
                        {s.pages.map((p) => (
                          <button key={p} type="button" className="cite press"
                            onClick={() => setViewer({ manualId: s.manual_id, page: p })}>p. {p}</button>
                        ))}
                      </li>
                    ))}
                  </ul>
                </details>
              )}

              {!m.pending && !m.error && m.mode !== "clarify" && (
                <div className="feedback">
                  <span>Was this helpful?</span>
                  <button type="button" className="pill press" aria-pressed={m.rating === "up"} onClick={() => sendFeedback(m, "up")}>Yes</button>
                  <button type="button" className="pill press" aria-pressed={m.rating === "down"} onClick={() => sendFeedback(m, "down")}>No</button>
                </div>
              )}
            </section>
          ),
        )}
      </main>

      <form className={`composer glass ${viewer ? "with-sheet" : ""}`} onSubmit={onSubmit}>
        <label htmlFor="q" className="sr-only">Your question</label>
        <input id="q" value={input} onChange={(e) => setInput(e.target.value)} onKeyDown={onKey}
          placeholder="Ask about your tractor" autoComplete="off" />
        {busy ? (
          <button type="button" className="send stop press" onClick={() => abortRef.current?.abort()}>Stop</button>
        ) : (
          <button type="submit" className="send press" disabled={!input.trim()}>Ask</button>
        )}
      </form>

      <AnimatePresence>
        {viewer && (
          <PageSheet key="sheet" manualId={viewer.manualId} label={labelOf(viewer.manualId)} page={viewer.page}
            onPage={(page) => setViewer({ ...viewer, page })} onClose={() => setViewer(null)} />
        )}
      </AnimatePresence>
    </div>
  );
}
