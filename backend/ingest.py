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
from collections import Counter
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
        ensure_thumbnails(pdf_path, manual_id, len(pages))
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


def ensure_thumbnails(pdf_path: Path, manual_id: str, n_pages: int):
    """Page text can come from a cache made elsewhere; the page images for the UI are cheap
    to render, so (re)create any that are missing instead of redoing OCR."""
    img_dir = config.IMAGES_DIR / manual_id
    img_dir.mkdir(parents=True, exist_ok=True)
    # a page image may be .png (made here) or .jpg (from the deploy data package)
    missing = [i for i in range(n_pages)
               if not (img_dir / f"{i + 1}.png").exists() and not (img_dir / f"{i + 1}.jpg").exists()]
    if not missing:
        return
    print(f"    rendering {len(missing)} page images (text from cache, no OCR needed)", flush=True)
    pdf = pdfium.PdfDocument(str(pdf_path))
    try:
        for i in missing:
            pdf[i].render(scale=110 / 72).to_pil().save(img_dir / f"{i + 1}.png", optimize=True)
    finally:
        pdf.close()


def _tesseract_available() -> bool:
    try:
        pytesseract.get_tesseract_version()
        return True
    except Exception:
        return False


def fix_rotated_pages(pdf_path: Path, manual_id: str, pages: list[dict]) -> int:
    """Some pages (e.g. the 6065/6075 Routine Service Schedule) are printed sideways, so OCR reads
    them as garbage. For each low-quality page, ask Tesseract which way the text runs; if it is
    rotated and re-reading it upright gives better text, keep that text, remember the rotation
    (the vision pass and the page viewer use it) and turn the page image upright.
    A sideways page that was already sent to the vision model unrotated is queued again."""
    todo = [p for p in pages if "osd_checked" not in p
            and (p.get("ocr_text") if p["method"] == "vision" else p["text"]) is not None
            and text_quality(p.get("ocr_text") or p["text"]) < config.VISION_QUALITY]
    if not todo or not _tesseract_available():
        return 0
    fixed = 0
    pdf = pdfium.PdfDocument(str(pdf_path))
    try:
        for p in todo:
            p["osd_checked"] = True
            page = pdf[p["page"] - 1]
            try:
                osd = pytesseract.image_to_osd(page.render(scale=150 / 72, grayscale=True).to_pil(),
                                               config="--psm 0")
                rot = int(re.search(r"Rotate: (\d+)", osd).group(1))
            except Exception:
                continue                                  # too little text to tell: leave it
            # Only sideways (90/270): upside-down guesses on diagram pages were all wrong in testing.
            if rot not in (90, 270):
                continue
            hi = page.render(scale=config.OCR_DPI / 72, grayscale=True).to_pil()
            before = p.get("ocr_text") or p["text"]
            after = pytesseract.image_to_string(hi.rotate(-rot, expand=True), config="--psm 3")
            # A real sideways page (a schedule table) gives hundreds of words once upright; a
            # diagram or decal page gives a handful, so require plenty of words AND better quality.
            if len(re.findall(r"[A-Za-z]{3,}", after)) < 100 or text_quality(after) <= text_quality(before):
                continue                                  # not convincingly sideways: keep as is
            p["rotation"] = rot
            p["quality"] = round(text_quality(after), 2)
            if p["method"] == "vision":                   # transcribed sideways before: redo it
                p["method"], p["text"] = "ocr", after
                p.pop("ocr_text", None)
            else:
                p["text"] = after
            for ext in (".png", ".jpg"):                  # page image upright for the viewer
                f = config.IMAGES_DIR / manual_id / f"{p['page']}{ext}"
                if f.exists():
                    from PIL import Image
                    Image.open(f).rotate(-rot, expand=True).save(f)
            fixed += 1
    finally:
        pdf.close()
    save_pages(manual_id, pages)
    return fixed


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


