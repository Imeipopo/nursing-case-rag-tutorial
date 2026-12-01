"""把 PDF／Word／純文字讀成乾淨的文字（第 2 章的三個坑都在這裡處理）。"""

from __future__ import annotations

import re
import shutil
import subprocess
import unicodedata
from pathlib import Path

_COMPAT = re.compile(r"[⺀-⿟豈-﫿]")
_REFS_HEADING = re.compile(r"\n\s*參\s*考\s*(文\s*獻|資\s*料)\s*\n")


def fix_compat(text: str) -> str:
    """坑 2：PDF 常把字存成「相容漢字／部首」（如 U+F98C「歷」），
    長得一模一樣但編碼不同，關鍵字會比對不到。換回標準漢字。"""
    return _COMPAT.sub(lambda m: unicodedata.normalize("NFKC", m.group()), text)


def pdf_to_text(pdf: Path) -> str:
    """坑 1：雙欄排版要用 -raw，否則左右兩欄會一行一行交錯混在一起。"""
    if not shutil.which("pdftotext"):
        raise RuntimeError("找不到 pdftotext。Mac 請先執行：brew install poppler（見第 0 章）")
    t = subprocess.run(["pdftotext", "-raw", "-enc", "UTF-8", str(pdf), "-"],
                       capture_output=True, text=True, check=True).stdout
    pages = t.split("\f")
    # 坑 3：資料庫下載的 PDF 第一頁常是制式封面，每篇都一樣，會被誤判成互相抄襲
    if pages and ("DOI使用資訊" in pages[0] or "作者/Author" in pages[0]):
        t = "\f".join(pages[1:])
    return t


def read_any(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        t = pdf_to_text(path)
    elif suffix == ".docx":
        import docx
        d = docx.Document(str(path))
        t = "\n".join([p.text for p in d.paragraphs] +
                      [c.text for tb in d.tables for row in tb.rows for c in row.cells])
    else:
        t = path.read_text(encoding="utf-8")
    return fix_compat(t)


def split_body_refs(text: str) -> tuple[str, str]:
    """回傳（正文, 參考文獻段）。正文的換行與多餘空白會整理掉。"""
    refs = ""
    m = _REFS_HEADING.search(text)
    if m and m.start() > len(text) * 0.4:
        text, refs = text[:m.start()], text[m.end():]
    text = re.sub(r"[ \t　]+", " ", text)
    text = re.sub(r"(?<=[一-鿿，。、；：])\n(?=[一-鿿])", "", text)
    return re.sub(r"\n{2,}", "\n", text).strip(), refs.strip()


def chunk(text: str, size: int, overlap: int) -> list[str]:
    return [p for p in (text[i:i + size] for i in range(0, len(text), size - overlap)) if len(p) >= 80]
