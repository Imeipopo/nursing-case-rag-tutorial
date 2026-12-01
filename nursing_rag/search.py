"""搜尋相似個案：向量（懂意思）＋關鍵字 BM25（抓專有名詞），用 RRF 合併（第 4 章）。

用法：
    python -m nursing_rag.search "獨居長者中風後走路不穩怕跌倒"
"""

from __future__ import annotations

import argparse
import json
import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

import numpy as np

from .config import DATA_DIR, KEYWORD_WEIGHT, QUERY_INSTRUCT
from .embedding import embed
from .text import fix_compat

RRF_K = 60


def grams(text: str) -> list[str]:
    """中文切成相鄰兩字（bigram），英數保留整個詞。"""
    t = fix_compat(text).lower()
    zh = re.findall(r"[一-鿿]", t)
    return [a + b for a, b in zip(zh, zh[1:])] + re.findall(r"[a-z0-9]{2,}", t)


@dataclass
class Hit:
    doc_id: int
    title: str
    journal: str
    year: int | None
    url: str
    type: str
    score: float
    snippet: str

    def __str__(self) -> str:
        tag = "［實證文章］" if self.type == "ebn" else ""
        src = "｜".join(str(x) for x in (self.journal, self.year) if x)
        return f"{tag}{self.title}（{src}）{self.url}\n    …{self.snippet[:120]}…"


def build_bm25(chunks: list[dict]) -> dict[str, np.ndarray]:
    """建倒排索引：每個兩字詞出現在哪些段、出現幾次。"""
    toks = [grams(c["text"]) for c in chunks]
    post = defaultdict(list)
    for ci, t in enumerate(toks):
        for g, f in Counter(t).items():
            post[g].append((ci, f))
    vocab = sorted(post)
    offsets = np.zeros(len(vocab) + 1, dtype=np.int64)
    np.cumsum([len(post[g]) for g in vocab], out=offsets[1:])
    flat = [x for g in vocab for x in post[g]]
    # 詞表存成一整串 UTF-8（numpy 的字串陣列會照最長的詞補滿，檔案會大 50 倍）
    return {"vocab": np.frombuffer("\n".join(vocab).encode(), dtype=np.uint8), "offsets": offsets,
            "ids": np.array([x[0] for x in flat], dtype=np.int32),
            "fs": np.array([min(x[1], 255) for x in flat], dtype=np.uint8),
            "lens": np.array([len(t) for t in toks], dtype=np.float32)}


def load_bm25(data_dir: Path, chunks: list[dict]) -> dict[str, np.ndarray]:
    """關鍵字索引每次重建很慢（1,380 篇約 11 秒），所以存成 bm25.npz（第 4 章）。
    chunks.json 比它新、或段數不符，就自動重建。"""
    path = data_dir / "bm25.npz"
    if path.exists() and path.stat().st_mtime >= (data_dir / "chunks.json").stat().st_mtime:
        data = dict(np.load(path))
        if len(data["lens"]) == len(chunks):
            return data
    data = build_bm25(chunks)
    np.savez(path, **data)
    return data


class Index:
    def __init__(self, data_dir: Path = DATA_DIR):
        self.data_dir = data_dir
        self.docs = {d["id"]: d for d in json.loads((data_dir / "docs.json").read_text())}
        self.chunks = json.loads((data_dir / "chunks.json").read_text())
        self.vectors = np.load(data_dir / "vectors.npy").astype(np.float32)
        if len(self.vectors) != len(self.chunks):
            raise RuntimeError("vectors.npy 與 chunks.json 段數不符，請重跑 python -m nursing_rag.index")
        self.chunk_doc = np.array([c["doc"] for c in self.chunks])
        self.doc_ids, self.inv = np.unique(self.chunk_doc, return_inverse=True)

    @cached_property
    def _bm25(self):
        d = load_bm25(self.data_dir, self.chunks)
        where = {g: i for i, g in enumerate(d["vocab"].tobytes().decode().split("\n"))}
        return d, where, 1.2 * (.25 + .75 * d["lens"] / d["lens"].mean())

    def keyword_scores(self, query: str) -> np.ndarray:
        d, where, norm = self._bm25
        n = len(self.chunks)
        out = np.zeros(n, dtype=np.float32)
        for g in set(grams(query)):
            if g in where:
                a, b = d["offsets"][where[g]], d["offsets"][where[g] + 1]
                ids, fs = d["ids"][a:b], d["fs"][a:b].astype(np.float32)
                idf = math.log(1 + (n - len(ids) + .5) / (len(ids) + .5))
                out[ids] += idf * fs * 2.2 / (fs + norm[ids])
        return out

    def vector_scores(self, query: str) -> np.ndarray:
        return self.vectors @ embed([QUERY_INSTRUCT + query])[0]

    def best_per_doc(self, chunk_scores: np.ndarray) -> np.ndarray:
        """每篇取最高分的那一段當作整篇的分數。"""
        best = np.full(len(self.doc_ids), -np.inf, dtype=np.float32)
        np.maximum.at(best, self.inv, chunk_scores)
        return best

    def search(self, query: str, top: int = 10, types: set[str] | None = None) -> list[Hit]:
        vs = self.vector_scores(query)
        rankings = [(1.0, np.argsort(-self.best_per_doc(vs))),
                    (KEYWORD_WEIGHT, np.argsort(-self.best_per_doc(self.keyword_scores(query))))]
        fused = defaultdict(float)
        for weight, order in rankings:
            for pos, i in enumerate(order):
                fused[int(self.doc_ids[i])] += weight / (RRF_K + pos + 1)
        hits = []
        for d in sorted(fused, key=lambda k: fused[k], reverse=True):
            doc = self.docs[d]
            if types and doc["type"] not in types:
                continue
            ci = int(np.argmax(np.where(self.chunk_doc == d, vs, -np.inf)))
            hits.append(Hit(d, doc["title"], doc["journal"], doc["year"], doc["url"], doc["type"],
                            fused[d], self.chunks[ci]["text"]))
            if len(hits) == top:
                break
        return hits


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("query")
    ap.add_argument("--top", type=int, default=5)
    a = ap.parse_args()
    for n, h in enumerate(Index().search(a.query, a.top), 1):
        print(f"{n}. {h}")