_TABLE_WORDS = re.compile(r"(?i)\b(hours?|hrs|interval|schedule|capacity|capacities|specifications?|"
                          r"torque|litre|liter|quart|gallon|psi|kpa|lubricat)")


def vision_candidates(manuals: dict, only: dict | None, tables_only: bool = False,
                      skip_tables: bool = False) -> list[tuple]:
    """Pages to re-read, most useful first: low-quality pages that mention schedules/specs
    (the tables owners ask about), then the rest by worst OCR quality. Near-empty pages
    (pure pictures) are skipped unless named with --vision-pages."""
    out = []
    for mid, (pdf_path, pages) in manuals.items():
        for p in pages:
            if only is not None:            # pages named with --vision-pages are (re)done even if done before
                if p["page"] in only.get(mid, set()):
                    out.append((0, 0.0, mid, p))
                continue
            if p["method"] == "vision":
                continue
            if p.get("quality", 1) >= config.VISION_QUALITY or len(p["text"].strip()) < 30:
                continue
            out.append((0 if _TABLE_WORDS.search(p["text"]) else 1, p.get("quality", 0), mid, p))
    if tables_only:
        out = [t for t in out if t[0] == 0]      # schedule / spec / capacity pages only
    if skip_tables:
        out = [t for t in out if t[0] != 0]      # leave those for the stronger model
    out.sort(key=lambda t: (t[0], t[1]))
    return out


def vision_all(manuals: dict, only: dict | None, max_pages: int | None, tables_only: bool = False,
               skip_tables: bool = False):
    """Re-transcribe pages with a vision model, paced for free-tier limits. Saves after every
    page, so an interrupted or quota-limited run continues where it stopped next time."""
    import io
    import llm
    if not os.environ.get("VISION_API_KEY") and llm.provider() == "none":
        print("! --vision needs VISION_API_KEY (e.g. a free Gemini key); skipped")
        return
    todo = vision_candidates(manuals, only, tables_only, skip_tables)
    if max_pages:
        todo = todo[:max_pages]
    if not todo:
        print("Vision: nothing left to transcribe.")
        return
    rpm = float(os.environ.get("VISION_RPM", config.VISION_RPM))
    gap = 60.0 / max(rpm, 0.1)
    print(f"Vision: {len(todo)} pages to transcribe, about {len(todo) * gap / 60:.0f} min at {rpm:g} per minute "
          f"(Ctrl+C is safe; finished pages are kept)")
    docs, done, last = {}, 0, 0.0
    try:
        for n, (_, _, mid, p) in enumerate(todo, 1):
            pdf_path, pages = manuals[mid]
            if mid not in docs:
                docs[mid] = pdfium.PdfDocument(str(pdf_path))
            # sharper images help the model keep schedule-grid columns apart
            dpi = int(os.environ.get("VISION_DPI", "200"))
            img = docs[mid][p["page"] - 1].render(scale=dpi / 72).to_pil().convert("RGB")
            if p.get("rotation"):
                img = img.rotate(-p["rotation"], expand=True)   # sideways page: send it upright
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=85)
            for attempt in range(4):
                wait = gap - (time.time() - last)
                if wait > 0:
                    time.sleep(wait)
                last = time.time()
                try:
                    text = llm.transcribe_page(buf.getvalue(), mime="image/jpeg")
                except llm.LLMError as e:
                    msg = str(e)
                    if msg.startswith("429") and re.search(r"(?i)per.?day|daily|PerDay", msg):
                        print(f"Vision: daily free-tier quota reached after {done} pages. "
                              "Run the same command again tomorrow; it continues from here.")
                        return
                    if msg.startswith(("429", "500", "502", "503", "504", "timeout", "network")) and attempt < 3:
                        why = "slow response" if msg.startswith(("timeout", "network")) else "rate-limited or busy"
                        print(f"    {why}, retrying in 60 s ({msg[:70]})", flush=True)
                        time.sleep(60)
                        continue
                    print(f"    ! {mid} p.{p['page']} skipped: {msg[:200]}")
                    break
                p.setdefault("ocr_text", p["text"])      # keep the original OCR text, even on a redo
                p["text"] = text
                p["method"] = "vision"
                save_pages(mid, pages)                   # checkpoint after every page
                done += 1
                print(f"    [{n}/{len(todo)}] {mid} p.{p['page']} transcribed", flush=True)
                break
    except KeyboardInterrupt:
        print(f"\nVision: stopped after {done} pages (saved). Run again to continue.")
    finally:
        for d in docs.values():
            d.close()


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
_SENTENCE_WORDS = {"can", "could", "may", "will", "must", "never", "not", "cause", "causes", "result",
                   "injury", "death", "serious", "obtain", "immediately", "avoid", "always", "should",
                   "if", "any", "failure", "above", "injected", "personal"}
