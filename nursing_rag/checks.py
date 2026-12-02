"""N3 個案報告送審前的四種檢查：重複度、題材稀有度、結構與格式、參考文獻年份。

依據：台灣護理學會個案報告審查評分表（n3_rubric.json）與送審作業細則。
這些是「送審前自我檢查」，不是預測會不會通過；通過與否由審查委員依整篇護理過程判斷。

（第 8 章）

用法：
    python -m nursing_rag.checks 草稿.docx
    python -m nursing_rag.checks 草稿.txt --deadline 2027-01-31
"""

from __future__ import annotations

import argparse
import json
import math
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import numpy as np

from .config import QUERY_INSTRUCT
from .embedding import embed
from .refs import split_refs
from .search import Index
from .text import fix_compat

RUBRIC = json.loads((Path(__file__).parent / "n3_rubric.json").read_text())
POINTS = {s["name"]: s["points"] for s in RUBRIC["sections"]}
RULES = RUBRIC["hard_rules"]

SHINGLE = 8                 # 連續 8 個字相同才算抄到
FLAG_CONTAINMENT = 0.3      # 一段裡有 30% 的 8 字片段出現在同一篇已刊登段落 → 標紅
# 門檻來自作者用 1,381 篇已刊登個案報告實測（2026-12-01，抽 100 篇摘要當查詢）。
# 換成你自己的資料庫時，數值可能不同，可以用 python -m nursing_rag.calibrate 重新量（第 8 章）。
#   摘要 vs 自己那篇：10% 分位 0.822、中位 0.854（100 篇中 98 篇自己排第一）
#   摘要 vs 最像的別篇：中位 0.765、75% 分位 0.785、95% 分位 0.814
TOO_CLOSE = 0.82    # 跟某篇的距離，已經像「在描述同一篇」
CLOSE = 0.785       # 比 75% 已刊登個案和它們最像的鄰居還要接近

SECTION_PATTERNS = {
    "摘要": r"摘\s*要",
    "前言": r"前\s*言|緒\s*論",
    "文獻查證": r"文\s*獻\s*(查\s*證|探\s*討|回\s*顧)",
    "護理評估": r"護理評估|個案簡介|個案介紹|個案資料",
    "問題確立": r"問題確立|護理問題|健康問題|護理診斷",
    "護理措施": r"護理措施|護理計畫|護理過程",
    "結果評值": r"評\s*值",
    "討論與結論": r"討\s*論|結\s*論",
    "參考資料": r"參\s*考\s*(文\s*獻|資\s*料)",
}
INSTITUTION = re.compile(r"[一-鿿]{2,12}(?:醫院|醫學中心|分院|院區|診所|護理之家|大學|科技大學|護理學院|醫專)")
THANKS = re.compile(r"^\s*(致\s*謝|謝\s*辭)|感謝[一-鿿]{0,10}(醫師|護理長|督導|主任|老師|教授|學姊|學長)")
DATE = re.compile(r"(?:(?P<y>(?:19|20)\d{2})|民國\s*(?P<roc>\d{2,3}))\s*[年/.\-]\s*(?P<m>\d{1,2})\s*[月/.\-]\s*(?P<d>\d{1,2})")


@dataclass
class Finding:
    check: str
    ok: bool
    message: str
    section: str | None = None      # 對應評分表哪一段
    detail: list[str] = field(default_factory=list)

    def __str__(self) -> str:
        pts = f"（{self.section} {POINTS[self.section]} 分）" if self.section in POINTS else ""
        head = f"{'✓' if self.ok else '✗'} [{self.check}] {self.message}{pts}"
        return "\n".join([head] + [f"    - {d}" for d in self.detail])


@dataclass
class Draft:
    text: str
    paragraphs: list[str]
    table_text: str = ""
    small_fonts: list[str] = field(default_factory=list)   # 只有 .docx 才查得到


def load_draft(path: Path) -> Draft:
    if path.suffix.lower() == ".docx":
        import docx
        doc = docx.Document(str(path))
        paras = [p.text for p in doc.paragraphs]
        small = []
        for p in doc.paragraphs:
            for run in p.runs:
                size = run.font.size or p.style.font.size
                if size and size.pt < RULES["min_font_size"] and run.text.strip():
                    small.append(f"{size.pt:g} 號：{run.text.strip()[:20]}")
        cells = []
        for t in doc.tables:
            for row in t.rows:
                for cell in row.cells:
                    cells.append(cell.text)
                    for p in cell.paragraphs:
                        for run in p.runs:
                            size = run.font.size or p.style.font.size
                            if size and size.pt < RULES["table_min_font_size"] and run.text.strip():
                                small.append(f"表格內 {size.pt:g} 號：{run.text.strip()[:20]}")
        table_text = "\n".join(cells)
        text = "\n".join(paras) + "\n" + table_text
        return Draft(fix_compat(text), [fix_compat(p) for p in paras], fix_compat(table_text), small)
    text = fix_compat(path.read_text(encoding="utf-8"))
    return Draft(text, text.splitlines())


