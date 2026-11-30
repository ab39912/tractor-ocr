"""The support agent: pick the right manual, retrieve, answer with page citations.

CLI:  python bot.py "what does the charge warning lamp mean?" --model emax-20s
"""
from __future__ import annotations

import argparse
import re

import config
import llm
from retrieval import Retriever, tokenize

SYSTEM_PROMPT = """You are a technical support assistant for Mahindra tractor owners.
You answer ONLY from the operator-manual excerpts provided in the user message.

Rules:
- Use only facts stated in the excerpts. Never fill in specs, capacities, torque values,
  part numbers or procedures from general knowledge.
- If the excerpts do not contain the answer, say: "I couldn't find that in the {model}
  operator manual." and suggest contacting a Mahindra dealer. Do not guess.
- Cite the page for every fact like this: [p. 29], using plain ASCII square brackets.
  Inside each excerpt, a marker like [p.35] shows where page 35 starts: cite the page whose
  marker comes before the fact, not just the first page of the excerpt.
- Maintenance intervals: when the manual states an interval in words (e.g. "Replace every 250 hours
  or 12 months after first 50 hours"), give that wording. If an interval comes only from a
  maintenance-schedule grid (a list of hour marks), add "please confirm in the maintenance schedule
  on page N", because schedule grids can be misread. If the two disagree, trust the wording.
- When the manual gives a reason, cause or consequence (e.g. "a broken fan belt can cause this;
  stop the engine or it may overheat"), include it: owners need the why, not only the what.
- If the excerpts contain a DANGER, WARNING or CAUTION relevant to the task, include it.
- For procedures, give numbered steps in the manual's order.
- Be concise: a short direct answer first, then steps or details.
- Excerpts come from OCR of scanned pages and may contain recognition errors; read past
  obvious typos but do not invent numbers that are unreadable."""

LLM_DOWN_NOTE = ("The answer writer isn't available right now, so here are the most relevant "
                 "lines from the manual:\n")

# below these, retrieval is treated as "nothing relevant found"
MIN_BM25 = 1.0
MIN_VECTOR = 0.15