_VOCAB: dict = {}   # word -> count in the manual being chunked (set in build_sections)
_MODE = {"title_case": False}   # some manuals write section titles as "Oil Level Check", not in capitals
_SMALL_WORDS = {"and", "or", "of", "the", "to", "for", "on", "in", "with", "a", "an", "from", "by", "at", "as"}


def is_title_case_heading(line: str) -> bool:
    s = line.strip(" :-•>*")
    words = s.split()
    if not 2 <= len(words) <= 6 or s.endswith((".", ",", ";")) or re.search(r"\d", s):
        return False
    caps = [w for w in words if w.lower() not in _SMALL_WORDS]
    if not caps or not all(w[0].isupper() and (w[1:].islower() or len(w) <= 4) for w in caps):
        return False
    if any(w.isupper() and len(w) > 4 for w in caps):
        return False
    letters = re.findall(r"[A-Za-z]+", s)
    if sum(w.lower() in _SENTENCE_WORDS for w in letters) >= 1 or any(w.lower() in SIGNAL_WORDS for w in letters):
        return False
    return all(_VOCAB.get(w.lower(), 0) >= 3 for w in letters if len(w) >= 3)


def fix_ocr(line: str) -> str:
    for pat, rep in OCR_FIXES:
        line = re.sub(pat, rep, line, flags=re.IGNORECASE)
    return line


def clean_lines(text: str) -> list[str]:
    out = []
    for line in text.replace("\r", "\n").split("\n"):
        line = re.sub(r"^[\s>\u00bb\u25ba\u25b6*\u2022=\u25a0\u25a1\u25aa\u2122]+", "", line).strip()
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
    """Short line that is mostly capital letters, e.g. 'MONITOR LAMP', 'DAILY INSPECTION'
    (or, for manuals that use them, a short Title Case line such as 'Oil Level Check')."""
    if _MODE["title_case"] and is_title_case_heading(line):
        return True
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
    # OCR often reads the warning-triangle icon as "A", "Ay", "Z\" in front of the signal word
    if any(w.lower().strip("s") in SIGNAL_WORDS or w.lower() in SIGNAL_WORDS for w in words[:3]):
        return False                      # DANGER/WARNING boxes stay inside their section
    if sum(w.lower() in _SENTENCE_WORDS for w in words) >= 2:
        return False                      # an all-caps warning sentence, not a title
    if not re.match(r"[A-Za-z0-9(]", s):
        return False                      # starts with OCR junk such as "{|" or "‘"
    if "," in s or re.search(r"[a-z]\.\s", s, re.I):
        return False                      # titles have no commas or mid-line full stops; wrapped sentences do
    if _VOCAB and any(_VOCAB.get(w.lower(), 0) < 3 for w in words if len(w) >= 3):
        return False                      # a word seen only once or twice in the manual = OCR garbage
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
# words that real chapter titles contain ("6. MAINTENANCE", "3. DESCRIPTION OF TRACTOR CONTROLS");
# numbered items like "1. ENGINE GLOW PLUG INDICATOR" at the top of a page are not chapters
_CHAPTER_WORDS = re.compile(r"SAFETY|INTRODUCTION|GENERAL|INFORMATION|CONTROLS|INSTRUMENTS|OPERATION|OPERATING|"
                            r"PROCEDURE|MAINTENANCE|SERVICE|LUBRICATION|TROUBLESHOOT|STORAGE|SPECIFICATION|"
                            r"IMPLEMENT|ATTACHMENT|ELECTRICAL|WARRANTY|INDEX|APPENDIX")
