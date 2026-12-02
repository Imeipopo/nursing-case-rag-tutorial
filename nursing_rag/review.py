"""逐段評語：對照台灣護理學會評分表每一項，指出草稿「有沒有寫到、缺什麼」（第 9 章）。

守住不代寫的界線：
- 只給評語和缺什麼，不給改寫後的句子或範例段落
- 程式會檢查評語裡用「」引起來的文字：不是出自草稿原文的，整條評語會被擋下（疑似代寫）
- 每條「有寫到／部分」都要附一句草稿原文，程式逐字比對
- 不打分數、不預測會不會通過

用法：
    python -m nursing_rag.review 我的草稿.docx
    python -m nursing_rag.review 我的草稿.txt --model anthropic/claude-sonnet-5.5
"""

from __future__ import annotations

import argparse
import json
import re
from dataclasses import dataclass
from pathlib import Path

import requests

from .checks import RUBRIC, find_sections, load_draft, section_text
from .config import CHAT_MODEL, OPENROUTER_URL, api_key
from .writing import _norm

STATUS = ["有寫到", "部分", "沒寫到"]
SCHEMA = {"type": "object", "additionalProperties": False, "required": ["items"], "properties": {
    "items": {"type": "array", "items": {
        "type": "object", "additionalProperties": False,
        "required": ["section", "item", "status", "comment", "quote"],
        "properties": {"section": {"type": "string"}, "item": {"type": "string"},
                       "status": {"type": "string", "enum": STATUS},
                       "comment": {"type": "string"}, "quote": {"type": "string"}}}}}}

SYSTEM = """你是台灣護理學會 N3 個案報告的送審前檢查助手。你會拿到評分表每一項，以及使用者草稿各段原文。
請逐項判斷草稿「有寫到／部分／沒寫到」，並寫一句評語說明缺什麼、可以往哪個方向補。

嚴格規則（違反會被程式擋下）：
1. 絕對不可替使用者寫句子、段落或範例，不可提供「可以改成……」的改寫文字。只能描述缺什麼、要補哪一類資料。
2. 評語裡如果用「」引用文字，只能引用草稿原文。
3. status 是「有寫到」或「部分」時，quote 必須是從草稿逐字複製的一句（10～40 字）作為依據；「沒寫到」時 quote 給空字串。
4. 不打分數、不預測會不會通過。
5. 評分表的每一項都要回覆，section 和 item 照抄評分表的文字。"""


@dataclass
class Review:
    section: str
    item: str
    points: int
    status: str
    comment: str
    quote: str
    problem: str = ""        # 程式檢查出的問題：引述對不上、疑似代寫


def draft_sections(path: Path) -> dict[str, str]:
    draft = load_draft(path)
    found = find_sections(draft.paragraphs)
    out = {name: section_text(draft.paragraphs, found, name) for name in found}
    out["_全文"] = draft.text
    return out


def ask(sections: dict[str, str], model: str) -> tuple[list[dict], dict]:
    rubric = "\n".join(f"【{s['name']}】" + "；".join(f"{i}（{p} 分）" for i, p in s["items"])
                       for s in RUBRIC["sections"])
    body = "\n\n".join(f"〈{k}〉\n{v or '（這一段是空的）'}" for k, v in sections.items() if k != "_全文")
    missing = [s["name"] for s in RUBRIC["sections"] if s["name"] not in sections and s["name"] != "文字敘述"]
    r = requests.post(
        f"{OPENROUTER_URL}/chat/completions", timeout=300,
        headers={"Authorization": f"Bearer {api_key()}"},
        json={"model": model, "temperature": 0.2, "max_tokens": 16000,
              "response_format": {"type": "json_schema",
                                  "json_schema": {"name": "rubric_review", "strict": True, "schema": SCHEMA}},
              "messages": [{"role": "system", "content": SYSTEM},
                           {"role": "user", "content": f"評分表：\n{rubric}\n\n草稿找不到的段落：{'、'.join(missing) or '無'}"
                                                       f"\n\n草稿各段：\n{body}"}]})
    r.raise_for_status()
    d = r.json()
    choice = d["choices"][0]
    if choice.get("finish_reason") == "length":
        raise RuntimeError("模型輸出被截斷（max_tokens 不夠）")
    text = choice["message"]["content"]
    try:
        return json.loads(text)["items"], d.get("usage", {})
    except (json.JSONDecodeError, KeyError) as e:
        raise RuntimeError(f"模型回傳的不是預期的 JSON：{text[:300]}") from e


def check(items: list[dict], draft_text: str) -> list[Review]:
    """程式把關：引述要真的在草稿裡；評語裡「」引起來、8 字以上卻不在草稿裡的句子，視為代寫，整條隱藏。"""
    points = {(s["name"], i): p for s in RUBRIC["sections"] for i, p in s["items"]}
    src = _norm(draft_text)
    out = []
    for it in items:
        item = re.sub(r"\s*[（(]\d+\s*分[）)]\s*$", "", it["item"])
        rv = Review(it["section"], item, points.get((it["section"], item), 0),
                    it["status"], it["comment"], it["quote"])
        if rv.status != "沒寫到" and _norm(rv.quote) not in src:
            rv.problem = "依據的引述在草稿裡找不到"
        foreign = [q for q in re.findall(r"「([^」]{8,})」", rv.comment) if _norm(q) not in src]
        if foreign:
            rv.problem = "評語含有不是草稿原文的句子，疑似代寫，已隱藏"
            rv.comment = ""
        out.append(rv)
    return out


def review(path: Path, model: str = CHAT_MODEL) -> tuple[list[Review], dict]:
    sections = draft_sections(path)
    items, usage = ask(sections, model)
    return check(items, sections["_全文"]), usage


def render(reviews: list[Review]) -> str:
    lines, cur = [], None
    mark = {"有寫到": "✓", "部分": "△", "沒寫到": "✗"}
    for r in reviews:
        if r.section != cur:
            cur = r.section
            lines.append(f"\n【{cur}】")
        lines.append(f"{mark.get(r.status, '?')} {r.item}（{r.points} 分）")
        if r.comment:
            lines.append(f"    {r.comment}")
        if r.problem:
            lines.append(f"    ⚠ {r.problem}")
    return "\n".join(lines)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("draft", type=Path)
    ap.add_argument("--model", default=CHAT_MODEL)
    args = ap.parse_args()
    rv, usage = review(args.draft, args.model)
    print(render(rv))
    print(f"\n（{args.model}，輸入 {usage.get('prompt_tokens')} token、輸出 {usage.get('completion_tokens')} token）")
    print("※ 這是送審前的自我檢查，只指出缺什麼，不代寫、不打分數、不預測審查結果。")
