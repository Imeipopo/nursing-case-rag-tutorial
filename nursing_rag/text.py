"""把 PDF／Word／純文字讀成乾淨的文字（第 2 章的三個坑都在這裡處理）。"""

from __future__ import annotations

import importlib.util
import re
import shutil
import subprocess
import tempfile
import unicodedata
from pathlib import Path

_COMPAT = re.compile(r"[⺀-⿟豈-﫿]")
# 「參考文獻／參考資料」標題：前面可能有 PDF 的符號字（U+F0xx 私用區、•■ 等），後面可能直接換頁（\f）
_REF_HEAD = re.compile(r"\n[\s-•■◆●▲]*參\s*考\s*(?:文\s*獻|資\s*料)\s*[\n\f]")
# 一行「看起來像一筆文獻的開頭」：中文作者（年份）或 英文 Smith, J.
_REF_START = re.compile(r"^[一-鿿][一-鿿、，,．・·\s]{0,40}[（(]\s*(?:19|20)\d{2}[a-z]?\s*[）)]"
                        r"|^[A-Z][A-Za-z'’\-]+,\s*[A-Z]\.")

# 段落標題 → 統一的節名（第 9 章：每段標上出自哪一節）
SECTION_NAMES = {
    "摘要": "摘要", "前言": "前言", "緒論": "前言",
    "文獻查證": "文獻查證", "文獻探討": "文獻查證",
    "護理評估": "護理評估", "個案簡介": "護理評估", "個案介紹": "護理評估", "個案資料": "護理評估",
    "問題確立": "問題確立", "護理計畫": "護理措施", "護理措施": "護理措施", "護理過程": "護理措施",
    "結果評值": "結果評值", "討論與結論": "討論與結論", "結論與討論": "討論與結論",
    "討論": "討論與結論", "結論": "討論與結論", "結語": "討論與結論",
}
# 標題要「自己獨占一行」，前面可以有編號（壹、一、1. 等）；字和字之間可能有空白（「前　言」）
_SECTION_LINE = re.compile(
    r"^[ \t-•■◆●▲壹貳參肆伍陸柒捌一二三四五六七八九十、.．\dIVX]*[ \t]*("
    + "|".join(r"\s*".join(n) for n in sorted(SECTION_NAMES, key=len, reverse=True)) + r")[ \t]*$", re.M)
SECTION_MARK = re.compile(r"\n?【(" + "|".join(sorted(set(SECTION_NAMES.values()))) + r")】\n?")


def fix_compat(text: str) -> str:
    """坑 2：PDF 常把字存成「相容漢字／部首」（如 U+F98C「歷」），
    長得一模一樣但編碼不同，關鍵字會比對不到。換回標準漢字。"""
    return _COMPAT.sub(lambda m: unicodedata.normalize("NFKC", m.group()), text)


def needs_ocr(raw: str) -> bool:
    """第 1 頁以後的中英文字不到 500 個 → 大概是掃描檔（第 1 頁常是資料庫封面，有文字層）。"""
    pages = raw.split("\f")
    if len(pages) > 1 and not pages[-1].strip():
        pages = pages[:-1]                   # pdftotext 在最後一頁後面也會放一個換頁字元
    rest = pages[1:] if len(pages) > 1 else pages
    return len(re.findall(r"[一-鿿A-Za-z]", "\f".join(rest))) < 500


def has_ocr() -> bool:
    return importlib.util.find_spec("ocrmac") is not None


def ocr_pdf(pdf: Path) -> str:
    """用 macOS 內建的 Vision 辨識掃描檔（需要 pip install ocrmac，只能在 Mac 跑）。
    每頁先用 pdftoppm 轉成 200 dpi 圖片；頁與頁之間用換頁字元，格式和 pdftotext 一樣。"""
    from ocrmac import ocrmac
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(["pdftoppm", "-r", "200", "-png", str(pdf), f"{tmp}/p"], check=True, capture_output=True)
        pages = []
        for png in sorted(Path(tmp).glob("p*.png")):
            res = ocrmac.OCR(str(png), language_preference=["zh-Hant", "en-US"],
                             recognition_level="accurate").recognize()
            pages.append("\n".join(r[0] for r in res))
    return "\f".join(pages)


