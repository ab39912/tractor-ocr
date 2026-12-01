"""Project configuration: which manual covers which tractor models, and paths.

Each entry maps a manual (matched by a substring of the PDF file name) to:
  - manual_id:  short stable id used in the index
  - label:      what the user sees in the UI
  - category:   Mahindra product line
  - aliases:    regexes that, if found in a user question, select this manual

Series manuals (Max, 4500, 5100, 6000) cover several model numbers.
The alias regexes for those are broad on purpose (e.g. "45xx" -> 4500 series).
CHECK THEM against the model list on the first pages of each manual and tighten
if needed.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent
MANUALS_DIR = ROOT / "manuals"          # put the downloaded PDFs here
DATA_DIR = ROOT / "data"                # generated: page text, chunks, index, images
PAGES_DIR = DATA_DIR / "pages"
IMAGES_DIR = DATA_DIR / "page_images"
CHUNKS_FILE = DATA_DIR / "chunks.jsonl"
INDEX_FILE = DATA_DIR / "index.pkl"

# Each manual is matched by file name: "keys" are compared after lower-casing and removing
# everything except letters and digits, so "2660-PST-Cab-Operator-Manual.pdf" and
# "2660PSTCab.pdf" both match "2660pstcab". More specific keys come first.
# "aliases" are regexes that pick this manual when a question names the model.
MANUALS = [
    {"keys": ["emax20s"], "manual_id": "emax-20s", "label": "eMax 20S", "category": "Sub Compact",
     "aliases": [r"\bemax\s*-?\s*20\s*s\b", r"\b20s\b"]},
    {"keys": ["emax2225l", "emax22l", "emax25l"], "manual_id": "emax-22l-25l", "label": "eMax 22L / 25L HST", "category": "Sub Compact",
     "aliases": [r"\bemax\s*-?\s*2[25]\s*l\b", r"\b2[25]l\b"]},
    {"keys": ["max26xlt", "maxseries"], "manual_id": "max-26xlt", "label": "Max 26XLT", "category": "Compact",
     "aliases": [r"(?<![a-z])max\s*26", r"\b26\s*xlt\b"]},
    {"keys": ["1626"], "manual_id": "1626", "label": "1626", "category": "Compact Utility", "aliases": [r"\b1626\b"]},
    {"keys": ["1635"], "manual_id": "1635", "label": "1635", "category": "Compact Utility", "aliases": [r"\b1635\b"]},
    {"keys": ["1640"], "manual_id": "1640", "label": "1640", "category": "Compact Utility", "aliases": [r"\b1640\b"]},
    {"keys": ["2638"], "manual_id": "2638", "label": "2638", "category": "Compact Utility", "aliases": [r"\b2638\b"]},
    {"keys": ["2645"], "manual_id": "2645", "label": "2645", "category": "Compact Utility", "aliases": [r"\b2645\b"]},
    {"keys": ["2660pstcab"], "manual_id": "2660-pst-cab", "label": "2660 PST Cab", "category": "Compact Utility",
     "aliases": [r"\b2660\s*-?\s*pst\s*-?\s*cab"]},
    {"keys": ["2660pst"], "manual_id": "2660-pst", "label": "2660 PST", "category": "Compact Utility",
     "aliases": [r"\b2660\s*-?\s*pst\b(?!\s*-?\s*cab)"]},
    # the downloaded file is named "2260HST.pdf", but its cover says 2660 HST Cab
    {"keys": ["2660hstcab", "2660hst", "2260hst"], "manual_id": "2660-hst-cab", "label": "2660 HST Cab", "category": "Compact Utility",
     "aliases": [r"\b2660\s*-?\s*hst"]},
    {"keys": ["2670pstcab", "2670"], "manual_id": "2670-pst-cab", "label": "2670 PST Cab", "category": "Compact Utility",
     "aliases": [r"\b2670\b"]},
    {"keys": ["45404550", "4500series"], "manual_id": "4500-series", "label": "4540 / 4550", "category": "Compact Utility",
     "aliases": [r"\b45[45]0\b", r"\b4500 series\b"]},
    {"keys": ["5100series", "51455155"], "manual_id": "5100-series", "label": "5145 / 5155", "category": "Compact Utility",
     "aliases": [r"\b51[45]5\b", r"\b5100 series\b"]},
    {"keys": ["6000series", "60656075"], "manual_id": "6000-series", "label": "6065 / 6075 Cab", "category": "Utility",
     "aliases": [r"\b60[67]5\b", r"\b6000 series\b"]},
]
# A bare "2660" is ambiguous (PST, PST Cab or HST Cab), so the bot asks which one.

# Retrieval / answering settings
TOP_K = 6                   # chunks sent to the LLM
CHUNK_MAX_WORDS = 300       # split long sections into windows of this size
CHUNK_OVERLAP_WORDS = 50
MIN_CHUNK_WORDS = 25        # merge smaller pieces into a neighbour
OCR_DPI = 300
MIN_TEXT_CHARS = 40         # below this a page is treated as scanned -> OCR
VISION_QUALITY = 0.62       # pages whose OCR word-quality is below this get the --vision pass

# Owner vocabulary -> manual vocabulary. Added to the keyword query, so a question about a
# "tiller" also finds the "Rotavator" section. Extend from real user questions.
SYNONYMS = {
    "tiller": "rotavator rotary", "rototiller": "rotavator", "rotary": "rotavator",
    "how often": "interval schedule hours maintenance", "interval": "schedule hours",
    "service": "maintenance schedule", "won't": "troubleshooting symptom remedy",
    "doesn't": "troubleshooting symptom remedy", "not working": "troubleshooting symptom remedy",
    "fuel": "diesel", "gas": "diesel fuel", "light": "lamp", "dashboard": "instrument cluster monitor lamp",
    "4wd": "front wheel drive", "four wheel": "front wheel drive 4wd", "tire": "tyre inflation",
    "tires": "tyre inflation", "oil can": "engine oil pressure warning lamp", "battery light": "charge warning lamp",
    "capacity": "quantity specification", "how much": "quantity capacity", "grease": "greasing points",
    "oil change": "routine service schedule change oil interval hours", "change oil": "routine service schedule interval hours", "change the oil": "routine service schedule interval hours", "filter change": "routine service schedule replace filter interval hours", "every day": "daily inspection", "each day": "daily inspection", "before using": "before operation check list", "hst": "hydrostatic transmission", "headlight": "lamp bulb low beam", "headlights": "lamp bulb low beam", "loader": "front loader", "mower": "mid pto implement",
}

# Optional dense embeddings (pip install sentence-transformers). Falls back to
# TF-IDF + LSA vectors when not installed.
EMBED_MODEL = "sentence-transformers/all-MiniLM-L6-v2"

# LLM provider: "anthropic", "openai", or "none" (extractive answers, no API key needed).
# Overridable with the LLM_PROVIDER environment variable.
LLM_PROVIDER = "anthropic"
ANTHROPIC_MODEL = "claude-sonnet-5-5"
OPENAI_MODEL = "gpt-4o-mini"

# Vision model for re-reading table pages (ingest.py --vision). Any OpenAI-compatible endpoint
# that accepts images; defaults to Gemini's. Set VISION_API_KEY (and optionally VISION_MODEL,
# VISION_BASE_URL, VISION_RPM) in the environment. Model names change: list yours with
#   curl -s "$VISION_BASE_URL/models" -H "Authorization: Bearer $VISION_API_KEY"
VISION_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai"
VISION_MODEL = "gemini-3.8-flash"
VISION_RPM = 8              # stay under the free tier's requests-per-minute limit


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def manual_for_file(filename: str):
    """Return the MANUALS entry whose key appears in the (normalised) file name, else None."""
    name = _norm(filename.rsplit(".", 1)[0])
    for m in MANUALS:
        if any(k in name for k in m["keys"]):
            return m
    return None


def manual_by_id(manual_id: str):
    for m in MANUALS:
        if m["manual_id"] == manual_id:
            return m
    return None
