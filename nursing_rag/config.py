"""設定：金鑰、資料夾、模型。全部可以用環境變數改。"""

from __future__ import annotations

import os
from pathlib import Path

DATA_DIR = Path(os.environ.get("NURSING_RAG_DIR", "rag-data"))

EMBED_MODEL = os.environ.get("NURSING_RAG_EMBED_MODEL", "qwen/qwen3-embedding-8b")
EMBED_DIM = 1024            # Qwen3-Embedding 支援截短，實測 1024 維和 4096 維品質相同
CHAT_MODEL = os.environ.get("NURSING_RAG_CHAT_MODEL", "anthropic/claude-opus-5.5")

CHUNK, OVERLAP = 500, 100   # 每段 500 字，前後重疊 100 字
KEYWORD_WEIGHT = 0.3        # 混合搜尋時關鍵字的權重（第 4 章）
QUERY_INSTRUCT = "Instruct: 根據護理相關問題，從護理個案報告中找出相關段落\nQuery: "

# 第 9 章：搜尋時先請小模型把口語問句改寫成專業用語，再用 reranker 把前 20 篇重新排序。
# 設成空字串就關掉，例如 export NURSING_RAG_RERANK_MODEL=""
REWRITE_MODEL = os.environ.get("NURSING_RAG_REWRITE_MODEL", "anthropic/claude-haiku-5.5")
RERANK_MODEL = os.environ.get("NURSING_RAG_RERANK_MODEL", "voyageai/rerank-3")
RERANK_POOL = 20

OPENROUTER_URL = "https://openrouter.ai/api/v1"


def api_key() -> str:
    key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if not key:
        raise RuntimeError("找不到 OPENROUTER_API_KEY。請先設定：export OPENROUTER_API_KEY=sk-or-...（見第 0 章）")
    return key