class SupportBot:
    def __init__(self):
        self.retriever = Retriever()
        self.available = [config.manual_by_id(m) or {"manual_id": m, "label": m}
                          for m in self.retriever.manual_ids]

    # -------------------------------------------------- model selection
    def detect_manual(self, text: str, loaded_only: bool = True) -> str | None:
        low = text.lower()
        for m in config.MANUALS:
            if loaded_only and m["manual_id"] not in self.retriever.manual_ids:
                continue
            if any(re.search(a, low) for a in m["aliases"]):
                return m["manual_id"]
        return None

    def resolve_manual(self, question: str, selected: str | None, history: list[dict]) -> str | None:
        found = self.detect_manual(question)      # a model named in the question wins
        if found:
            return found
        if selected:
            return selected
        for turn in reversed(history or []):
            if turn["role"] == "user":
                found = self.detect_manual(turn["content"])
                if found:
                    return found
        if len(self.retriever.manual_ids) == 1:
            return self.retriever.manual_ids[0]
        return None

    # -------------------------------------------------- answering
    @staticmethod
    def _search_query(question: str, history: list[dict]) -> str:
        """Short follow-ups ('and how often?') get the previous user question as context."""
        if len(question.split()) < 6:
            prev = [t["content"] for t in (history or []) if t["role"] == "user"]
            if prev:
                return f"{prev[-1]} {question}"
        return question

    def prepare(self, question: str, manual_id: str | None = None, history: list[dict] | None = None) -> dict:
        """Everything before writing the answer: pick the manual, retrieve, decide the outcome.

        Returns a dict with "mode" in: missing_manual | clarify | not_found | answer.
        For "answer" it also carries the hits and the LLM messages to send."""
        history = history or []
        named = self.detect_manual(question, loaded_only=False)
        if named and named not in self.retriever.manual_ids:
            label = config.manual_by_id(named)["label"]
            return {"mode": "missing_manual", "manual_id": None, "needs_model": False, "sources": [],
                    "answer": f"I don't have the {label} operator manual loaded, so I can't answer for that "
                              "model. Please check with your Mahindra dealer, or add that manual and re-run ingestion."}
        manual_id = self.resolve_manual(question, manual_id, history)
        if manual_id is None:
            labels = ", ".join(m["label"] for m in self.available)
            return {"mode": "clarify", "manual_id": None, "needs_model": True, "sources": [],
                    "answer": "Which tractor is this about? Pick your model above, or include it in your "
                              f"question (manuals loaded: {labels}). Specs differ between models, so I only "
                              "answer from the matching manual."}

        manual = config.manual_by_id(manual_id) or {"label": manual_id}
        hits = self.retriever.search(self._search_query(question, history), manual_id=manual_id)
        relevant = [h for h in hits if h["bm25"] >= MIN_BM25 or h["vector"] >= MIN_VECTOR]
        if not relevant:
            return {"mode": "not_found", "manual_id": manual_id, "needs_model": False, "sources": [],
                    "answer": f"I couldn't find that in the {manual['label']} operator manual. "
                              "For anything not covered there, please contact your Mahindra dealer."}
        return {"mode": "answer", "manual_id": manual_id, "needs_model": False, "hits": relevant,
                "model_label": manual["label"],
                "system": SYSTEM_PROMPT.replace("{model}", manual["label"]),
                "messages": self._llm_messages(question, relevant, manual["label"], history),
                "sources": [{"id": h["id"], "model": h["model"], "manual_id": h["manual_id"],
                             "heading": h["heading"], "pages": h["pages"], "score": round(h["score"], 4),
                             "text": h["text"]} for h in relevant]}

    def answer(self, question: str, manual_id: str | None = None, history: list[dict] | None = None) -> dict:
        """Complete answer in one go (CLI, eval)."""
        prep = self.prepare(question, manual_id, history)
        if prep["mode"] != "answer":
            return prep
        mode = llm.provider()
        if mode == "none":
            text = self._extractive(question, prep["hits"])
        else:
            try:
                text = llm.chat(prep["system"], prep["messages"]).strip()
            except llm.LLMError as e:
                print(f"[LLM error] {e}", flush=True)
                text = LLM_DOWN_NOTE + self._extractive(question, prep["hits"], header=False)
                mode = "none"
        return {"answer": text, "mode": mode, "manual_id": prep["manual_id"], "needs_model": False,
                "sources": prep["sources"]}

    def answer_stream(self, question: str, manual_id: str | None = None, history: list[dict] | None = None):
        """Yield events for the UI:
            {"type": "meta", "mode", "manual_id", "needs_model", "sources"}   once, first
            {"type": "delta", "text"}                                         answer text, in pieces
            {"type": "done"}                                                  last
        """
        prep = self.prepare(question, manual_id, history)
        sources = [{k: v for k, v in s.items() if k != "text"} for s in prep.get("sources", [])]
        mode = prep["mode"] if prep["mode"] != "answer" else llm.provider()
        yield {"type": "meta", "mode": mode, "manual_id": prep["manual_id"],
               "needs_model": prep["needs_model"], "sources": sources}
        if prep["mode"] != "answer":
            yield {"type": "delta", "text": prep["answer"]}
        elif mode == "none":
            yield {"type": "delta", "text": self._extractive(question, prep["hits"])}
        else:
            try:
                for piece in llm.chat_stream(prep["system"], prep["messages"]):
                    yield {"type": "delta", "text": piece}
            except llm.LLMError as e:
                print(f"[LLM error] {e}", flush=True)
                yield {"type": "delta", "text": "\n\n" + LLM_DOWN_NOTE + self._extractive(question, prep["hits"], header=False)}
        yield {"type": "done"}

    @staticmethod
    def _llm_messages(question, hits, model_label, history) -> list[dict]:
        blocks = []
        for i, h in enumerate(hits, 1):
            pages = ", ".join(str(p) for p in h["pages"])
            blocks.append(f'<excerpt n="{i}" section="{h["heading"]}" pages="{pages}">\n{h["text"]}\n</excerpt>')
        user = (f"Tractor model: {model_label}\n\nManual excerpts:\n" + "\n\n".join(blocks) +
                f"\n\nCustomer question: {question}")
        # earlier turns: must start with a user turn and alternate roles (Anthropic requires it)
        msgs = []
        for t in history[-6:]:
            if t.get("role") not in ("user", "assistant") or not t.get("content"):
                continue
            if not msgs and t["role"] == "assistant":
                continue
            if msgs and msgs[-1]["role"] == t["role"]:
                msgs[-1]["content"] += "\n" + t["content"]
            else:
                msgs.append({"role": t["role"], "content": t["content"]})
        if msgs and msgs[-1]["role"] == "user":
            msgs.pop()
        msgs.append({"role": "user", "content": user})
        return msgs

    @staticmethod
    def _extractive(question: str, hits: list[dict], max_sents: int = 5, header: bool = True) -> str:
        """No-LLM mode: return the most relevant sentences from the top passages, with pages."""
        q = set(tokenize(question))
        scored = []
        for rank, h in enumerate(hits[:3]):
            for s in re.split(r"(?<=[.!?])\s+", h["text"]):
                if len(s.split()) < 4:
                    continue
                overlap = len(q & set(tokenize(s)))
                if overlap:
                    scored.append((overlap - 0.3 * rank, s.strip(), h))
        scored.sort(key=lambda x: -x[0])
        if not scored:
            h = hits[0]
            return f'From "{h["heading"]}" [p. {h["pages"][0]}]:\n{h["text"][:600]}…'
        lines = [f'- {s} [p. {h["pages"][0]}]' for _, s, h in scored[:max_sents]]
        intro = "Here are the most relevant lines from the manual:\n" if header else ""
        return intro + "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("question")
    ap.add_argument("--model", help="manual_id, e.g. emax-20s (see config.py)")
    a = ap.parse_args()
    r = SupportBot().answer(a.question, a.model)
    print(r["answer"])
    if r["sources"]:
        print("\nSources:")
        for s in r["sources"]:
            print(f'  {s["model"]} · {s["heading"]} · p. {", ".join(map(str, s["pages"]))}  (score {s["score"]})')


if __name__ == "__main__":
    main()