_NOT_HEADINGS = {"symptom remedy", "symptom cause remedy", "remedy", "cause"}


def _line_key(line: str) -> str:
    return re.sub(r"[^a-z]", "", line.lower())


SCHEDULE_TITLE = "Routine Service Schedule"


def is_schedule_page(text: str) -> bool:
    """A maintenance/service schedule table: many "Every N Hrs." entries or a row of hour columns."""
    every = len(re.findall(r"(?i)every\s+\d{2,4}\s*(?:hrs|hours|h)\b", text))
    hour_cols = len(re.findall(r"(?i)\b\d{2,4}\s*hrs?\.?", text))
    return every >= 5 or hour_cols >= 15


def build_sections(pages: list[dict]) -> list[dict]:
    """Walk pages in order; a heading starts a new section; sections carry page spans.
    Headings are prefixed with their chapter, e.g. "Troubleshooting › Engine System"."""
    sections = []
    chapter, chapter_no = "", 0
    current = {"heading": "Introduction", "lines": [], "pages": set()}

    def page_lines(p):
        if p["method"] == "vision":
            # keep a "\x00" marker on Markdown headings ("## Routine Maintenance Schedule")
            return [("\x00" + re.sub(r"^#+\s*", "", l).strip()) if re.match(r"^#{1,4}\s", l.strip())
                    else l.strip() for l in p["text"].split("\n") if l.strip()]
        return clean_lines(p["text"])

    # Running headers/footers (company name, "OPERATING INSTRUCTIONS", manual title) repeat on
    # many pages; as headings they would swallow the real sections, so drop them.
    all_lines = [page_lines(p) for p in pages]
    _VOCAB.clear()
    _VOCAB.update(Counter(w.lower() for ls in all_lines for l in ls for w in re.findall(r"[A-Za-z]+", l)))
    _MODE["title_case"] = False
    title_lines = sum(is_title_case_heading(l) for ls in all_lines for l in ls)
    _MODE["title_case"] = title_lines / max(1, len(pages)) > 2.0
    counts = Counter(k for ls in all_lines for k in {_line_key(l) for l in ls})
    min_pages = max(5, int(0.15 * len(pages)))
    boilerplate = {k for k, n in counts.items() if n >= min_pages and len(k) > 3}

    for p, lines in zip(pages, all_lines):
        if is_toc_page(lines):
            continue
        lines = [l for l in lines if _line_key(l) not in boilerplate]
        # A service-schedule page (often a sideways table whose title banner OCR can't read):
        # give it its own section so every piece is labelled "Routine Service Schedule > ...".
        outer_chapter = None
        if is_schedule_page(p["text"]) and not any(l.startswith("\x00") for l in lines):
            if current["lines"]:
                sections.append(current)
            current = {"heading": SCHEDULE_TITLE, "lines": [], "pages": {p["page"]}}
            outer_chapter, chapter = chapter, SCHEDULE_TITLE
        for pos, line in enumerate(lines):
            md_heading = line.startswith("\x00")
            line = line.lstrip("\x00").strip("*").strip()
            m = _CHAPTER.match(line.strip())
            # chapter titles start a page and their numbers go up ("5. STOPPING THE ENGINE"
            # in the middle of a page is a numbered step, not a chapter)
            if (m and pos < 3 and chapter_no < int(m.group(1)) <= chapter_no + 3
                    and _CHAPTER_WORDS.search(m.group(2))):
                chapter, chapter_no = heading_text(m.group(2)), int(m.group(1))
            if (md_heading or is_heading(line)) and line.strip().lower() not in _NOT_HEADINGS:
                if current["lines"]:
                    sections.append(current)
                h = heading_text(line)
                if chapter and h.lower() != chapter.lower():
                    h = f"{chapter} › {h}"
                current = {"heading": h, "lines": [], "pages": {p["page"]}}
            else:
                current["lines"].append((p["page"], line))
                current["pages"].add(p["page"])
        if outer_chapter is not None:        # the schedule label applies to that page only
            chapter = outer_chapter
            if current["lines"]:
                sections.append(current)
            current = {"heading": chapter or "Introduction", "lines": [], "pages": set()}
    if current["lines"]:
        sections.append(current)
    return sections