def pdf_to_text(pdf: Path, ocr_dir: Path | None = None) -> str:
    """坑 1：雙欄排版要用 -raw，否則左右兩欄會一行一行交錯混在一起。
    掃描檔（沒有文字層）在有裝 ocrmac 時改用 OCR，結果存在 ocr_dir，下次直接讀。"""
    if not shutil.which("pdftotext"):
        raise RuntimeError("找不到 pdftotext。Mac 請先執行：brew install poppler（見第 0 章）")
    t = subprocess.run(["pdftotext", "-raw", "-enc", "UTF-8", str(pdf), "-"],
                       capture_output=True, text=True, check=True).stdout
    if needs_ocr(t) and has_ocr():
        cache = ocr_dir / f"{pdf.stem}.txt" if ocr_dir else None
        if cache and cache.exists():
            t = cache.read_text(encoding="utf-8")
        else:
            print(f"OCR 辨識中（掃描檔，每頁約幾秒）：{pdf.name}")
            t = ocr_pdf(pdf)
            if cache:
                cache.parent.mkdir(parents=True, exist_ok=True)
                cache.write_text(t, encoding="utf-8")
    pages = t.split("\f")
    # 坑 3：資料庫下載的 PDF 第一頁常是制式封面，每篇都一樣，會被誤判成互相抄襲
    if pages and ("DOI使用資訊" in pages[0] or "作者/Author" in pages[0]):
        t = "\f".join(pages[1:])
    return t


def read_any(path: Path, ocr_dir: Path | None = None) -> str:
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        t = pdf_to_text(path, ocr_dir)
    elif suffix == ".docx":
        import docx
        d = docx.Document(str(path))
        t = "\n".join([p.text for p in d.paragraphs] +
                      [c.text for tb in d.tables for row in tb.rows for c in row.cells])
    else:
        t = path.read_text(encoding="utf-8")
    return fix_compat(t)


def _refs_start_before_heading(text: str, head: re.Match) -> int | None:
    """有些期刊用 -raw 轉出來，「參考資料」標題被排在該頁最後：同一頁標題前面那一串其實已經是文獻。
    回傳文獻真正開始的位置；看起來不是這種排版就回傳 None。"""
    page_start = text.rfind("\f", 0, head.start()) + 1
    lines = text[page_start:head.start()].split("\n")
    starts = [i for i, ln in enumerate(lines) if _REF_START.match(ln.strip())
              # 機構當作者：名稱自成一行，下一行才是（年份）
              or (re.fullmatch(r"[一-鿿、]{2,30}", ln.strip()) and i + 1 < len(lines)
                  and re.match(r"[（(]\s*(?:19|20)\d{2}", lines[i + 1].strip()))]
    if len(starts) < 2:
        return None
    return page_start + sum(len(ln) + 1 for ln in lines[:starts[0]])


def _mark_section(m: re.Match) -> str:
    name = SECTION_NAMES[re.sub(r"\s", "", m.group(1))]
    return f"\n【{name}】\n"


def split_body_refs(text: str) -> tuple[str, str]:
    """回傳（正文, 參考文獻段）。正文的換行與多餘空白會整理掉；
    獨占一行的段落標題換成【前言】這種記號，給 chunk_sections 標節名用。"""
    refs = ""
    heads = [m for m in _REF_HEAD.finditer(text) if m.start() > len(text) * 0.4]
    if heads:
        m = heads[0]
        cut, refs = m.start(), text[m.end():]
        if m.group(0).endswith("\f"):
            start = _refs_start_before_heading(text, m)
            if start is not None:
                cut, refs = start, text[start:m.start()] + "\n" + refs
        text = text[:cut]
    # 標題要在「把斷行接回去」之前認出來，接完之後標題就黏進下一句了
    text = _SECTION_LINE.sub(_mark_section, text)
    text = re.sub(r"[ \t　]+", " ", text)
    text = re.sub(r"(?<=[一-鿿，。、；：])\n(?=[一-鿿])", "", text)
    return re.sub(r"\n{2,}", "\n", text).strip(), refs.strip()


def chunk_sections(body: str, size: int, overlap: int) -> list[dict]:
    """照舊每 size 字一段（前後重疊 overlap 字），再標上每段出自哪一節（看段落中點落在哪一節）。
    標題之前的部分（題目、作者、摘要沒標題時）標為「前文」。
    作者實測：改成「依節切段、段落不跨節」對搜尋沒有幫助，所以只標示、不改切法（第 9 章）。"""
    parts = SECTION_MARK.split(body)
    text, bounds = parts[0], [(0, "前文")]
    for name, seg in zip(parts[1::2], parts[2::2]):
        bounds.append((len(text), name))
        text += "\n" + name + "\n" + seg
    out = []
    for start in range(0, len(text), size - overlap):
        piece = text[start:start + size]
        if len(piece) < 80:
            continue
        mid = start + len(piece) // 2
        out.append({"section": [n for pos, n in bounds if pos <= mid][-1], "text": piece.strip("\n")})
    return out
