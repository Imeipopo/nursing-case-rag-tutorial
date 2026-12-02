"""範例資料的完整流程測試。

不需要網路的測試一定會跑；需要 OpenRouter 的測試在沒有設定 OPENROUTER_API_KEY 時自動跳過。
"""

import os
from datetime import date
from pathlib import Path

import docx
import pytest
from docx.shared import Pt

from nursing_rag.checks import (body_without_refs, duplicate_check, find_sections, load_draft,
                                rarity_check, recency_check, section_text, structure_check)
from nursing_rag.refs import parse
import json

from nursing_rag.text import chunk_sections, fix_compat, read_any, split_body_refs

ROOT = Path(__file__).resolve().parent.parent
CASES = ROOT / "examples" / "cases"
DRAFTS = ROOT / "examples" / "drafts"
TODAY, DEADLINE = date(2026, 12, 1), date(2027, 1, 31)
needs_key = pytest.mark.skipif(not os.environ.get("OPENROUTER_API_KEY"), reason="沒有設定 OPENROUTER_API_KEY")


def by_check(findings):
    out = {}
    for f in findings:
        out.setdefault(f.check, []).append(f)
    return out


# ---------- 不需要網路 ----------

def test_compat_characters_are_normalized():
    assert fix_compat("病歷資料") == "病歷資料"


def test_references_split_from_body():
    body, refs = split_body_refs(read_any(CASES / "case01_stroke_fall.txt"))
    assert "王美玲" not in body.split("文獻查證")[0]
    assert len(parse(refs)) == 3
    assert all(len(c["text"]) <= 500 for c in chunk_sections(body, 500, 100))


def test_index_labels_sections_and_adds_keyword_chunk(tmp_path):
    """不算向量也能建：每段標上節名，metadata.csv 有 keywords 的那篇多一段「題目＋關鍵詞」。"""
    from nursing_rag.index import build
    build(CASES, tmp_path, do_embed=False)
    chunks = json.loads((tmp_path / "chunks.json").read_text())
    case01 = [c for c in chunks if c["doc"] == 0]
    assert case01[0]["i"] == -1 and case01[0]["section"] == "題目摘要" and "關鍵詞：腦中風、跌倒" in case01[0]["text"]
    labels = [c["section"] for c in case01[1:]]
    runs = [s for k, s in enumerate(labels) if k == 0 or s != labels[k - 1]]
    canonical = ["前文", "摘要", "前言", "文獻查證", "護理評估", "問題確立", "護理措施", "結果評值", "討論與結論"]
    assert runs == [n for n in canonical if n in runs] and len(runs) >= 3, runs   # 照順序、不跳回去


def test_good_draft_references_are_recent_bad_draft_not():
    for name, ok in (("draft_good.txt", True), ("draft_bad.txt", False)):
        d = load_draft(DRAFTS / name)
        found = find_sections(d.paragraphs)
        assert recency_check(section_text(d.paragraphs, found, "參考資料"), TODAY.year).ok is ok, name


def test_good_draft_passes_every_structure_check():
    findings = structure_check(load_draft(DRAFTS / "draft_good.txt"), TODAY, DEADLINE)
    assert all(f.ok for f in findings), [str(f) for f in findings if not f.ok]


def test_bad_draft_catches_each_planted_error():
    found = by_check(structure_check(load_draft(DRAFTS / "draft_bad.txt"), TODAY, DEADLINE))
    assert any("討論與結論" in f.message and not f.ok for f in found["結構"])
    assert not found["摘要字數"][0].ok
    assert not found["收案期間"][0].ok
    assert not found["匿名"][0].ok
    assert not found["引用一致"][0].ok


def test_docx_small_font_is_caught(tmp_path):
    d = docx.Document()
    for line in (DRAFTS / "draft_good.txt").read_text().splitlines():
        d.add_paragraph().add_run(line).font.size = Pt(14)
    d.add_paragraph().add_run("這一行字太小").font.size = Pt(10)
    d.save(tmp_path / "draft.docx")
    found = by_check(structure_check(load_draft(tmp_path / "draft.docx"), TODAY, DEADLINE))
    assert not found["字型大小"][0].ok


# ---------- 需要 OpenRouter ----------

@pytest.fixture(scope="module")
def idx(tmp_path_factory):
    from nursing_rag.index import build
    from nursing_rag.search import Index
    out = tmp_path_factory.mktemp("rag")
    build(CASES, out)
    return Index(out)


@needs_key
def test_example_queries_all_find_their_case(idx):
    from nursing_rag.evaluate import evaluate
    r = evaluate(ROOT / "examples" / "queries.tsv", idx)
    assert r["hit5"] == 1.0 and r["hit1"] >= 0.9


@needs_key
def test_copied_case_is_flagged_as_duplicate(idx):
    body, _ = split_body_refs(read_any(CASES / "case03_dm_foot.txt"))
    finding, rate = duplicate_check(body, idx)
    assert not finding.ok and rate > 0.5


@needs_key
def test_own_draft_is_not_flagged(idx):
    """自己寫的草稿和範例 case01 同主題，常用句（如「以 Gordon 十一項功能性健康型態評估」）
    會造成約一成的整體重複率，但不該有任何一段被標紅。"""
    d = load_draft(DRAFTS / "draft_good.txt")
    finding, rate = duplicate_check(body_without_refs(d.paragraphs, find_sections(d.paragraphs)), idx)
    assert finding.ok and rate < 0.3


@needs_key
def test_same_topic_abstract_is_flagged_as_close(idx):
    abstract = read_any(CASES / "case04_cancer_hopelessness.txt").split("摘要")[1].split("前言")[0]
    assert not rarity_check(abstract, idx, TODAY).ok


@needs_key
def test_rewrite_returns_professional_wording():
    from nursing_rag.search import rewrite_query
    assert rewrite_query("中風後喝水會嗆到").strip()


@needs_key
def test_review_flags_missing_discussion_without_ghostwriting():
    """逐段評語：故意缺「討論與結論」的草稿，那一段（幾乎）每項都要是「沒寫到」，而且沒有任何評語被當成代寫擋下。
    用 Sonnet 跑（約 0.05 美元）。"""
    from nursing_rag.review import review
    rv, _ = review(DRAFTS / "draft_bad.txt", "anthropic/claude-sonnet-5.5")
    disc = [r for r in rv if r.section == "討論與結論"]
    # 摘要最後有一句「建議日後…」，模型偶爾會把「對實務有具體建議」判成「部分」（4 次有 1 次）
    assert len(disc) >= 3 and sum(r.status == "沒寫到" for r in disc) >= len(disc) - 1, [(r.item, r.status) for r in disc]
    assert not any("代寫" in r.problem for r in rv), [r.comment for r in rv if "代寫" in r.problem]
