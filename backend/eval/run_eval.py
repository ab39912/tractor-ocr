"""Evaluate retrieval (and, with an LLM key, answers) against eval/questions.jsonl.

    python eval/run_eval.py                 # retrieval metrics only (fast, free)
    python eval/run_eval.py --answers       # also generate answers and check them (uses the LLM)

Retrieval metrics (a hit = a retrieved chunk covers one of the expected pages):
  hit@1, hit@3, hit@k  and  MRR (mean reciprocal rank of the first hit)
Answer checks (--answers):
  cites_page       answer cites at least one expected page
  contains_fact    answer contains one of the must_contain strings (when given)
  refused_oos      out-of-scope questions get "couldn't find" instead of an invented answer
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config  # noqa: E402
from bot import SupportBot  # noqa: E402


def first_hit_rank(hits, expected):
    for r, h in enumerate(hits, 1):
        if set(h["pages"]) & expected:
            return r
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", default=str(Path(__file__).with_name("questions.jsonl")))
    ap.add_argument("--answers", action="store_true", help="also evaluate generated answers (needs LLM key)")
    ap.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args()

    bot = SupportBot()
    rows = [json.loads(l) for l in open(a.file, encoding="utf-8") if l.strip()]
    rows = [r for r in rows if r["manual_id"] in bot.retriever.manual_ids]
    inscope = [r for r in rows if not r.get("out_of_scope")]
    k = config.TOP_K

    ranks, misses = [], []
    for r in inscope:
        hits = bot.retriever.search(r["q"], manual_id=r["manual_id"], k=k)
        rank = first_hit_rank(hits, set(r["pages"]))
        ranks.append(rank)
        if rank is None or a.verbose:
            got = [h["pages"] for h in hits[:3]]
            (misses.append if rank is None else print)(f'  rank={rank}  "{r["q"]}"  expected {r["pages"]}  top3 {got}')

    n = len(ranks)
    hit = lambda c: sum(1 for x in ranks if x and x <= c) / n
    mrr = sum(1 / x for x in ranks if x) / n
    print(f"\nRetrieval over {n} questions ({bot.retriever.vectors.kind} + BM25, k={k})")
    print(f"  hit@1 {hit(1):.0%}   hit@3 {hit(3):.0%}   hit@{k} {hit(k):.0%}   MRR {mrr:.2f}")
    if misses:
        print("  misses:")
        print("\n".join(misses))

    if not a.answers:
        return
    import llm
    if llm.provider() == "none":
        sys.exit("--answers needs ANTHROPIC_API_KEY or OPENAI_API_KEY")
    cites = facts = facts_n = refused = 0
    for r in rows:
        res = bot.answer(r["q"], r["manual_id"])
        text = res["answer"]
        if r.get("out_of_scope"):
            ok = res["mode"] == "not_found" or "couldn't find" in text.lower() or "could not find" in text.lower()
            refused += ok
            if not ok or a.verbose:
                print(f'  [OOS {"ok" if ok else "ANSWERED"}] {r["q"]}\n    {text[:200]}')
            continue
        cited = {int(p) for p in re.findall(r"[\[【]p(?:p|age)?\.?\s*(\d+)", text)}
        cites += bool(cited & set(r["pages"]))
        if r.get("must_contain"):
            facts_n += 1
            facts += any(s.lower() in text.lower() for s in r["must_contain"])
    oos = len(rows) - len(inscope)
    print(f"\nAnswers ({llm.provider()})")
    print(f"  cites an expected page   {cites}/{len(inscope)} ({cites / len(inscope):.0%})")
    if facts_n:
        print(f"  contains expected fact   {facts}/{facts_n}")
    if oos:
        print(f"  refuses out-of-scope     {refused}/{oos}")


if __name__ == "__main__":
    main()
