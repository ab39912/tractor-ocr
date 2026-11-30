"""Quick sanity check across every loaded manual: ask the same common questions of each one
and show the top section found. Not a scored eval (no expected pages), just a way to spot
manuals where OCR or chunking went wrong.

    python eval/smoke_all.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config  # noqa: E402
from bot import SupportBot  # noqa: E402

QUESTIONS = [
    "How often should I change the engine oil?",
    "How do I start the engine?",
    "How do I engage the PTO?",
    "What tire pressure should I use?",
    "How do I check the battery?",
]

bot = SupportBot()
for mid in bot.retriever.manual_ids:
    label = (config.manual_by_id(mid) or {}).get("label", mid)
    print(f"\n== {label}")
    for q in QUESTIONS:
        hits = bot.retriever.search(q, manual_id=mid, k=3)
        top = hits[0] if hits else None
        where = f'{top["heading"][:55]} (p. {", ".join(map(str, top["pages"]))})' if top else "-"
        print(f"   {q[:40]:42} -> {where}")

print("\nModel routing:")
for q in ["my 1626 won't start", "2660 PST cab fuse", "4550 hydraulic oil", "6075 cab filter",
          "eMax 25L hst oil", "max 26 xlt pto", "5155 front axle", "2660 lights", "2670 battery"]:
    found = bot.detect_manual(q)
    print(f"   {q:24} -> {found or 'asks which tractor'}")