# ---------- 切段 ----------

def find_sections(lines: list[str]) -> dict[str, int]:
    """回傳各段標題所在的行號。標題 = 短行（30 字內）且含關鍵字。"""
    found: dict[str, int] = {}
    for i, ln in enumerate(lines):
        s = ln.strip()
        if not s or len(s) > 30:
            continue
        for name, pat in SECTION_PATTERNS.items():
            if name not in found and re.search(pat, s):
                found[name] = i
    return found


def section_text(lines: list[str], found: dict[str, int], name: str) -> str:
    if name not in found:
        return ""
    start = found[name]
    later = [i for i in found.values() if i > start]
    end = min(later) if later else len(lines)
    body = [ln for ln in lines[start + 1:end] if not re.match(r"\s*關\s*鍵\s*(詞|字)", ln)]
    return "\n".join(body).strip()


def body_without_refs(lines: list[str], found: dict[str, int]) -> str:
    start = found.get("前言", 0)
    end = found.get("參考資料", len(lines))
    return "\n".join(lines[start:end])


# ---------- 1. 重複度 ----------

def _clean(s: str) -> str:
    return re.sub(r"[^\w一-鿿]", "", s.lower())


def _shingles(s: str) -> set[str]:
    s = _clean(s)
    return {s[i:i + SHINGLE] for i in range(max(0, len(s) - SHINGLE + 1))}


def windows(text: str, size: int = 200) -> list[str]:
    sents = [s for s in re.split(r"(?<=[。！？；\n])", text) if s.strip()]
    out, cur = [], ""
    for s in sents:
        cur += s
        if len(cur) >= size:
            out.append(cur.strip())
            cur = ""
    if len(cur.strip()) >= 40:
        out.append(cur.strip())
    return out


def duplicate_check(body: str, idx: Index) -> tuple[Finding, float]:
    wins = windows(body)
    if not wins:
        return Finding("重複度", True, "沒有可比對的內文"), 0.0
    vecs = embed([QUERY_INSTRUCT + w for w in wins])
    total, matched, flagged = 0, 0, []
    for w, v in zip(wins, vecs):
        cand = np.argsort(-(idx.vectors @ v))[:5]
        ws = _shingles(w)
        if not ws:
            continue
        union = set()
        best_ratio, best_ci = 0.0, None
        for ci in cand:
            cs = _shingles(idx.chunks[ci]["text"])
            hit = ws & cs
            union |= hit
            if len(hit) / len(ws) > best_ratio:
                best_ratio, best_ci = len(hit) / len(ws), ci
        total += len(ws)
        matched += len(union)
        if best_ratio >= FLAG_CONTAINMENT:
            doc = idx.docs[idx.chunks[best_ci]["doc"]]
            flagged.append(f"{best_ratio:.0%} 相同｜「{w[:30]}…」 ↔ {doc['title']}（{doc['journal']} {doc['year']}）")
    rate = matched / total if total else 0.0
    ok = not flagged
    msg = f"整體重複率 {rate:.1%}；{len(flagged)}/{len(wins)} 段有大量連續相同文字"
    if not ok:
        msg += "，請改寫成你自己的描述（學會禁止抄襲他人護理過程）"
    return Finding("重複度", ok, msg, None, flagged), rate


# ---------- 2. 題材稀有度 ----------

def rarity_check(topic: str, idx: Index, today: date) -> Finding:
    best = idx.best_per_doc(idx.vectors @ embed([QUERY_INSTRUCT + topic])[0])
    order = np.argsort(-best)[:20]
    recent = [d for d in idx.doc_ids[order] if (idx.docs[int(d)]["year"] or 0) >= today.year - 5]
    top = idx.docs[int(idx.doc_ids[order[0]])]
    sim = float(best[order[0]])
    detail = [f"{best[i]:.3f}｜{idx.docs[int(idx.doc_ids[i])]['title']}（{idx.docs[int(idx.doc_ids[i])]['year']}）"
              for i in order[:10]]
    msg = f"最相近的 20 篇中，近 5 年有 {len(recent)} 篇。最像的是「{top['title']}」（相似度 {sim:.3f}）"
    if sim >= TOO_CLOSE:
        msg += "：接近程度已經像在描述同一篇個案，請確認不是重複題材，並寫出明顯不同之處"
    elif sim >= CLOSE:
        msg += "：比大多數已刊登個案和它們最像的那篇還接近，建議凸顯你的個案獨特的地方"
    else:
        msg += "：在一般範圍內（已刊登個案和最像的另一篇，中位數約 0.765）"
    return Finding("題材稀有度", sim < CLOSE, msg, None, detail)


