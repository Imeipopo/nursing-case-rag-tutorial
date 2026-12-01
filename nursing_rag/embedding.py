"""呼叫 OpenRouter 把文字變成向量（第 3 章）。"""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import requests

from .config import EMBED_DIM, EMBED_MODEL, OPENROUTER_URL, api_key


def embed(texts: list[str], batch_size: int = 64, workers: int = 6) -> np.ndarray:
    """回傳截成 EMBED_DIM 維、長度為 1 的向量（之後用內積就是 cosine 相似度）。"""
    key = api_key()

    def batch(part: list[str]) -> list[list[float]]:
        last = None
        for attempt in range(6):
            try:
                r = requests.post(f"{OPENROUTER_URL}/embeddings", timeout=180,
                                  headers={"Authorization": f"Bearer {key}"},
                                  json={"model": EMBED_MODEL, "input": part})
                if r.status_code == 402:
                    raise RuntimeError("OpenRouter 帳戶餘額不足（402），請先儲值")
                d = r.json()
                if r.ok and "data" in d:
                    return [x["embedding"] for x in sorted(d["data"], key=lambda x: x["index"])]
                last = d
            except (requests.RequestException, ValueError) as e:
                last = e
            time.sleep(5 * (attempt + 1))
        raise RuntimeError(f"embedding 失敗：{last}")

    parts = [texts[i:i + batch_size] for i in range(0, len(texts), batch_size)]
    with ThreadPoolExecutor(workers) as ex:
        rows = [e for p in ex.map(batch, parts) for e in p]
    v = np.asarray(rows, dtype=np.float32)[:, :EMBED_DIM]
    return v / np.linalg.norm(v, axis=1, keepdims=True)
