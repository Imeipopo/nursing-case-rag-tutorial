"""自己出考題，量搜尋準不準（第 5 章）。

考題檔是 TSV（Tab 分隔）：每行「正解檔名<Tab>問題」。
例：case03_dm_foot.txt	糖尿病人腳上的傷口一直不好，可能要截肢

用法：
    python -m nursing_rag.evaluate examples/queries.tsv
    python -m nursing_rag.evaluate examples/queries.tsv --no-rewrite --no-rerank   # 比較有沒有第 9 章的兩步
"""

from __future__ import annotations

import argparse
from pathlib import Path

from .config import RERANK_MODEL, REWRITE_MODEL
from .search import Index


def evaluate(queries: Path, idx: Index | None = None,
             rewrite: str | None = REWRITE_MODEL, rerank_model: str | None = RERANK_MODEL) -> dict:
    idx = idx or Index()
    by_file = {d["file"]: d["id"] for d in idx.docs.values()}
    hit1 = hit5 = n = 0
    misses = []
    for line in queries.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        file, q = line.split("\t", 1)
        if file not in by_file:
            raise RuntimeError(f"考題的正解 {file} 不在索引裡")
        ids = [h.doc_id for h in idx.search(q, 5, rewrite=rewrite, rerank_model=rerank_model)]
        n += 1
        hit1 += ids[0] == by_file[file]
        hit5 += by_file[file] in ids
        if ids[0] != by_file[file]:
            misses.append((q, idx.docs[by_file[file]]["title"], idx.docs[ids[0]]["title"]))
    return {"n": n, "hit1": hit1 / n, "hit5": hit5 / n, "misses": misses}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("queries", type=Path)
    ap.add_argument("--no-rewrite", action="store_true")
    ap.add_argument("--no-rerank", action="store_true")
    a = ap.parse_args()
    r = evaluate(a.queries, rewrite=None if a.no_rewrite else REWRITE_MODEL,
                 rerank_model=None if a.no_rerank else RERANK_MODEL)
    print(f"{r['n']} 題：第 1 名就對 {r['hit1']:.0%}、前 5 名內 {r['hit5']:.0%}")
    for q, want, got in r["misses"]:
        print(f"  沒排第一：「{q}」\n    正解：{want}\n    第 1 名：{got}")
