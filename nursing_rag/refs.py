"""從個案報告全文的「參考文獻」段落拆出每一筆文獻，並統計同主題最常被引用的。

拆法：逐行讀，遇到「像作者開頭」的行、而且上一筆已經出現過年份，才當成新的一筆。
（作者很多時會換行，第二行也像作者名，但上一筆還沒出現年份，所以會接在一起。）

（第 6 章）

用法：
    python -m nursing_rag.refs "糖尿病足傷口照護" --top 10
"""

from __future__ import annotations

import argparse
import re
from collections import defaultdict
from dataclasses import dataclass

YEAR = r"[（(]\s*(?:(?:19|20)\d{2}|n\.d\.)"
EN_START = re.compile(r"^[A-Z][A-Za-z'’\-]+(?:\s[A-Z][A-Za-z'’\-]+)?,\s*[A-Z]\.|^[A-Z][A-Za-z.,&'’\- ]{1,80}" + YEAR)
ZH_START = re.compile(r"^[一-鿿][一-鿿、，,．・·\s]{0,80}" + YEAR)
STOP = re.compile(r"^(?:Abstract|ABSTRACT|Key ?[Ww]ords?)\b|^中華民國.{0,12}－\d+－")
ZH_AUTHOR_LINE = re.compile(r"^[\u4e00-\u9fff]{2,4}(?:\s*、\s*[\u4e00-\u9fff]{1,4})+\s*、?$")
DOI = re.compile(r"10\.\d{4,9}/[A-Za-z0-9._()\-:;/]+?(?=\.?(?:[A-Z][a-z]|[^A-Za-z0-9._()\-:;/]|$))")


@dataclass
class Reference:
    text: str
    keys: list[str]
    year: str | None


def _join(lines: list[str]) -> str:
    out = ""
    for ln in lines:
        if out.endswith("-") and re.match(r"[a-z]", ln):
            out = out[:-1] + ln
        elif re.search(r"[A-Za-z,.;:)]$", out) and re.match(r"[A-Za-z(]", ln):
            out += " " + ln
        else:
            out += ln
    return re.sub(r"\s+", " ", out).strip()


def split_refs(raw: str) -> list[str]:
    entries: list[list[str]] = []
    lines = [l.strip() for l in raw.splitlines() if l.strip()]
    for k, ln in enumerate(lines):
        if STOP.search(ln):
            break
        # 機構當作者時名稱自成一行，年份在下一行開頭（如「財團法人…中心」＋「（2016）．…」）
        org_line = bool(re.fullmatch(r"[\u4e00-\u9fff]{4,30}", ln)) and k + 1 < len(lines) \
            and bool(re.match(YEAR, lines[k + 1]))
        starts = bool(EN_START.match(ln) or ZH_START.match(ln) or ZH_AUTHOR_LINE.match(ln) or org_line)
        if starts and (not entries or re.search(YEAR, _join(entries[-1]))):
            # 作者名被換行切開時，名字的前一兩個字會留在上一行結尾（如「…。蔡」＋「源（2012）」）
            tail = re.search(r"(?<=[。.])\s*([\u4e00-\u9fff]{1,3})$", entries[-1][-1]) if entries else None
            if tail and ZH_START.match(ln):
                entries[-1][-1] = entries[-1][-1][:tail.start(1)]
                ln = tail.group(1) + ln
            entries.append([ln])
        elif entries:
            entries[-1].append(ln)
    joined = [e for e in (_join(x) for x in entries) if re.search(YEAR, e) and len(e) > 25]
    return _merge_translations(joined)


def _is_zh(entry: str) -> bool:
    return bool(re.match(r"[\u4e00-\u9fff]", entry))


def _merge_translations(entries: list[str]) -> list[str]:
    """舊式寫法每筆中文文獻後面緊跟英譯，英譯不算另一筆：
    以縮寫開頭（如「C. H. (2019)」），或夾在兩筆中文之間的英文，都併回前一筆。"""
    out: list[str] = []
    for i, e in enumerate(entries):
        initials = re.match(r"[A-Z]\.\s?(?:[A-Z]\.)?[,\s(]", e)
        between_zh = (not _is_zh(e) and out and _is_zh(out[-1])
                      and i + 1 < len(entries) and _is_zh(entries[i + 1]))
        if out and (initials or between_zh):
            out[-1] += " " + e
        else:
            out.append(e)
    return out


def ref_keys(text: str) -> tuple[list[str], str | None]:
    """主鍵是「年份＋標題前段」（不含作者：實測有人把作者姓名打錯一個字）；
    標題太短才加上第一作者，抓不到標題時才用 DOI。
    不拿 DOI 跨標題合併：實測有作者把別篇的 DOI 抄錯，合併會把兩篇不同的文獻算成同一篇。"""
    year = re.search(r"(?:19|20)\d{2}", text)
    y = year.group(0) if year else None
    keys = []
    author = re.sub(r"\s+", "", re.split(r"[,，、（(]", text, 1)[0]).lower()
    after = re.split(YEAR + r"[^)）]*[)）]\s*[.．‧・·•]?", text, 1)
    if len(after) > 1:
        title = re.split(r"[．‧・·•。]|\.\s", after[1].strip(), 1)[0]
        title = re.sub(r"[^\w\u4e00-\u9fff]", "", title.lower())[:24]
        if len(title) >= 8:
            keys.append(f"{y}|{title}")
        elif len(title) >= 4:
            keys.append(f"{author}|{y}|{title}")
    m = DOI.search(re.sub(r"\s+", "", text))
    if m and not keys:
        keys.append("doi:" + m.group(0).rstrip(".").lower())
    return keys or [f"raw:{text[:40]}"], y


def _trim(text: str) -> str:
    """最後一筆常黏到英文摘要或頁尾，顯示時切在 DOI 結尾。"""
    m = DOI.search(text)
    return text[:m.end()] if m else text[:300]


def parse(raw: str) -> list[Reference]:
    out = []
    for t in split_refs(raw):
        k, y = ref_keys(t)
        out.append(Reference(_trim(t), k, y))
    return out


def popular_refs(report_ids: list[int], docs: dict, top: int = 10) -> list[tuple[Reference, list[int]]]:
    """在這幾篇相似個案中，被最多篇共同引用的文獻（至少 2 篇）。"""
    refs = [(rid, r) for rid in report_ids for r in parse(docs[rid].get("refs", ""))]
    cited_by: dict[str, set[int]] = defaultdict(set)
    sample: dict[str, Reference] = {}
    for rid, r in refs:
        g = r.keys[0]
        cited_by[g].add(rid)
        if g not in sample or (_is_zh(r.text) and not _is_zh(sample[g].text)):
            sample[g] = r
    ranked = sorted(cited_by, key=lambda g: (-len(cited_by[g]), -int(sample[g].year or 0)))
    return [(sample[g], sorted(cited_by[g])) for g in ranked[:top] if len(cited_by[g]) >= 2]


if __name__ == "__main__":
    from .search import Index

    ap = argparse.ArgumentParser()
    ap.add_argument("query")
    ap.add_argument("--cases", type=int, default=30, help="取前幾篇相似個案來統計")
    ap.add_argument("--top", type=int, default=10)
    args = ap.parse_args()
    idx = Index()
    hits = idx.search(args.query, args.cases)
    for ref, by in popular_refs([h.doc_id for h in hits], idx.docs, args.top):
        print(f"[{len(by)} 篇引用] {ref.text[:160]}")
