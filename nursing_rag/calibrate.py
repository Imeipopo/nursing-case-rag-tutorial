"""幫你自己的資料庫量「題材相近度」門檻（第 8 章）。

做法：拿每篇已刊登個案的開頭（通常是摘要）去搜尋，記下
  1. 和「自己那篇」的相似度
  2. 和「最像的別篇」的相似度
兩者分得越開，門檻越好定。資料太少（少於 30 篇）量出來沒有參考價值。

用法：
    python -m nursing_rag.calibrate --sample 100
"""

from __future__ import annotations

import argparse
import random

import numpy as np

from .config import QUERY_INSTRUCT
from .embedding import embed
from .search import Index


def calibrate(sample: int = 100, seed: int = 0) -> dict:
    idx = Index()
    ids = [int(d) for d in idx.doc_ids]
    if len(ids) < 30:
        raise RuntimeError(f"只有 {len(ids)} 篇，至少要 30 篇才量得出有意義的門檻")
    random.seed(seed)
    pick = random.sample(ids, min(sample, len(ids)))
    vecs = embed([QUERY_INSTRUCT + idx.docs[i]["head"] for i in pick])
    selfs, others = [], []
    pos = {int(d): k for k, d in enumerate(idx.doc_ids)}
    for i, v in zip(pick, vecs):
        best = idx.best_per_doc(idx.vectors @ v)
        selfs.append(best[pos[i]])
        best[pos[i]] = -1
        others.append(best.max())
    s, o = np.array(selfs), np.array(others)
    return {
        "self_p10": float(np.percentile(s, 10)), "self_median": float(np.median(s)),
        "other_median": float(np.median(o)), "other_p75": float(np.percentile(o, 75)),
        "other_p95": float(np.percentile(o, 95)),
    }


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--sample", type=int, default=100)
    r = calibrate(ap.parse_args().sample)
    print(f"和自己那篇：10% 分位 {r['self_p10']:.3f}、中位 {r['self_median']:.3f}")
    print(f"和最像的別篇：中位 {r['other_median']:.3f}、75% 分位 {r['other_p75']:.3f}、95% 分位 {r['other_p95']:.3f}")
    print(f"建議：TOO_CLOSE ≈ {max(r['self_p10'], r['other_p95']):.3f}、CLOSE ≈ {r['other_p75']:.3f}（填進 checks.py）")
