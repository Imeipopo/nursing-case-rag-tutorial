"""寫法建議：讀相似個案的摘要與最相關段落，歸納「這類個案大家怎麼寫」。

只歸納、不代寫。每一點都要附「出自哪幾篇」與一句原文引述，程式會逐句比對引述
是否真的出現在那篇的資料裡，比對不到的會標成「未驗證」，不會混在正常結果裡。

實證文章（metadata.csv 的 type=ebn）不納入歸納，因為文體和個案報告不同。（第 7 章）

用法：
    python -m nursing_rag.writing "中風病人跌倒預防"
    python -m nursing_rag.writing "中風病人跌倒預防" --model anthropic/claude-sonnet-5.5
"""

from __future__ import annotations

import argparse
import json
import re
from dataclasses import dataclass, field

import requests

from .config import CHAT_MODEL, OPENROUTER_URL, api_key
from .search import Hit, Index
from .text import fix_compat
CATEGORIES = ["評估架構", "常見健康問題", "常用護理措施", "寫作提醒"]
_POINTS = {"type": "array", "items": {
    "type": "object", "additionalProperties": False, "required": ["point", "evidence"],
    "properties": {"point": {"type": "string"}, "evidence": {"type": "array", "items": {
        "type": "object", "additionalProperties": False, "required": ["case", "quote"],
        "properties": {"case": {"type": "integer"}, "quote": {"type": "string"}}}}}}}
SCHEMA = {"type": "object", "additionalProperties": False, "required": CATEGORIES,
          "properties": {c: _POINTS for c in CATEGORIES}}

SYSTEM = """你是協助護理師準備台灣護理學會 N3 個案報告的寫作顧問。
你會拿到幾篇已刊登的相似個案（編號、題目、摘要、最相關的一段原文）。
任務：歸納這類個案「大家通常怎麼寫」，讓使用者參考方向，再寫出自己個案的個別性。

嚴格規則：
1. 只能根據提供的資料歸納，不可加入資料裡沒有的內容。
2. 每一點都要列出依據的個案編號，以及一句從該篇資料「逐字複製」的引述（10～40 字，不可改字、不可拼接）。
3. 不可替使用者寫任何段落草稿，只給方向與觀察。
4. 「寫作提醒」要提醒避免仿照、要寫出個案的獨特性；台灣護理學會禁止抄襲他人護理過程。

只輸出 JSON，格式：
{"評估架構": [{"point": "...", "evidence": [{"case": 編號, "quote": "..."}]}],
 "常見健康問題": [...], "常用護理措施": [...], "寫作提醒": [...]}
每類 2～5 點。"寫作提醒" 的 evidence 可以是空陣列。"""


@dataclass
class Point:
    text: str
    cases: list[int]
    verified: bool
    bad_quotes: list[str] = field(default_factory=list)


def _norm(s: str) -> str:
    return re.sub(r"[\s　]+", "", fix_compat(s))


def gather(hits: list[Hit], idx: Index) -> list[dict]:
    return [{"n": n, "hit": h, "abstract": idx.docs[h.doc_id]["head"], "snippet": h.snippet}
            for n, h in enumerate(hits, 1)]


def ask(material: list[dict], topic: str, model: str) -> tuple[dict, dict]:
    blocks = [f"【個案{m['n']}】{m['hit'].title}（{m['hit'].journal} {m['hit'].year}）\n摘要：{m['abstract']}\n相關段落：{m['snippet']}"
              for m in material]
    r = requests.post(
        f"{OPENROUTER_URL}/chat/completions", timeout=300,
        headers={"Authorization": f"Bearer {api_key()}"},
        json={"model": model, "temperature": 0.2, "max_tokens": 16000,
              "response_format": {"type": "json_schema",
                                  "json_schema": {"name": "writing_patterns", "strict": True, "schema": SCHEMA}},
              "messages": [{"role": "system", "content": SYSTEM},
                           {"role": "user", "content": f"主題：{topic}\n\n" + "\n\n".join(blocks)}]},
    )
    r.raise_for_status()
    d = r.json()
    choice = d["choices"][0]
    if choice.get("finish_reason") == "length":
        raise RuntimeError("模型輸出被截斷（max_tokens 不夠），請調高 max_tokens")
    text = choice["message"]["content"]
    try:
        return json.loads(text), d.get("usage", {})
    except json.JSONDecodeError as e:
        raise RuntimeError(f"模型回傳的不是合法 JSON：{text[:300]}") from e


def verify(result: dict, material: list[dict]) -> dict[str, list[Point]]:
    source = {m["n"]: _norm(m["abstract"] + m["snippet"] + m["hit"].title) for m in material}
    out: dict[str, list[Point]] = {}
    for cat in CATEGORIES:
        pts = []
        for p in result.get(cat, []):
            bad = [e["quote"] for e in p.get("evidence", [])
                   if _norm(e.get("quote", "")) not in source.get(e.get("case"), "")]
            cases = sorted({e.get("case") for e in p.get("evidence", []) if e.get("case") in source})
            needs_evidence = cat != "寫作提醒"
            ok = not bad and (bool(cases) or not needs_evidence)
            pts.append(Point(p["point"], cases, ok, bad))
        out[cat] = pts
    return out


def suggest(topic: str, idx: Index | None = None, cases: int = 8, model: str = CHAT_MODEL):
    idx = idx or Index()
    material = gather(idx.search(topic, cases, types={"case"}), idx)
    raw, usage = ask(material, topic, model)
    return material, verify(raw, material), usage


def render(material: list[dict], points: dict[str, list[Point]]) -> str:
    lines = []
    for cat, pts in points.items():
        lines.append(f"【{cat}】")
        for p in pts:
            src = "、".join(f"#{c}" for c in p.cases)
            flag = "" if p.verified else "（⚠ 引述對不上原文，未驗證）"
            lines.append(f"- {p.text} {('［' + src + '］') if src else ''}{flag}")
    lines.append("\n【參考個案】")
    for m in material:
        h = m["hit"]
        src = "｜".join(str(x) for x in (h.journal, h.year) if x)
        lines.append(f"#{m['n']} {h.title}（{src}）{h.url}")
    return "\n".join(lines)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("topic")
    ap.add_argument("--cases", type=int, default=8)
    ap.add_argument("--model", default=CHAT_MODEL)
    args = ap.parse_args()
    material, points, usage = suggest(args.topic, cases=args.cases, model=args.model)
    print(render(material, points))
    print(f"\n（{args.model}，輸入 {usage.get('prompt_tokens')} token、輸出 {usage.get('completion_tokens')} token）")