# ---------- 3. 結構與格式 ----------

def next_deadline(today: date) -> date:
    for d in (date(today.year, 1, 31), date(today.year, 7, 31), date(today.year + 1, 1, 31)):
        if d >= today:
            return d
    raise AssertionError


def parse_dates(text: str) -> list[date]:
    out = []
    for m in DATE.finditer(text):
        y = int(m["y"]) if m["y"] else int(m["roc"]) + 1911
        try:
            out.append(date(y, int(m["m"]), int(m["d"])))
        except ValueError:
            pass
    return out


def _cite_pairs(text: str) -> set[tuple[str, str]]:
    """內文引用 →（第一作者, 年份）。例：（王美玲、李小華，2020；Smith et al., 2019）"""
    pairs = set()
    for grp in re.findall(r"[（(]([^（）()]*?(?:19|20)\d{2}[a-z]?[^（）()]*)[）)]", text):
        for part in re.split(r"[；;]", grp):
            y = re.search(r"(?:19|20)\d{2}", part)
            if not y:
                continue
            name = re.split(r"[、，,&]|\s+et al|等", part.strip(), 1)[0].strip()
            if name and not re.fullmatch(r"[\d\s]+", name):
                pairs.add((name.lower(), y.group(0)))
    return pairs


def _ref_pairs(refs_text: str) -> set[tuple[str, str]]:
    pairs = set()
    for r in split_refs(refs_text):
        y = re.search(r"(?:19|20)\d{2}", r)
        name = re.split(r"[、，,（(]", r, 1)[0].strip()
        if y:
            pairs.add((name.lower(), y.group(0)))
    return pairs


def _same_author(a: str, b: str) -> bool:
    return a == b or (bool(re.match(r"[一-鿿]", a)) and a[0] == b[:1])


def structure_check(draft: Draft, today: date, deadline: date | None = None) -> list[Finding]:
    lines = draft.paragraphs
    found = find_sections(lines)
    out: list[Finding] = []

    for name in SECTION_PATTERNS:
        if name in found:
            continue
        in_body = re.search(SECTION_PATTERNS[name], draft.text)
        msg = f"找不到「{name}」段落標題" + ("（內文有提到，但沒有獨立成段）" if in_body else "")
        out.append(Finding("結構", False, msg, name))
    if len([n for n in SECTION_PATTERNS if n in found]) == len(SECTION_PATTERNS):
        out.append(Finding("結構", True, "九個段落標題都有"))

    abstract = section_text(lines, found, "摘要")
    if abstract:
        n = len(re.sub(r"\s", "", abstract))
        out.append(Finding("摘要字數", n <= RULES["abstract_max_chars"],
                           f"摘要 {n} 字（含標點，上限 {RULES['abstract_max_chars']} 字）", "摘要"))
        dates = parse_dates(abstract)
        if len(dates) < 2:
            out.append(Finding("收案期間", False, "摘要裡找不到收案護理起訖日期（送審規定必須註明年月日）", "摘要"))
        else:
            deadline = deadline or next_deadline(today)
            start = min(dates)
            limit = date(deadline.year - RULES["care_period_within_years"], deadline.month, deadline.day)
            ok = start >= limit
            msg = f"收案起始 {start}，下次受稿截止 {deadline}，須在 {limit} 之後"
            out.append(Finding("收案期間", ok, msg + ("" if ok else "：已超過兩年，不予通過"), "摘要"))

    body = body_without_refs(lines, found)
    body_chars = len(re.sub(r"\s", "", body))
    table_chars = len(re.sub(r"\s", "", draft.table_text))
    pages = math.ceil((body_chars - table_chars) / RULES["chars_per_page_max"]) if body_chars else 0
    out.append(Finding("頁數", pages <= RULES["body_max_pages"],
                       f"內文非表格約 {body_chars - table_chars} 字，以每頁 600 字估算約 {pages} 頁"
                       f"（上限 {RULES['body_max_pages']} 頁，不含摘要與參考資料；表格另計，實際以排版為準）"))

    if draft.small_fonts:
        out.append(Finding("字型大小", False, f"{len(draft.small_fonts)} 處字型太小（內文至少 14 號、表格至少 12 號）",
                           None, draft.small_fonts[:10]))

    inst_hits = sorted({m.group(0) for m in INSTITUTION.finditer(draft.text)})
    thanks = [ln.strip()[:30] for ln in lines if THANKS.search(ln)]
    if inst_hits or thanks:
        out.append(Finding("匿名", False, "疑似出現機構名稱或致謝，請逐一確認（全文不得出現，不符者不予通過）", None,
                           inst_hits[:10] + thanks[:5]))
    else:
        out.append(Finding("匿名", True, "沒有偵測到機構名稱或致謝"))

    refs_text = section_text(lines, found, "參考資料")
    if refs_text:
        cited = _cite_pairs(body)
        listed = _ref_pairs(refs_text)
        missing = [f"{a}（{y}）" for a, y in sorted(cited)
                   if not any(y == ly and _same_author(a, la) for la, ly in listed)]
        unused = [f"{a}（{y}）" for a, y in sorted(listed)
                  if not any(y == cy and _same_author(ca, a) for ca, cy in cited)]
        ok = not missing and not unused
        msg = f"內文引用 {len(cited)} 筆、參考資料 {len(listed)} 筆"
        detail = [f"內文有引用但參考資料沒列：{m}" for m in missing] + [f"參考資料有列但內文沒引用：{u}" for u in unused]
        out.append(Finding("引用一致", ok, msg, "參考資料", detail))
    return out


