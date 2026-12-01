"""把一個資料夾的個案報告（PDF／Word／純文字）建成 RAG 索引（第 2、3 章）。

資料夾裡可以放一個 metadata.csv（欄位：file,title,journal,year,url,type），
沒有的話，題目取檔案第一行，其他欄位留空。type 填 ebn 代表實證文章，歸納寫法時會排除。

用法：
    python -m nursing_rag.index examples/cases
    python -m nursing_rag.index ~/我的PDF --no-embed      # 只抽文字切段，先檢查
"""

from __future__ import annotations

import argparse
import csv
import json
import time
from pathlib import Path

import numpy as np

from .config import CHUNK, DATA_DIR, OVERLAP
from .embedding import embed
from .text import chunk, read_any, split_body_refs

SUFFIXES = {".pdf", ".txt", ".md", ".docx"}


def load_metadata(folder: Path) -> dict[str, dict]:
    path = folder / "metadata.csv"
    if not path.exists():
        return {}
    with path.open(encoding="utf-8-sig") as f:
        return {row["file"]: row for row in csv.DictReader(f)}


def build(folder: Path, out: Path = DATA_DIR, do_embed: bool = True) -> None:
    meta = load_metadata(folder)
    files = sorted(p for p in folder.iterdir() if p.suffix.lower() in SUFFIXES)
    if not files:
        raise RuntimeError(f"{folder} 裡沒有 PDF／Word／txt 檔")

    docs, chunks = [], []
    for doc_id, path in enumerate(files):
        body, refs = split_body_refs(read_any(path))
        if len(body) < 300:
            print(f"略過（抽不到文字，可能是掃描檔）：{path.name}")
            continue
        m = meta.get(path.name, {})
        first_line = next((ln.strip() for ln in body.splitlines() if ln.strip()), path.stem)
        docs.append({
            "id": doc_id, "file": path.name,
            "title": m.get("title") or first_line[:60],
            "journal": m.get("journal", ""), "year": int(m["year"]) if m.get("year") else None,
            "url": m.get("url", ""), "type": m.get("type", "case"),
            "head": body[:800],          # 開頭（通常含摘要），歸納寫法時會用到
            "refs": refs,
        })
        for i, piece in enumerate(chunk(body, CHUNK, OVERLAP)):
            chunks.append({"doc": doc_id, "i": i, "text": piece})

    out.mkdir(parents=True, exist_ok=True)
    (out / "docs.json").write_text(json.dumps(docs, ensure_ascii=False))
    (out / "chunks.json").write_text(json.dumps(chunks, ensure_ascii=False))
    print(f"{len(docs)} 篇、{len(chunks)} 段 → {out}")

    if do_embed:
        t0 = time.time()
        vec = embed([c["text"] for c in chunks])
        np.save(out / "vectors.npy", vec.astype(np.float16))
        print(f"向量完成 {vec.shape}，{time.time() - t0:.0f} 秒")

    from .search import load_bm25
    load_bm25(out, chunks)
    print("關鍵字索引已存成 bm25.npz")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("folder", type=Path)
    ap.add_argument("--out", type=Path, default=DATA_DIR)
    ap.add_argument("--no-embed", action="store_true")
    a = ap.parse_args()
    build(a.folder, a.out, not a.no_embed)
