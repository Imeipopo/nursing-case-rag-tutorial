"""自己出考題，量搜尋準不準（第 5 章）。

考題檔是 TSV（Tab 分隔）：每行「正解檔名<Tab>問題」。
例：case03_dm_foot.txt	糖尿病人腳上的傷口一直不好，可能要截肢

用法：
    python -m nursing_rag.evaluate examples/queries.tsv
    python -m nursing_rag.evaluate examples/queries.tsv --no-rewrite --no-rerank   # 比較有沒有第 9 章的兩步
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .config import RERANK_MODEL, REWRITE_MODEL
from .search import Index


def evaluate(queries: Path, idx: Index | None = None,
             rewrite: str | None = REWRITE_MODEL, rerank_model: str | None = RERANK_MODEL) -> dict:
    cases = []
    for line_number, line in enumerate(queries.read_text(encoding="utf-8-sig").splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        parts = line.split("\t", 1)
        if len(parts) != 2 or not all(part.strip() for part in parts):
            raise ValueError(f"考題第 {line_number} 行格式錯誤，請填「檔名<Tab>問題」")
        cases.append(tuple(part.strip() for part in parts))
    if not cases:
        raise ValueError("考題檔沒有有效題目，請至少加入一行「檔名<Tab>問題」")
    idx = idx if idx is not None else Index()
    by_file = {d["file"]: d["id"] for d in idx.docs.values()}
    for file, _ in cases:
        if file not in by_file:
            raise ValueError(f"考題的正解 {file} 不在索引裡")
    hit1 = hit5 = n = empty_results = 0
    reciprocal_rank = 0.0
    misses = []
    for file, q in cases:
        ids = [h.doc_id for h in idx.search(q, 5, rewrite=rewrite, rerank_model=rerank_model)]
        if any(doc_id not in idx.docs for doc_id in ids):
            raise RuntimeError("搜尋回傳索引中不存在的文件，請檢查索引是否一致")
        n += 1
        first = ids[0] if ids else None
        empty_results += not ids
        hit1 += first == by_file[file]
        hit5 += by_file[file] in ids
        if by_file[file] in ids:
            reciprocal_rank += 1 / (ids.index(by_file[file]) + 1)
        if first != by_file[file]:
            found = idx.docs[first]["title"] if first is not None else "沒有搜尋結果"
            misses.append((q, idx.docs[by_file[file]]["title"], found))
    return {"n": n, "hit1": hit1 / n, "hit5": hit5 / n,
            "mrr": reciprocal_rank / n, "empty_results": empty_results, "misses": misses}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("queries", type=Path)
    ap.add_argument("--no-rewrite", action="store_true")
    ap.add_argument("--no-rerank", action="store_true")
    ap.add_argument("--json", action="store_true", help="輸出 JSON，方便保存前後比較")
    a = ap.parse_args()
    try:
        r = evaluate(a.queries, rewrite=None if a.no_rewrite else REWRITE_MODEL,
                     rerank_model=None if a.no_rerank else RERANK_MODEL)
    except (ValueError, RuntimeError, OSError) as exc:
        ap.error(str(exc))
    if a.json:
        print(json.dumps(r, ensure_ascii=False, indent=2))
    else:
        print(f"{r['n']} 題：第 1 名就對 {r['hit1']:.0%}、前 5 名內 {r['hit5']:.0%}、MRR {r['mrr']:.3f}")
        print(f"沒有結果：{r['empty_results']} 題")
        for q, want, got in r["misses"]:
            print(f"  沒排第一：「{q}」\n    正解：{want}\n    第 1 名：{got}")
