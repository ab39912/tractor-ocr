"""Hybrid retrieval: BM25 keyword search + vector search, fused with Reciprocal Rank Fusion.

Why hybrid: manuals are full of exact tokens (part numbers, "SAE 10W-30", "540 rpm",
torque values) that keyword search nails, while vector search handles paraphrases
("the light with the oil can" -> "engine oil pressure warning lamp").

Vector backend:
  - sentence-transformers (all-MiniLM-L6-v2) if installed  -> real semantic embeddings
  - otherwise TF-IDF + LSA (scikit-learn)                   -> no download needed
"""
from __future__ import annotations

import json
import math
import pickle
import re
from collections import Counter

import numpy as np

import config

STOP = set("""a an and are as at be by for from has have how i if in into is it its me my of on or
should so that the their then there these this to was what when where which who why will with you your
do does can could would tractor won don doesn isn didn t s""".split())

_TOKEN = re.compile(r"[a-z0-9]+(?:[.\-/][a-z0-9]+)*")


def stem(t: str) -> str:
    """Tiny suffix stripper: starting/started/starts -> start, lamps -> lamp. Leaves codes alone."""
    if not t.isalpha() or len(t) <= 4:
        return t
    for suf in ("ing", "ed", "es", "s"):
        if t.endswith(suf) and len(t) - len(suf) >= 4 and not t.endswith("ss"):
            return t[: -len(suf)]
    return t


def tokenize(text: str) -> list[str]:
    toks = []
    for t in _TOKEN.findall(text.lower()):
        if t in STOP:
            continue
        toks.append(stem(t))
    return toks


def expand_query(q: str) -> str:
    """Append manual vocabulary for owner phrasing (config.SYNONYMS)."""
    low = q.lower()
    extra = [v for k, v in config.SYNONYMS.items() if re.search(rf"\b{re.escape(k)}\b", low)]
    return f"{q} {' '.join(extra)}" if extra else q


def chunk_search_text(c: dict) -> str:
    # heading is repeated so section titles weigh more
    return f'{c["heading"]}. {c["heading"]}. {c["text"]}'


# ---------------------------------------------------------------- BM25

class BM25:
    def __init__(self, docs: list[list[str]], k1: float = 1.5, b: float = 0.75):
        self.k1, self.b = k1, b
        self.tf = [Counter(d) for d in docs]
        self.len = np.array([len(d) for d in docs], dtype=float)
        self.avg = float(self.len.mean()) if len(docs) else 0.0
        df = Counter(t for d in docs for t in set(d))
        n = len(docs)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}

    def scores(self, q: list[str]) -> np.ndarray:
        s = np.zeros(len(self.tf))
        for t in set(q):
            idf = self.idf.get(t)
            if idf is None:
                continue
            for i, tf in enumerate(self.tf):
                f = tf.get(t)
                if f:
                    s[i] += idf * f * (self.k1 + 1) / (f + self.k1 * (1 - self.b + self.b * self.len[i] / self.avg))
        return s


# ---------------------------------------------------------------- vectors

def _try_sentence_transformer():
    try:
        from sentence_transformers import SentenceTransformer
        return SentenceTransformer(config.EMBED_MODEL)
    except Exception:
        return None


class VectorIndex:
    def __init__(self, texts: list[str]):
        st = _try_sentence_transformer()
        if st is not None:
            self.kind = "sentence-transformers"
            self.matrix = st.encode(texts, normalize_embeddings=True, show_progress_bar=True)
            self._st = st
        else:
            from sklearn.decomposition import TruncatedSVD
            from sklearn.feature_extraction.text import TfidfVectorizer
            self.kind = "tfidf-lsa"
            self.vec = TfidfVectorizer(ngram_range=(1, 1), sublinear_tf=True, min_df=2, stop_words="english", dtype=np.float32)
            X = self.vec.fit_transform(texts)
            k = max(2, min(256, X.shape[0] - 1, X.shape[1] - 1))
            self.svd = TruncatedSVD(n_components=k, random_state=0)
            M = self.svd.fit_transform(X)
            self.matrix = M / (np.linalg.norm(M, axis=1, keepdims=True) + 1e-9)

    def encode(self, text: str) -> np.ndarray:
        if self.kind == "sentence-transformers":
            if not hasattr(self, "_st") or self._st is None:
                self._st = _try_sentence_transformer()
            return self._st.encode([text], normalize_embeddings=True)[0]
        v = self.svd.transform(self.vec.transform([text]))[0]
        return v / (np.linalg.norm(v) + 1e-9)

    def scores(self, text: str) -> np.ndarray:
        return self.matrix @ self.encode(text)

    def __getstate__(self):                 # don't pickle the torch model
        d = dict(self.__dict__)
        d.pop("_st", None)
        return d


# ---------------------------------------------------------------- build / load

def load_chunks() -> list[dict]:
    with open(config.CHUNKS_FILE, encoding="utf-8") as f:
        return [json.loads(l) for l in f if l.strip()]


def build_index():
    chunks = load_chunks()
    texts = [chunk_search_text(c) for c in chunks]
    index = {
        "chunks": chunks,
        "bm25": BM25([tokenize(t) for t in texts]),
        "vectors": VectorIndex(texts),
    }
    with open(config.INDEX_FILE, "wb") as f:
        pickle.dump(index, f)
    print(f"Index built: {len(chunks)} chunks, vector backend = {index['vectors'].kind}")
    return index


class Retriever:
    def __init__(self):
        if not config.INDEX_FILE.exists() and not config.CHUNKS_FILE.exists():
            raise SystemExit("No index found. Run:  python ingest.py")
        try:
            with open(config.INDEX_FILE, "rb") as f:
                idx = pickle.load(f)
        except Exception as e:             # missing, or built with another library version
            print(f"Rebuilding search index ({type(e).__name__})…")
            idx = build_index()
        self.chunks = idx["chunks"]
        self.bm25 = idx["bm25"]
        self.vectors = idx["vectors"]
        self.manual_ids = sorted({c["manual_id"] for c in self.chunks})

    def search(self, query: str, manual_id: str | None = None, k: int = config.TOP_K,
               rrf_k: int = 60) -> list[dict]:
        """Return top-k chunks (copies, with score fields) restricted to one manual if given."""
        mask = np.array([manual_id is None or c["manual_id"] == manual_id for c in self.chunks])
        if not mask.any():
            return []
        query = expand_query(query)
        bm = self.bm25.scores(tokenize(query))
        vs = self.vectors.scores(query)
        bm[~mask] = -np.inf
        vs[~mask] = -np.inf

        def ranks(s):
            order = np.argsort(-s)
            r = np.empty(len(s), dtype=int)
            r[order] = np.arange(len(s))
            return r

        rb, rv = ranks(bm), ranks(vs)
        fused = 1.0 / (rrf_k + rb) + 1.0 / (rrf_k + rv)
        fused[~mask] = -np.inf
        # a chunk with zero keyword overlap and weak vector match shouldn't win on rank alone
        out = []
        for i in np.argsort(-fused)[:k]:
            if not np.isfinite(fused[i]):
                break
            c = dict(self.chunks[i])
            c.update(score=float(fused[i]), bm25=float(bm[i]), vector=float(vs[i]))
            out.append(c)
        return out


if __name__ == "__main__":
    # import by module name so pickled classes resolve as retrieval.BM25, not __main__.BM25
    import retrieval
    retrieval.build_index()
