"""把建好的索引匯出成 Cloudflare 能匯入的檔案（第 10 章）。

產生在 <資料夾>/cloud/：
    data.sql        個案、段落、關鍵字索引（給 D1）
    vectors.ndjson  每段的向量（給 Vectorize）

用法：
    python -m nursing_rag.cloud_export                  # 預設 rag-data/
    python -m nursing_rag.cloud_export --data ~/我的索引
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

from .config import DATA_DIR
from .search import grams


def sql_str(v) -> str:
    if v is None:
        return "NULL"
    if isinstance(v, (int, float)):
        return str(v)
    return "'" + str(v).replace("'", "''") + "'"


def export(data_dir: Path) -> Path:
    docs = json.loads((data_dir / "docs.json").read_text())
    chunks = json.loads((data_dir / "chunks.json").read_text())
    vectors = np.load(data_dir / "vectors.npy").astype(np.float32)
    if len(vectors) != len(chunks):
        raise RuntimeError("vectors.npy 與 chunks.json 段數不符，請重建索引")
    out = data_dir / "cloud"
    out.mkdir(exist_ok=True)

    with (out / "data.sql").open("w", encoding="utf-8") as f:
        for d in docs:
            extra = {k: v for k, v in d.items() if k not in ("id", "title", "journal", "year", "url", "type")}
            f.write("INSERT INTO docs VALUES (" + ",".join(sql_str(x) for x in (
                d["id"], d["title"], d.get("journal", ""), d.get("year"), d.get("url", ""),
                d.get("type", "case"), json.dumps(extra, ensure_ascii=False))) + ");\n")
        for ci, c in enumerate(chunks):
            f.write("INSERT INTO chunks VALUES (" + ",".join(sql_str(x) for x in (
                ci, c["doc"], c["i"], c.get("section", ""), c["text"])) + ");\n")
            # 關鍵字索引存「切好的兩字詞」，查詢時用同一套切法，結果才會和本機版一樣
            f.write(f"INSERT INTO chunk_fts(rowid, grams) VALUES ({ci}, {sql_str(' '.join(grams(c['text'])))});\n")

    with (out / "vectors.ndjson").open("w") as f:
        for ci, (c, v) in enumerate(zip(chunks, vectors)):
            f.write(json.dumps({"id": str(ci), "values": [round(float(x), 5) for x in v],
                                "metadata": {"doc": c["doc"]}}) + "\n")
    print(f"{len(docs)} 篇、{len(chunks)} 段 → {out}")
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", type=Path, default=DATA_DIR)
    export(ap.parse_args().data.expanduser())
