"""Pack everything the deployed backend needs into one file for a GitHub Release.

Run in the codespace, from backend/, after ingest.py:
    python scripts/pack_data.py
-> dist/tractchat-data.tar  (page images as JPEG, chunks.jsonl, per-page text, the manual PDFs)

The search index itself is NOT packed: the server rebuilds it from chunks.jsonl during each
deploy (python retrieval.py), so it always matches the server's library versions.
"""
from __future__ import annotations

import io
import sys
import tarfile
from pathlib import Path

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import config  # noqa: E402

OUT = config.ROOT / "dist" / "tractchat-data.tar"


def add_bytes(tar: tarfile.TarFile, name: str, data: bytes):
    info = tarfile.TarInfo(name)
    info.size = len(data)
    tar.addfile(info, io.BytesIO(data))


def main():
    if not config.CHUNKS_FILE.exists():
        sys.exit("No data/chunks.jsonl yet: run python ingest.py first.")
    pdfs = sorted(config.MANUALS_DIR.glob("*.pdf"))
    images = sorted(config.IMAGES_DIR.glob("*/*.png")) + sorted(config.IMAGES_DIR.glob("*/*.jpg"))
    if not images:
        sys.exit("No page images in data/page_images: run python ingest.py first.")
    page_jsons = sorted(config.PAGES_DIR.glob("*.json"))
    if not page_jsons:
        sys.exit("No page cache in data/pages: run python ingest.py first.")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(OUT, "w") as tar:          # JPEG and PDF don't compress further: plain tar
        tar.add(config.CHUNKS_FILE, arcname="data/chunks.jsonl")
        # per-page text (OCR or vision) and rotations: the daily vision job continues from these,
        # and the API uses the rotations to draw sideways pages upright
        for pj in page_jsons:
            tar.add(pj, arcname=f"data/pages/{pj.name}")
        for n, img in enumerate(images, 1):
            rel = img.relative_to(config.ROOT).with_suffix(".jpg").as_posix()
            if img.suffix == ".jpg":
                tar.add(img, arcname=rel)
            else:
                buf = io.BytesIO()
                Image.open(img).convert("RGB").save(buf, "JPEG", quality=80, optimize=True)
                add_bytes(tar, rel, buf.getvalue())
            if n % 300 == 0:
                print(f"  {n}/{len(images)} page images", flush=True)
        for pdf in pdfs:
            tar.add(pdf, arcname=f"manuals/{pdf.name}")
    print(f"Wrote {OUT}  ({OUT.stat().st_size / 1e6:.0f} MB: {len(images)} page images, {len(page_jsons)} page caches, {len(pdfs)} PDFs)")
    print("Next: upload it to a GitHub Release, e.g.\n"
          f"  gh release create data-v1 {OUT.relative_to(config.ROOT)} --title 'TractChat data' --notes 'Deploy data'")


if __name__ == "__main__":
    main()
