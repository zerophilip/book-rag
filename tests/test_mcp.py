"""MCP server 測試（TASKS 4.1–4.11）。

⚠️ 呢啲測試**唔會下載嵌入模型**：只驗證工具註冊、description 有防幻覺規則，
   同唔需要向量嘅工具（list_books / list_sections / record_progress / due_review）。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from bookrag.db import SCHEMA
from bookrag.mcp import server as mcp_server
from bookrag.mcp import tools

EXPECTED_TOOLS = {
    "list_books", "search_book", "list_sections", "list_chapters",
    "chapter_sections", "read_section", "high_yield",
    "question_sources", "answer_key", "record_progress", "due_review",
}


@pytest.fixture()
def db_path(tmp_path):
    """建一個測試 DB（唔用 pytest tmp 嘅話有啲沙盒環境會 mkdir 失敗）。"""
    import tempfile

    path = Path(tempfile.mkdtemp(prefix="bookrag-mcp-")) / "bookrag.db"
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    conn.execute(
        "INSERT INTO books(id, title, subject, source_format, section_count,"
        " chunk_count, chars, status, created_at) VALUES"
        " ('harrisons','哈里遜內科學','cardiology','pdf',2,3,900,'ready',1)")
    for i, (sid, title, ctype) in enumerate(
            [("harrisons#001", "心衰竭的診斷準則", "diagnosis"),
             ("harrisons#002", "心衰竭的治療與劑量", "treatment")], 1):
        conn.execute(
            "INSERT INTO sections(id, book_id, ordinal, title, content_type, path,"
            " char_count, table_count, page_start, page_end) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (sid, "harrisons", i, title, ctype, "/dev/null", 400, 1, 1200 + i, 1200 + i))
    for j, (cid, sid, text) in enumerate(
            [("harrisons#001#001", "harrisons#001",
              "心衰竭的診斷準則：Framingham 準則，需要 2 個主要準則。"),
             ("harrisons#002#001", "harrisons#002",
              "心衰竭治療：enalapril 2.5 mg 每日兩次，furosemide 40 mg 每日一次。"),
             ("harrisons#002#002", "harrisons#002",
              "利尿劑只用於控制體液滯留，唔會改善存活率。")], 1):
        conn.execute(
            "INSERT INTO chunks(id, section_id, book_id, ordinal, text, chars,"
            " has_table) VALUES (?,?,?,?,?,?,0)",
            (cid, sid, "harrisons", j, text, len(text)))
        conn.execute("INSERT INTO chunks_fts(text, chunk_id) VALUES (?,?)", (text, cid))
    conn.commit()
    conn.close()
    return path


@pytest.fixture()
def server(db_path):
    return mcp_server.build_server(db_path=db_path)


# ── 4.1 註冊 ─────────────────────────────────────────────────────────
def test_all_tools_registered(server):
    from bookrag.mcp.compat import tool_names
    names = set(tool_names(server))
    assert names == EXPECTED_TOOLS, names


def test_server_name(server):
    assert mcp_server.SERVER_NAME == "smart-library"


# ── 4.11 description 必須有防幻覺規則 ────────────────────────────────
@pytest.mark.parametrize("name", sorted(EXPECTED_TOOLS))
def test_anti_hallucination_in_descriptions(name):
    """TASKS 4.11：每個工具嘅 description 都要有防幻覺規則。"""
    desc = mcp_server.describe(name)
    assert desc, name
    if name in ("list_books", "list_sections", "list_chapters",
                "chapter_sections", "due_review"):
        return
    assert "唔准用自己嘅知識補" in desc, desc
    assert "citation" in desc.lower() or "citations" in desc.lower()


def test_all_descriptions_are_non_empty():
    for name in EXPECTED_TOOLS:
        assert mcp_server.describe(name).strip(), name


def test_read_section_description_warns_about_numbers():
    desc = mcp_server.describe("read_section")
    assert "數字" in desc and "藥名" in desc


# ── 9.1 / 9.3 ────────────────────────────────────────────────────────
def test_list_books(db_path):
    from bookrag.retrieve import SearchEngine
    engine = SearchEngine(db_path=db_path)
    res = tools.list_books(engine)
    assert res["count"] == 1
    assert res["books"][0]["book_id"] == "harrisons"
    assert res["books"][0]["section_count"] == 2


def test_list_books_filtered_by_subject(db_path):
    from bookrag.retrieve import SearchEngine
    engine = SearchEngine(db_path=db_path)
    assert tools.list_books(engine, subject="cardiology")["count"] == 1
    assert tools.list_books(engine, subject="neurology")["count"] == 0


def test_list_sections(db_path):
    from bookrag.retrieve import SearchEngine
    engine = SearchEngine(db_path=db_path)
    res = tools.list_sections(engine, "harrisons")
    assert res["found"] is True
    assert len(res["sections"]) == 2
    assert res["sections"][0]["page_start"] == 1201
    assert res["sections"][0]["tables"] == 1
    assert res["sections"][0]["content_type"] == "diagnosis"


def test_list_sections_unknown_book(db_path):
    from bookrag.retrieve import SearchEngine
    engine = SearchEngine(db_path=db_path)
    res = tools.list_sections(engine, "nope")
    assert res["found"] is False and res["note"]


# ── 9.4 read_section（唔需要向量） ────────────────────────────────────
def test_read_section_by_id(db_path, tmp_path):
    from bookrag.retrieve import SearchEngine
    text_file = tmp_path / "s1.md"
    text_file.write_text("# 心衰竭的診斷準則\n\nFramingham 準則內容。", encoding="utf-8")
    conn = sqlite3.connect(db_path)
    conn.execute("UPDATE sections SET path = ? WHERE id = 'harrisons#001'",
                 (str(text_file),))
    conn.commit()
    conn.close()

    engine = SearchEngine(db_path=db_path)
    res = tools.read_section(engine, "harrisons", section_id="harrisons#001")
    assert res["found"] is True
    assert "Framingham" in res["text"]
    assert "哈里遜內科學" in res["citation"]
    assert res["citation"].startswith("《哈里遜內科學》")


def test_read_section_by_match(db_path, tmp_path):
    from bookrag.retrieve import SearchEngine
    text_file = tmp_path / "s2.md"
    text_file.write_text("# 心衰竭的治療與劑量\n\nenalapril 2.5 mg", encoding="utf-8")
    conn = sqlite3.connect(db_path)
    conn.execute("UPDATE sections SET path = ? WHERE id = 'harrisons#002'",
                 (str(text_file),))
    conn.commit()
    conn.close()

    engine = SearchEngine(db_path=db_path)
    res = tools.read_section(engine, "harrisons", match="治療")
    assert res["found"] is True
    assert "enalapril" in res["text"]


def test_read_section_missing_returns_note(db_path):
    from bookrag.retrieve import SearchEngine
    engine = SearchEngine(db_path=db_path)
    res = tools.read_section(engine, "harrisons", match="完全唔存在嘅標題")
    assert res["found"] is False
    assert "list_sections" in res["note"]


# ── 9.5 high_yield：caveat 一定要有 ──────────────────────────────────
def test_high_yield_has_caveat(db_path):
    from bookrag.retrieve import SearchEngine
    engine = SearchEngine(db_path=db_path)
    res = tools.high_yield(engine, subject="cardiology")
    assert "caveat" in res and res["caveat"]
    assert "唔係真實考試分佈" in res["caveat"]
    assert res["method"]
    assert res["topics"], "應該要有 topic"


# ── 9.8 / 9.9 SM-2 ───────────────────────────────────────────────────
def test_record_progress_and_due_review(db_path):
    from bookrag.retrieve import SearchEngine
    engine = SearchEngine(db_path=db_path)

    r1 = tools.record_progress(engine, "Heart Failure", correct=False,
                               subject="cardiology")
    assert r1["attempts"] == 1
    assert r1["accuracy"] == 0.0
    assert r1["interval_days"] == 1.0          # 答錯 → 重設為 1 日

    r2 = tools.record_progress(engine, "Heart Failure", correct=True,
                               subject="cardiology")
    assert r2["attempts"] == 2
    assert r2["accuracy"] == 0.5
    assert r2["interval_days"] == 6.0          # 第一次答對 → 6 日
    assert r2["ease"] <= 2.5

    r3 = tools.record_progress(engine, "Heart Failure", correct=True,
                               subject="cardiology")
    assert r3["interval_days"] > 6.0           # 之後乘 ease

    due = tools.due_review(engine, subject="cardiology")
    assert "summary" in due and due["summary"]
    assert due["tracked_topics"] == 1


def test_due_review_empty(db_path):
    from bookrag.retrieve import SearchEngine
    engine = SearchEngine(db_path=db_path)
    due = tools.due_review(engine)
    assert due["due"] == []
    assert "冇 topic 到期" in due["summary"]


def test_record_progress_requires_topic(db_path):
    from bookrag.retrieve import SearchEngine
    engine = SearchEngine(db_path=db_path)
    with pytest.raises(ValueError):
        tools.record_progress(engine, "  ", correct=True)


# ── 9.6 / 9.7 唔可以自己生成答案 ──────────────────────────────────────
def test_question_sources_hint_forbids_generating(db_path, monkeypatch):
    from bookrag.retrieve import SearchEngine
    engine = SearchEngine(db_path=db_path)
    # 唔行向量路（唔想下載模型）→ 直接 stub
    monkeypatch.setattr(engine, "search",
                        lambda *a, **k: {"found": True, "hits": [], "sections": [],
                                         "query": "x", "note": None})
    res = tools.question_sources(engine, "心衰竭")
    assert "唔會出題" in res["note"] or "唔會出題" in res["hint"]
    assert "citations" in res["hint"]


def test_answer_key_hint_forbids_judging(db_path, monkeypatch):
    from bookrag.retrieve import SearchEngine
    engine = SearchEngine(db_path=db_path)
    monkeypatch.setattr(engine, "search",
                        lambda *a, **k: {"found": True, "hits": [], "sections": [],
                                         "query": "x", "note": None})
    res = tools.answer_key(engine, "心衰竭", "診斷準則係咩？")
    assert "唔准用自己嘅知識判斷對錯" in res["hint"]
