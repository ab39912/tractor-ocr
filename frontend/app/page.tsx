"use client";

import { FormEvent, KeyboardEvent, useCallback, useEffect, useRef, useState } from "react";
import Answer from "@/components/Answer";
import PageViewer from "@/components/PageViewer";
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
  const logRef = useRef<HTMLDivElement>(null);
  const messagesRef = useRef<Message[]>([]);
  messagesRef.current = messages;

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
        if (!res.ok || !res.body) {
          const err = await res.json().catch(() => ({ error: `HTTP ${res.status}` }));
          throw new Error(err.error || `HTTP ${res.status}`);
        }
        await readNdjson(res.body, (ev) => {
          if (ev.type === "meta") {
            update(botId, { sources: ev.sources, manualId: ev.manual_id, mode: ev.mode });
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
    fetch("/backend/models")
      .then((r) => (r.ok ? r.json() : Promise.reject(new Error(`HTTP ${r.status}`))))
      .then((d: { llm: string; models: ManualOption[] }) => {
        setManuals(d.models);
        setLlm(d.llm);
        if (d.models.length === 1) setSelected(d.models[0].manual_id);
      })
      .catch(() => setLoadError("Can't reach the answer service on port 8000. Is ./dev.sh running?"));
  }, []);

  const demoAsked = useRef(false);
  useEffect(() => {
    if (demoAsked.current || !manuals.length) return;
    const q = new URLSearchParams(window.location.search).get("q");
    if (q) {
      demoAsked.current = true;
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
      body: JSON.stringify({ question: m.question ?? "", answer: m.content, manual_id: m.manualId ?? null, rating }),
    }).catch(() => undefined);
  };

  const onSubmit = (e: FormEvent) => {
    e.preventDefault();
    ask(input);
  };
  const onKey = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      ask(input);
    }
  };

  const categories = Array.from(new Set(manuals.map((m) => m.category)));

  return (
    <div className="app">
      <header className="top">
        <div>
          <h1>Tractor Support Assistant</h1>
          <div className="sub">Answers from Mahindra operator manuals, with page references</div>
        </div>
        <div className="spacer" />
        <label htmlFor="model" className="sub">Tractor</label>
        <select id="model" value={selected} onChange={(e) => setSelected(e.target.value)}>
          <option value="">Detect from question…</option>
          {categories.map((cat) => (
            <optgroup key={cat} label={cat}>
              {manuals.filter((m) => m.category === cat).map((m) => (
                <option key={m.manual_id} value={m.manual_id}>{m.label}</option>
              ))}
            </optgroup>
          ))}
        </select>
        {llm && <span className="badge">{llm === "none" ? "excerpt mode (no LLM key)" : `LLM: ${llm}`}</span>}
      </header>

      <main className="body">
        <section className="chat">
          <div className="log" ref={logRef}>
            {loadError && <div className="banner">{loadError}</div>}
            {!messages.length && (
              <div className="empty">
                <p><strong>Ask anything covered in your tractor&apos;s operator manual.</strong></p>
                <p>Every answer cites the manual page — click a page tag to see it.</p>
                <div className="suggest">
                  {SUGGESTIONS.map((s) => (
                    <button key={s} type="button" onClick={() => ask(s)}>{s}</button>
                  ))}
                </div>
              </div>
            )}

            {messages.map((m) =>
              m.role === "user" ? (
                <div key={m.id} className="msg user"><div className="bubble">{m.content}</div></div>
              ) : (
                <div key={m.id} className="msg bot">
                  <div className={`bubble ${hasSafetyNote(m.content) ? "safety" : ""}`}>
                    {m.content ? (
                      <Answer text={m.content}
                        onCite={(page) => m.manualId && setViewer({ manualId: m.manualId, page })} />
                    ) : m.pending ? (
                      <span className="typing">Looking it up in the manual…</span>
                    ) : null}
                    {m.error && <p className="error">Something went wrong: {m.error}</p>}

                    {!m.pending && !!m.sources?.length && (
                      <details className="sources">
                        <summary>{m.sources.length} manual sections used</summary>
                        <ul>
                          {m.sources.map((s) => (
                            <li key={s.id}>
                              {s.heading} —{" "}
                              {s.pages.map((p) => (
                                <button key={p} type="button" className="cite"
                                  onClick={() => setViewer({ manualId: s.manual_id, page: p })}>p. {p}</button>
                              ))}
                            </li>
                          ))}
                        </ul>
                      </details>
                    )}

                    {!m.pending && !m.error && m.mode !== "clarify" && (
                      <div className="feedback">
                        <span>Helpful?</span>
                        <button type="button" aria-pressed={m.rating === "up"} onClick={() => sendFeedback(m, "up")}>👍</button>
                        <button type="button" aria-pressed={m.rating === "down"} onClick={() => sendFeedback(m, "down")}>👎</button>
                      </div>
                    )}
                  </div>
                </div>
              ),
            )}
          </div>

          <form className="composer" onSubmit={onSubmit}>
            <textarea value={input} onChange={(e) => setInput(e.target.value)} onKeyDown={onKey}
              placeholder="e.g. What does the charge warning lamp mean?" aria-label="Your question" />
            {busy ? (
              <button type="button" className="stop" onClick={() => abortRef.current?.abort()}>Stop</button>
            ) : (
              <button type="submit" disabled={!input.trim()}>Ask</button>
            )}
          </form>
        </section>

        {viewer && (
          <PageViewer manualId={viewer.manualId} label={labelOf(viewer.manualId)} page={viewer.page}
            onPage={(page) => setViewer({ ...viewer, page })} onClose={() => setViewer(null)} />
        )}
      </main>
    </div>
  );
}