# ---------- 4. 參考文獻年份 ----------

# 作者用 1,139 篇已刊登個案（參考文獻 ≥5 筆）量「刊登年 5 年內」的文獻比例：
#   10% 分位 0.29、25% 分位 0.44、中位 0.60（第 8 章）。這是已刊登個案的分布，不是學會規定。
RECENT_YEARS = 5
RECENT_MIN_SHARE = 0.44     # 低於四分之三的已刊登個案


def recency_check(refs_text: str, year: int) -> Finding:
    """評分表「文獻查證內容中含近期之中、英文獻」（4 分）：5 年內的比例、有沒有中文和英文。"""
    years, zh, en = [], 0, 0
    for r in split_refs(refs_text):
        y = re.search(r"(?:19|20)\d{2}", r)
        if not y:
            continue
        years.append(int(y.group(0)))
        if re.match(r"[一-鿿]", r):
            zh += 1
        else:
            en += 1
    recent = sum(year - y <= RECENT_YEARS for y in years)
    detail = []
    if years and recent / len(years) < RECENT_MIN_SHARE:
        detail.append(f"{RECENT_YEARS} 年內文獻不到 {RECENT_MIN_SHARE:.0%}（已刊登個案中位數約 60%）")
    if not zh:
        detail.append("沒有中文文獻")
    if not en:
        detail.append("沒有英文文獻")
    old = sorted(y for y in years if year - y > 10)
    if old:
        detail.append(f"超過 10 年的有 {len(old)} 筆（{', '.join(map(str, old[:8]))}），經典文獻可保留，其餘可找新版")
    msg = f"參考資料 {len(years)} 筆：{RECENT_YEARS} 年內 {recent}/{len(years)}、中文 {zh}、英文 {en}"
    ok = bool(years) and recent / len(years) >= RECENT_MIN_SHARE and zh > 0 and en > 0
    return Finding("文獻年份", ok, msg, "文獻查證", detail)


def run_all(path: Path, deadline: date | None = None, today: date | None = None) -> list[Finding]:
    today = today or date.today()
    draft = load_draft(path)
    idx = Index()
    found = find_sections(draft.paragraphs)
    body = body_without_refs(draft.paragraphs, found)
    dup, _ = duplicate_check(body, idx)
    topic = section_text(draft.paragraphs, found, "摘要") or body[:500]
    out = [dup, rarity_check(topic, idx, today)] + structure_check(draft, today, deadline)
    refs_text = section_text(draft.paragraphs, found, "參考資料")
    if refs_text:
        out.append(recency_check(refs_text, today.year))
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("draft", type=Path)
    ap.add_argument("--deadline", type=date.fromisoformat, help="受稿截止日，預設為下一梯（1/31 或 7/31）")
    args = ap.parse_args()
    for f in run_all(args.draft, args.deadline):
        print(f)
    print("\n※ 這是送審前的自我檢查，不代表審查結果；通過與否由委員依整篇是否凸顯護理過程判斷。")
