"""How far the Gemini vision pass has got, from the per-page cache in data/pages/.

Run from backend/:
    python scripts/vision_status.py           # per-manual table: done / tables left / other left
    python scripts/vision_status.py --count   # one number: pages transcribed by vision so far

The daily workflow compares --count before and after its vision passes to decide whether
anything new needs to be rebuilt and published.

Exits with an error when data/pages/ is missing or empty: without it ingest.py would re-OCR
every page from scratch and drop the vision transcriptions made so far, and the workflow
must not publish that.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import config  # noqa: E402
from ingest import vision_candidates  # noqa: E402


def load_pages() -> dict[str, list[dict]]:
    files = sorted(config.PAGES_DIR.glob("*.json"))
    if not files:
        sys.exit(f"No page cache in {config.PAGES_DIR}. The data package must include data/pages/*.json "
                 "(pack it with scripts/pack_data.py from a machine that has them).")
    return {f.stem: json.loads(f.read_text(encoding="utf-8")) for f in files}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--count", action="store_true", help="print only the number of vision-transcribed pages")
    args = ap.parse_args(argv)

    pages = load_pages()
    done = {mid: sum(p.get("method") == "vision" for p in ps) for mid, ps in pages.items()}
    if args.count:
        print(sum(done.values()))
        return

    manuals = {mid: (None, ps) for mid, ps in pages.items()}
    left = vision_candidates(manuals, None)
    tables = {mid: 0 for mid in pages}
    other = {mid: 0 for mid in pages}
    for kind, _, mid, _ in left:
        (tables if kind == 0 else other)[mid] += 1

    print(f"{'manual':22} {'pages':>5} {'vision':>6} {'tables left':>11} {'other left':>10}")
    for mid, ps in pages.items():
        print(f"{mid:22} {len(ps):5} {done[mid]:6} {tables[mid]:11} {other[mid]:10}")
    print(f"{'total':22} {sum(len(ps) for ps in pages.values()):5} {sum(done.values()):6} "
          f"{sum(tables.values()):11} {sum(other.values()):10}")


if __name__ == "__main__":
    main()
