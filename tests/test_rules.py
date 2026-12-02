"""規則類的離線測試：段落標題、參考文獻標題的各種排版、文獻年份、逐段評語的代寫防線、OCR 判斷。

全部用「手寫的假文字」，不放任何真實論文的內容。
"""

from nursing_rag.checks import recency_check
from nursing_rag.refs import parse, split_refs
from nursing_rag.review import check
from nursing_rag.text import chunk_sections, needs_ocr, split_body_refs

BODY = "病人住院期間由筆者照護，每日評估其活動與情緒狀態。" * 30   # 約 750 字的假正文
REFS = ("王小明、李大華（2021）．示範題目一．示範護理雜誌，1（1），1-5。\n"
        "陳美美（2022）．示範題目二．示範護理雜誌，2（1），6-10。\n"
        "Smith, J. (2020). Example title three. Example Journal, 3(1), 11-15.\n")


# ---------- 段落標題與切段 ----------

def test_chunks_carry_section_labels():
    body = "題目與作者資訊" * 40 + "\n【前言】\n" + "前言內容" * 150 + "\n【護理措施】\n" + "措施內容" * 200
    chunks = chunk_sections(body, 500, 100)
    assert {c["section"] for c in chunks} == {"前文", "前言", "護理措施"}
    assert all(c["section"] == "護理措施" for c in chunks if c["text"].count("措施內容") > 100)
    assert all(c["section"] == "前言" for c in chunks if c["text"].count("前言內容") > 100)
    assert all(len(c["text"]) <= 500 for c in chunks)


def test_headings_found_before_lines_are_joined():
    """標題前面有編號、字中間有空白、或用同義詞（個案簡介 → 護理評估）都要認得；
    而且要在「把斷行接回去」之前認，否則標題會黏進下一句。"""
    raw = ("示範題目\n壹、前　言\n" + BODY + "\n二、文獻探討\n" + BODY + "\n個案簡介\n" + BODY
           + "\n結論與討論\n" + BODY + "\n參考資料\n" + REFS)
    body, refs = split_body_refs(raw)
    assert "【前言】" in body and "【文獻查證】" in body and "【護理評估】" in body and "【討論與結論】" in body
    labels = [c["section"] for c in chunk_sections(body, 500, 100)]
    assert labels.index("前言") < labels.index("文獻查證") < labels.index("護理評估") < labels.index("討論與結論")
    assert refs.startswith("王小明")


def test_heading_words_inside_a_sentence_are_not_headings():
    body, _ = split_body_refs("示範題目\n前言\n本文的護理措施包含衛教。\n" + BODY)
    assert "【前言】" in body and "【護理措施】" not in body


# ---------- 參考文獻標題的排版 ----------

def test_reference_heading_with_symbol_glyph():
    """有些 PDF 在標題前放一個私用區的符號字（例如 U+F06E）。"""
    body, refs = split_body_refs(BODY + "\n 參考資料\n" + REFS)
    assert refs.startswith("王小明") and "王小明" not in body
    assert len(parse(refs)) == 3


def test_reference_heading_followed_by_page_break():
    body, refs = split_body_refs(BODY + "\n參考文獻\f" + REFS)
    assert refs.startswith("王小明") and "王小明" not in body


def test_reference_heading_printed_after_the_references():
    """-raw 把「參考資料」排到該頁最後：同一頁標題前面那串其實已經是文獻，要搬到參考文獻段。"""
    page2 = ("王小明、李大華（2021）．示範題目一．示範護理雜誌，1（1），1-5。\n"
             "陳美美（2022）．示範題目二．示範護理雜誌，2（1），6-10。\n參考資料\f")
    page3 = "Smith, J. (2020). Example title three. Example Journal, 3(1), 11-15.\n"
    body, refs = split_body_refs(BODY + "\f" + page2 + page3)
    assert "王小明" not in body and "陳美美" not in body
    assert [r.text[:3] for r in parse(refs)] == ["王小明", "陳美美", "Smi"]


def test_body_page_before_heading_is_not_mistaken_for_references():
    """標題剛好在頁尾、前面是正文：不能把正文搬進參考文獻。"""
    body, refs = split_body_refs(BODY + "\f" + BODY + "\n參考資料\f" + REFS)
    assert body.count("病人住院期間") == 60 and refs.startswith("王小明")


def test_organization_author_on_its_own_line():
    """機構當作者時，名稱自成一行，年份在下一行開頭。"""
    refs = ("示範護理學會照護指引委員會\n（2016）．示範照護指引．示範出版社。\n"
            "陳美美（2022）．示範題目二．示範護理雜誌，2（1），6-10。")
    entries = split_refs(refs)
    assert len(entries) == 2 and entries[0].startswith("示範護理學會照護指引委員會")


# ---------- 文獻年份 ----------

def _refs(*items):
    zh = "王美玲、李小華（{y}）．示範題目第{i}篇．示範護理雜誌，12（3），45-52。"
    en = "Smith, J., & Lee, M. ({y}). Example title number {i}. Example Journal of Nursing, 8(2), 100-110."
    return "\n".join((zh if lang == "zh" else en).format(y=y, i=i) for i, (lang, y) in enumerate(items))


def test_recency_ok_when_recent_and_both_languages():
    f = recency_check(_refs(("zh", 2024), ("zh", 2022), ("en", 2023), ("en", 2015)), 2026)
    assert f.ok, str(f)
    assert "5 年內 3/4" in f.message and "中文 2" in f.message and "英文 2" in f.message


def test_recency_flags_old_references():
    f = recency_check(_refs(("zh", 2012), ("zh", 2015), ("en", 2010), ("en", 2023)), 2026)
    assert not f.ok and "5 年內 1/4" in f.message
    assert any("超過 10 年的有 3 筆" in d for d in f.detail)


def test_recency_flags_missing_english():
    f = recency_check(_refs(("zh", 2024), ("zh", 2025), ("zh", 2023)), 2026)
    assert not f.ok and any("英文" in d for d in f.detail)


# ---------- 逐段評語的防線 ----------

DRAFT = "本個案面臨截肢抉擇，引發筆者動機。"


def test_guard_hides_comment_with_rewritten_sentence():
    items = [{"section": "前言", "item": "明確說明個案選擇之動機", "status": "部分",
              "comment": "可以改成「本人照護此個案時深刻感受到病人的無助」會更好", "quote": "引發筆者動機"}]
    rv = check(items, DRAFT)
    assert rv[0].comment == "" and "代寫" in rv[0].problem


def test_guard_keeps_comment_quoting_the_draft():
    items = [{"section": "前言", "item": "明確說明個案選擇之動機（2 分）", "status": "部分",
              "comment": "「本個案面臨截肢抉擇」只說了情境，還沒說明為什麼選這位個案", "quote": "引發筆者動機"}]
    rv = check(items, DRAFT)[0]
    assert rv.comment and not rv.problem and rv.points == 2


def test_quote_not_in_draft_is_flagged():
    items = [{"section": "前言", "item": "明確說明個案選擇之動機", "status": "有寫到",
              "comment": "有說明動機", "quote": "筆者希望協助病人度過難關"}]
    assert "找不到" in check(items, DRAFT)[0].problem


# ---------- 掃描檔判斷 ----------

def test_scanned_pdf_needs_ocr():
    cover = "DOI使用資訊 引用本篇文獻時，請提供 DOI 資訊 " * 10
    assert needs_ocr(cover + "\f\f\f\f")                    # 只有封面有字
    assert not needs_ocr(cover + "\f" + BODY + "\f")         # 內頁有文字層
    assert not needs_ocr(BODY + "\f")                        # 只有一頁、有文字層
