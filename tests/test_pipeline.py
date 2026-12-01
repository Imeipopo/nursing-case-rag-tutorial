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
                                rarity_check, structure_check)
from nursing_rag.refs import parse
from nursing_rag.text import chunk, fix_compat, read_any, split_body_refs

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
    assert all(len(c) <= 500 for c in chunk(body, 500, 100))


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
