"""Download and unpack the data package during a deploy (Render build step).

Either set
    DATA_URL      a direct download link to tractchat-data.tar (public repo release asset), or
    DATA_REPO     owner/repo, e.g. ab39912/tractor-ocr
    DATA_TAG      release tag, default data-v1
    GITHUB_TOKEN  only for a private repo: a fine-grained token with "Contents: read" on that repo
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tarfile
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ASSET = "tractchat-data.tar"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None                       # we follow it ourselves, without the GitHub token


def _get(url: str, headers: dict) -> urllib.request.addinfourl:
    req = urllib.request.Request(url, headers={"User-Agent": "tractchat-deploy", **headers})
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        return opener.open(req, timeout=60)
    except urllib.error.HTTPError as e:
        if e.code in (301, 302, 303, 307, 308) and e.headers.get("Location"):
            # GitHub sends asset downloads to a storage URL that must NOT get the token
            return urllib.request.urlopen(urllib.request.Request(
                e.headers["Location"], headers={"User-Agent": "tractchat-deploy"}), timeout=600)
        raise SystemExit(f"Download failed: HTTP {e.code} for {url}\n{e.read()[:300]!r}")


def asset_url() -> tuple[str, dict]:
    if os.environ.get("DATA_URL"):
        return os.environ["DATA_URL"], {}
    repo = os.environ.get("DATA_REPO")
    if not repo:
        raise SystemExit("Set DATA_URL, or DATA_REPO (owner/repo) [+ DATA_TAG, GITHUB_TOKEN for a private repo].")
    tag = os.environ.get("DATA_TAG", "data-v1")
    token = os.environ.get("GITHUB_TOKEN")
    if not token:                         # public repo: plain download link
        return f"https://github.com/{repo}/releases/download/{tag}/{ASSET}", {}
    auth = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"}
    with _get(f"https://api.github.com/repos/{repo}/releases/tags/{tag}", auth) as r:
        release = json.load(r)
    for a in release.get("assets", []):
        if a["name"] == ASSET:
            return a["url"], {"Authorization": f"Bearer {token}", "Accept": "application/octet-stream"}
    raise SystemExit(f"Release {tag} in {repo} has no asset named {ASSET}")


def main():
    url, headers = asset_url()
    print(f"Downloading data package from {url.split('?')[0]}", flush=True)
    with tempfile.TemporaryDirectory() as tmp:
        dest = Path(tmp) / ASSET
        with _get(url, headers) as r, open(dest, "wb") as f:
            shutil.copyfileobj(r, f, length=1 << 20)
        print(f"  {dest.stat().st_size / 1e6:.0f} MB downloaded, unpacking...", flush=True)
        with tarfile.open(dest) as tar:
            for m in tar.getmembers():   # only plain files under data/ and manuals/
                if not (m.isfile() and m.name.split("/")[0] in ("data", "manuals") and ".." not in m.name):
                    sys.exit(f"Unexpected entry in data package: {m.name}")
            if hasattr(tarfile, "data_filter"):
                tar.extractall(ROOT, filter="data")     # safe extraction (Python 3.12+)
            else:
                tar.extractall(ROOT)
    n_img = len(list((ROOT / "data" / "page_images").glob("*/*.jpg")))
    n_pdf = len(list((ROOT / "manuals").glob("*.pdf")))
    print(f"Data ready: chunks.jsonl, {n_img} page images, {n_pdf} PDFs")


if __name__ == "__main__":
    main()
