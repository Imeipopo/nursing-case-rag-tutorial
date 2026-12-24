"""搜尋相似個案：向量（懂意思）＋關鍵字 BM25（抓專有名詞），用 RRF 合併（第 4 章）。
預設還會先改寫問題、最後用 reranker 精排前 20 篇（第 9 章）。

用法：
    python -m nursing_rag.search "獨居長者中風後走路不穩怕跌倒"
    python -m nursing_rag.search "獨居長者中風後走路不穩怕跌倒" --no-rewrite --no-rerank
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
import requests

from .config import (DATA_DIR, KEYWORD_WEIGHT, OPENROUTER_URL, QUERY_INSTRUCT, RERANK_MODEL, RERANK_POOL,
                     REWRITE_MODEL, api_key)
from .embedding import embed
from .text import fix_compat

RRF_K = 60
REWRITE_PROMPT = ("把下面這句搜尋問句，改寫成台灣護理個案報告會用的專業用語"
                  "（疾病名稱、護理診斷、照護措施），只輸出改寫後的一句話，"
                  "不要加入原句沒有的病情或情境。\n\n問句：")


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
    section: str = ""

    def __str__(self) -> str:
        tag = "［實證文章］" if self.type == "ebn" else ""
        src = "｜".join(str(x) for x in (self.journal, self.year) if x)
        sec = f"［{self.section}］" if self.section else ""
        return f"{tag}{self.title}（{src}）{self.url}\n    {sec}…{self.snippet[:120]}…"


def _post(path: str, payload: dict) -> dict:
    r = requests.post(f"{OPENROUTER_URL}/{path}", timeout=60,
                      headers={"Authorization": f"Bearer {api_key()}"}, json=payload)
    if r.status_code == 402:
        raise RuntimeError("OpenRouter 帳戶餘額不足（402），請先儲值")
    if not r.ok:
        raise RuntimeError(f"OpenRouter {path} 失敗（{r.status_code}）：{r.text[:300]}")
    return r.json()


def rewrite_query(query: str, model: str = REWRITE_MODEL) -> str:
    """口語問句改寫成個案報告用語（例：走路不穩怕摔 → 高危險性跌倒）。回傳改寫後那一句。
    reasoning 要關掉：Haiku 預設會先「想」，把 max_tokens 用光後回傳空白。"""
    d = _post("chat/completions", {
        "model": model, "temperature": 0, "max_tokens": 600, "reasoning": {"enabled": False},
        "messages": [{"role": "user", "content": REWRITE_PROMPT + query}]})
    msg = d["choices"][0]["message"]
    if not (msg.get("content") or "").strip():
        raise RuntimeError(f"改寫問題的模型沒有回內容（可用 --no-rewrite 先跳過）：{msg}")
    return msg["content"].strip()


def rerank(query: str, texts: list[str], model: str = RERANK_MODEL) -> list[int]:
    """把候選文字交給 reranker 重新排序，回傳新的順序（候選的編號）。"""
    d = _post("rerank", {"model": model, "query": query, "documents": texts})
    return [x["index"] for x in sorted(d["results"], key=lambda x: -x.get("relevance_score", 0))]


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

    def best_chunk(self, doc_id: int, chunk_scores: np.ndarray) -> int:
        return int(np.argmax(np.where(self.chunk_doc == doc_id, chunk_scores, -np.inf)))

    def best_per_doc(self, chunk_scores: np.ndarray) -> np.ndarray:
        """每篇取最高分的那一段當作整篇的分數。"""
        best = np.full(len(self.doc_ids), -np.inf, dtype=np.float32)
        np.maximum.at(best, self.inv, chunk_scores)
        return best

    def search(self, query: str, top: int = 10, types: set[str] | None = None,
               rewrite: str | None = REWRITE_MODEL, rerank_model: str | None = RERANK_MODEL,
               pool: int = RERANK_POOL) -> list[Hit]:
        """rewrite／rerank_model 給 None 或空字串就不做那一步（第 9 章）。"""
        query = query.strip()
        if not query:
            raise ValueError("請先輸入搜尋內容")
        if top <= 0 or not len(self.chunks):
            return []
        if types and not any(doc["type"] in types for doc in self.docs.values()):
            return []
        if rerank_model and pool <= 0:
            raise ValueError("reranker 的候選數 pool 必須大於 0")
        if rewrite:
            query = query + "\n" + rewrite_query(query, rewrite)   # 原句也留著，改寫跑偏時還有原句撐著
        vs = self.vector_scores(query)
        ks = self.keyword_scores(query)
        rankings = [(1.0, np.argsort(-self.best_per_doc(vs))),
                    (KEYWORD_WEIGHT, np.argsort(-self.best_per_doc(ks)))]
        fused = defaultdict(float)
        for weight, order in rankings:
            for pos, i in enumerate(order):
                fused[int(self.doc_ids[i])] += weight / (RRF_K + pos + 1)
        ranked = [d for d in sorted(fused, key=lambda k: fused[k], reverse=True)
                  if not types or self.docs[d]["type"] in types]
        if ranked and rerank_model:
            # 給 reranker 看的：題目＋向量最像的一段＋關鍵字最像的一段（兩段不同時）
            cands, texts = ranked[:pool], []
            for d in cands:
                vc, kc = self.best_chunk(d, vs), self.best_chunk(d, ks)
                parts = [f"題目：{self.docs[d]['title']}", self.chunks[vc]["text"]]
                if kc != vc:
                    parts.append(self.chunks[kc]["text"])
                texts.append("\n".join(parts))
            ranked = [cands[i] for i in rerank(query, texts, rerank_model)] + ranked[pool:]
        hits = []
        for d in ranked[:top]:
            doc = self.docs[d]
            c = self.chunks[self.best_chunk(d, vs)]
            hits.append(Hit(d, doc["title"], doc["journal"], doc["year"], doc["url"], doc["type"],
                            fused[d], c["text"], c.get("section", "")))
        return hits


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("query")
    ap.add_argument("--top", type=int, default=5)
    ap.add_argument("--no-rewrite", action="store_true", help="不改寫問題（少約 1.5 秒）")
    ap.add_argument("--no-rerank", action="store_true", help="不精排（少約 1 秒）")
    a = ap.parse_args()
    query = a.query.strip()
    if not query:
        ap.error("請先輸入搜尋內容")
    if a.top <= 0:
        ap.error("--top 必須大於 0")
    idx = Index()
    if idx.chunks and REWRITE_MODEL and not a.no_rewrite:
        better = rewrite_query(query)
        print(f"改寫成：{better}\n（模型有時會加油添醋，例如多出原句沒有的分期；覺得跑偏就加 --no-rewrite）\n")
        query += "\n" + better
    hits = idx.search(query, a.top, rewrite=None, rerank_model=None if a.no_rerank else RERANK_MODEL)
    for n, h in enumerate(hits, 1):
        print(f"{n}. {h}")
