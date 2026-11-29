"""Ingest operator-manual PDFs into page-tagged, section-aware chunks.

    python ingest.py                     # every PDF in ./manuals
    python ingest.py --pdf-dir D:/pdfs   # another folder
    python ingest.py --force             # redo OCR even if cached

Steps per manual:
  1. Read the embedded text of each page. Pages with (almost) no text are
     scanned images, so they are rendered at 300 dpi and OCR'd with Tesseract.
  2. Save a small PNG of every page (the UI shows it next to answers, which
     matters for diagrams such as the warning-lamp panel).
  3. Split text into sections at headings (short upper-case lines such as
     "MONITOR LAMP"), skip table-of-contents pages, and window long sections.
  4. Write data/chunks.jsonl, then build the search index (retrieval.py).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import pypdfium2 as pdfium
import pytesseract

import config

import os
if os.environ.get("TESSERACT_CMD"):          # Windows: path to tesseract.exe
    pytesseract.pytesseract.tesseract_cmd = os.environ["TESSERACT_CMD"]


# ---------------------------------------------------------------- page text

def _page_text_embedded(pdf_path: Path, i: int) -> str:
    pdf = pdfium.PdfDocument(str(pdf_path))
    try:
        tp = pdf[i].get_textpage()
        return tp.get_text_range() or ""
    finally:
        pdf.close()


def _process_page(args):
    """Worker: returns (page_no, text, method) and writes the page thumbnail."""
    pdf_path, i, img_dir, force_ocr = args
    pdf = pdfium.PdfDocument(str(pdf_path))
    try:
        page = pdf[i]
        text = "" if force_ocr else (page.get_textpage().get_text_range() or "")
        method = "text"
        # thumbnail for the UI
        thumb = page.render(scale=110 / 72).to_pil()
        thumb.save(img_dir / f"{i + 1}.png", optimize=True)
        if len(text.strip()) < config.MIN_TEXT_CHARS:
            img = page.render(scale=config.OCR_DPI / 72, grayscale=True).to_pil()
            text = pytesseract.image_to_string(img, config="--psm 3")
            method = "ocr"
        return i + 1, text, method
    finally:
        pdf.close()


def extract_pages(pdf_path: Path, manual_id: str, force: bool, workers: int) -> list[dict]:
    cache = config.PAGES_DIR / f"{manual_id}.json"
    if cache.exists() and not force:
        pages = json.loads(cache.read_text(encoding="utf-8"))
        for p in pages:
            p.setdefault("quality", round(text_quality(p["text"]), 2))
        return pages

    img_dir = config.IMAGES_DIR / manual_id
    img_dir.mkdir(parents=True, exist_ok=True)
    n = len(pdfium.PdfDocument(str(pdf_path)))
    jobs = [(pdf_path, i, img_dir, False) for i in range(n)]
    pages = []
    t0 = time.time()
    with ProcessPoolExecutor(max_workers=workers) as ex:
        for done, (page_no, text, method) in enumerate(ex.map(_process_page, jobs), 1):
            pages.append({"page": page_no, "text": text, "method": method})
            if done % 10 == 0 or done == n:
                print(f"    {done}/{n} pages  ({time.time() - t0:.0f}s)", flush=True)
    pages.sort(key=lambda p: p["page"])
    for p in pages:
        p["quality"] = round(text_quality(p["text"]), 2)
    save_pages(manual_id, pages)
    return pages


def save_pages(manual_id: str, pages: list[dict]):
    config.PAGES_DIR.mkdir(parents=True, exist_ok=True)
    (config.PAGES_DIR / f"{manual_id}.json").write_text(
        json.dumps(pages, ensure_ascii=False, indent=1), encoding="utf-8")


def text_quality(text: str) -> float:
    """Share of tokens that look like real words. Garbled OCR (tables, diagrams) scores low."""
    toks = re.findall(r"\S+", text)
    if not toks:
        return 0.0
    good = [t for t in toks if re.fullmatch(r"[A-Za-z][a-z]{2,}[.,:;)]?|[A-Z]{2,}[.,:]?", t)]
    return len(good) / len(toks)


def vision_pass(pdf_path: Path, manual_id: str, pages: list[dict], only: set[int] | None):
    """Re-transcribe low-quality pages (tables, spec sheets, schedules) with a vision LLM."""
    import llm
    if llm.provider() == "none":
        print("    ! --vision needs ANTHROPIC_API_KEY or OPENAI_API_KEY; skipped")
        return pages
    todo = [p for p in pages
            if p["method"] != "vision" and (p["page"] in only if only else p["quality"] < config.VISION_QUALITY)]
    if not todo:
        return pages
    print(f"    vision transcription of {len(todo)} pages: {[p['page'] for p in todo]}")
    pdf = pdfium.PdfDocument(str(pdf_path))
    import io
    for p in todo:
        img = pdf[p["page"] - 1].render(scale=150 / 72).to_pil()
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        try:
            p["ocr_text"] = p["text"]
            p["text"] = llm.transcribe_page(buf.getvalue())
            p["method"] = "vision"
            save_pages(manual_id, pages)          # checkpoint after every page
        except llm.LLMError as e:
            print(f"    ! page {p['page']}: {e}")
    pdf.close()
    return pages


# ---------------------------------------------------------------- cleaning

_DOT_LEADER = re.compile(r"\.{4,}|(\s\.){4,}")
_PAGE_NO = re.compile(r"^\s*\d{1,3}\s*$")
_FIG_CODE = re.compile(r"^\s*[A-Z]{1,3}\d{3,}[A-Z]?\d*[A-Z]?\s*$")   # e.g. "E20D011A" figure ids


# Frequent Tesseract misreads in these manuals. Phrase-level on purpose: "warming" alone is a
# real word ("warming up the engine"), "warming lamp" is not. Extend as you spot more.
OCR_FIXES = [
    (r"\bwam?ing\b", "warning"), (r"\bwarming (lamp|light|signal|switch)", r"warning \1"),
    (r"\btum (signal|the|on|off|it|left|right)\b", r"turn \1"), (r"\bturing\b", "turning"),
    (r"\bmeasunng\b", "measuring"), (r"\benglne\b", "engine"), (r"\bp7o\b", "PTO"),
]
SIGNAL_WORDS = {"danger", "warning", "caution", "note", "important", "notice"}


def fix_ocr(line: str) -> str:
    for pat, rep in OCR_FIXES:
        line = re.sub(pat, rep, line, flags=re.IGNORECASE)
    return line


def clean_lines(text: str) -> list[str]:
    out = []
    for line in text.replace("\r", "\n").split("\n"):
        line = re.sub(r"^[\s>\u00bb\u25ba\u25b6*\u2022]+", "", line).strip()
        line = fix_ocr(re.sub(r"[ \t]+", " ", line))
        if not line or _PAGE_NO.match(line) or _FIG_CODE.match(line):
            continue
        out.append(line)
    return out


def is_toc_page(lines: list[str]) -> bool:
    if not lines:
        return False
    leaders = sum(1 for l in lines if _DOT_LEADER.search(l) or re.search(r"\.\.\.|…", l))
    ends_in_page_ref = sum(1 for l in lines if re.search(r"[A-Za-z].*\s\d{1,3}\s*$", l))
    head = " ".join(lines[:3]).upper()
    return leaders >= 5 or (len(lines) >= 8 and ends_in_page_ref / len(lines) >= 0.4) or "TABLE OF CONTENTS" in head or (head.startswith("CONTENTS") and leaders >= 2)


def is_heading(line: str) -> bool:
    """Short line that is mostly capital letters, e.g. 'MONITOR LAMP', 'DAILY INSPECTION'."""
    s = line.strip(" :-•>*")
    if len(s) < 4 or len(s) > 60:
        return False
    letters = [c for c in s if c.isalpha()]
    if len(letters) < 4:
        return False
    upper_ratio = sum(c.isupper() for c in letters) / len(letters)
    if upper_ratio < 0.85:
        return False
    if s.endswith(".") or s.count(" ") > 7:
        return False
    if re.search(r"\d{3,}", s):          # spec values, part numbers
        return False
    words = re.findall(r"[A-Za-z]+", s)
    if words and words[0].lower() in SIGNAL_WORDS:
        return False                      # DANGER/WARNING boxes stay inside their section
    if len(words) < 2:
        return False                      # single words are usually OCR'd diagram labels or table headers
    if sum(not re.search(r"[aeiouyAEIOUY]", w) for w in words if len(w) > 3):
        return False                      # garbled OCR ("Stnv")
    return True


_KEEP_UPPER = {"PTO", "HST", "ROPS", "4WD", "2WD", "LED", "RPM", "SAE", "API", "DPF", "PST", "HYD"}
_SMALL = {"and", "or", "of", "the", "to", "for", "on", "in", "with", "a", "an", "from", "by"}


def heading_text(line: str) -> str:
    s = re.sub(r"^\d+(\.\d+)*\.?\s*", "", line.strip(" :-•>*»"))   # drop "3.1." numbering
    out = []
    for i, w in enumerate(s.split()):
        core = re.sub(r"[^A-Za-z0-9]", "", w).upper()
        if core in _KEEP_UPPER:
            out.append(w.upper())
        elif i and w.lower() in _SMALL:
            out.append(w.lower())
        else:
            out.append(w[:1].upper() + w[1:].lower())
    return " ".join(out) or line


# ---------------------------------------------------------------- chunking

_CHAPTER = re.compile(r"^#*\s*(\d{1,2})\.\s+([A-Z][A-Z &/,'\-]{3,})$")   # "8. TROUBLESHOOTING"
_NOT_HEADINGS = {"symptom remedy", "symptom cause remedy", "remedy", "cause"}


def build_sections(pages: list[dict]) -> list[dict]:
    """Walk pages in order; a heading starts a new section; sections carry page spans.
    Headings are prefixed with their chapter, e.g. "Troubleshooting › Engine System"."""
    sections = []
    chapter = ""
    current = {"heading": "Introduction", "lines": [], "pages": set()}
    for p in pages:
        if p["method"] == "vision":
            lines = [re.sub(r"^#+\s*", "", l).strip() for l in p["text"].split("\n") if l.strip()]
        else:
            lines = clean_lines(p["text"])
        if is_toc_page(lines):
            continue
        for line in lines:
            m = _CHAPTER.match(line.strip())
            if m:
                chapter = heading_text(m.group(2))
            if is_heading(line) and line.strip().lower() not in _NOT_HEADINGS:
                if current["lines"]:
                    sections.append(current)
                h = heading_text(line)
                if chapter and h.lower() != chapter.lower():
                    h = f"{chapter} › {h}"
                current = {"heading": h, "lines": [], "pages": {p["page"]}}
            else:
                current["lines"].append((p["page"], line))
                current["pages"].add(p["page"])
    if current["lines"]:
        sections.append(current)
    return sections


def window_section(sec: dict) -> list[dict]:
    """Split a section into ~CHUNK_MAX_WORDS windows, each knowing its pages."""
    words = []   # (word, page)
    for page, line in sec["lines"]:
        for w in line.split():
            words.append((w, page))
    if not words:
        return []
    size, overlap = config.CHUNK_MAX_WORDS, config.CHUNK_OVERLAP_WORDS
    out, start = [], 0
    while start < len(words):
        win = words[start:start + size]
        pages = sorted({pg for _, pg in win})
        out.append({"heading": sec["heading"], "text": " ".join(w for w, _ in win), "pages": pages})
        if start + size >= len(words):
            break
        start += size - overlap
    return out


def chunk_manual(pages: list[dict], manual: dict) -> list[dict]:
    pieces = []
    for sec in build_sections(pages):
        pieces.extend(window_section(sec))
    # merge tiny pieces (stray captions, lone headings) into the following piece
    merged = []
    carry = None
    for pc in pieces:
        if carry:
            pc = {"heading": carry["heading"] if len(pc["text"].split()) < config.MIN_CHUNK_WORDS else pc["heading"],
                  "text": f'{carry["heading"]}: {carry["text"]}\n{pc["heading"]}: {pc["text"]}',
                  "pages": sorted(set(carry["pages"]) | set(pc["pages"]))}
            carry = None
        if len(pc["text"].split()) < config.MIN_CHUNK_WORDS:
            carry = pc
            continue
        merged.append(pc)
    if carry:
        if merged:
            last = merged[-1]
            last["text"] += f'\n{carry["heading"]}: {carry["text"]}'
            last["pages"] = sorted(set(last["pages"]) | set(carry["pages"]))
        else:
            merged.append(carry)

    chunks = []
    for n, pc in enumerate(merged):
        chunks.append({
            "id": f'{manual["manual_id"]}-{n:04d}',
            "manual_id": manual["manual_id"],
            "model": manual["label"],
            "category": manual["category"],
            "heading": pc["heading"],
            "pages": pc["pages"],
            "text": pc["text"],
        })
    return chunks


# ---------------------------------------------------------------- main

def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pdf-dir", type=Path, default=config.MANUALS_DIR)
    ap.add_argument("--force", action="store_true", help="re-extract / re-OCR even if cached")
    ap.add_argument("--workers", type=int, default=4, help="parallel OCR processes")
    ap.add_argument("--no-index", action="store_true", help="only write chunks, skip index build")
    ap.add_argument("--vision", action="store_true",
                    help="re-transcribe garbled pages (tables, schedules, spec sheets) with a vision LLM")
    ap.add_argument("--vision-pages", default="",
                    help="with --vision and a single manual: only these pages, e.g. 66,67")
    args = ap.parse_args(argv)

    pdfs = sorted(args.pdf_dir.glob("*.pdf"))
    if not pdfs:
        sys.exit(f"No PDFs found in {args.pdf_dir}")

    all_chunks, seen = [], set()
    for pdf in pdfs:
        manual = config.manual_for_file(pdf.name)
        if manual is None:
            print(f"! skipping {pdf.name}: no entry in config.MANUALS matches this file name")
            continue
        if manual["manual_id"] in seen:
            print(f"! skipping {pdf.name}: duplicate of {manual['label']}")
            continue
        seen.add(manual["manual_id"])
        print(f"- {manual['label']}  ({pdf.name})")
        pages = extract_pages(pdf, manual["manual_id"], args.force, args.workers)
        if args.vision:
            only = {int(x) for x in args.vision_pages.split(",") if x.strip()} or None
            pages = vision_pass(pdf, manual["manual_id"], pages, only)
        n_ocr = sum(p["method"] == "ocr" for p in pages)
        n_vis = sum(p["method"] == "vision" for p in pages)
        weak = [p["page"] for p in pages if p["method"] != "vision" and p.get("quality", 1) < config.VISION_QUALITY]
        chunks = chunk_manual(pages, manual)
        print(f"    {len(pages)} pages ({n_ocr} OCR, {n_vis} vision) -> {len(chunks)} chunks")
        if weak:
            print(f"    low-quality pages (tables/diagrams), consider --vision: {weak}")
        all_chunks.extend(chunks)

    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    with open(config.CHUNKS_FILE, "w", encoding="utf-8") as f:
        for c in all_chunks:
            f.write(json.dumps(c, ensure_ascii=False) + "\n")
    print(f"Wrote {len(all_chunks)} chunks -> {config.CHUNKS_FILE}")

    if not args.no_index:
        from retrieval import build_index
        build_index()


if __name__ == "__main__":
    main()