def _with_page_markers(words: list[tuple[str, int]]) -> str:
    """Join words, inserting "[p.35]" wherever a new page starts, so the answer model can cite
    the exact page of a fact even when a section spans two pages."""
    out, last = [], None
    for w, pg in words:
        if pg != last:
            out.append(f"[p.{pg}]")
            last = pg
        out.append(w)
    return " ".join(out)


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
        out.append({"heading": sec["heading"], "text": _with_page_markers(win), "pages": pages})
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
                    help="re-read low-quality pages (tables, schedules, spec sheets) with a vision model")
    ap.add_argument("--vision-max", type=int, default=None, help="at most this many pages in this run")
    ap.add_argument("--vision-tables-only", action="store_true",
                    help="only pages that mention schedules, hours, capacities or specs (use a stronger model)")
    ap.add_argument("--vision-skip-tables", action="store_true",
                    help="every low-quality page EXCEPT those (for a fast/lite model)")
    ap.add_argument("--vision-pages", default="",
                    help="only these pages, e.g. emax-20s:66,67;1626:105")
    args = ap.parse_args(argv)

    pdfs = sorted(args.pdf_dir.glob("*.pdf"))
    if not pdfs:
        sys.exit(f"No PDFs found in {args.pdf_dir}")

    manuals, labels = {}, {}
    for pdf in pdfs:
        manual = config.manual_for_file(pdf.name)
        if manual is None:
            print(f"! skipping {pdf.name}: no entry in config.MANUALS matches this file name")
            continue
        if manual["manual_id"] in manuals:
            print(f"! skipping {pdf.name}: duplicate of {manual['label']}")
            continue
        print(f"- {manual['label']}  ({pdf.name})")
        pages = extract_pages(pdf, manual["manual_id"], args.force, args.workers)
        rotated = fix_rotated_pages(pdf, manual["manual_id"], pages)
        if rotated:
            print(f"    {rotated} sideways page(s) turned upright and re-read")
        manuals[manual["manual_id"]] = (pdf, pages)
        labels[manual["manual_id"]] = manual

    if args.vision:
        only = None
        if args.vision_pages.strip():
            only = {}
            for part in args.vision_pages.split(";"):
                mid, _, nums = part.partition(":")
                only[mid.strip()] = {int(x) for x in nums.split(",") if x.strip()}
        vision_all(manuals, only, args.vision_max, args.vision_tables_only, args.vision_skip_tables)

    all_chunks = []
    for mid, (pdf, pages) in manuals.items():
        n_ocr = sum(p["method"] == "ocr" for p in pages)
        n_vis = sum(p["method"] == "vision" for p in pages)
        weak = [p["page"] for p in pages if p["method"] != "vision" and p.get("quality", 1) < config.VISION_QUALITY]
        chunks = chunk_manual(pages, labels[mid])
        print(f"  {labels[mid]['label']:18} {len(pages):4} pages ({n_ocr} OCR, {n_vis} vision) -> {len(chunks)} chunks"
              + (f"   {len(weak)} low-quality pages left" if weak else ""))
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
