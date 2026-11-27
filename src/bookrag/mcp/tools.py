"""9 個 MCP 工具嘅實作（§9）。

**全部工具都係「檢索 + 狀態」，冇一個會生成文字。** 呢個係刻意嘅。
呢個模組係純函數，方便測試；`server.py` 負責註冊同寫 description。
"""
from __future__ import annotations

import sqlite3

from ..retrieve import SearchEngine
from ..retrieve.highyield import high_yield as _high_yield
from ..tutor import due_review as _due_review
from ..tutor import progress_overview, record_progress as _record_progress

# 出題／批改用嘅 hint（唔准自己生成答案）
QUESTION_HINT = ("請根據以上原文出題。每題必須附 citations，冇引用嘅題目要丟棄。"
                 "出完題之後應該呼叫 record_progress 記錄。")
ANSWER_HINT = ("請對照以上原文評分，指出遺漏點，並附 citations。"
               "唔准用自己嘅知識判斷對錯。")
READ_HINT = "以上係原文。唔可以改寫原文嘅數字同藥名。"


def _trim_hit(h: dict) -> dict:
    return {
        "chunk_id": h["chunk_id"],
        "score": h["score"],
        "text": h["text"],
        "both_routes": h["both_routes"],
        "has_table": h["has_table"],
        "citation": h["citation"],
    }


def _trim_section(s: dict) -> dict:
    return {
        "section_id": s["section_id"],
        "title": s["title"],
        "citation": s["citation"],
        "text": s["text"],
        "chars": s["chars"],
        "tables": s["tables"],
        "truncated": s.get("truncated", False),
        "parts": s.get("parts", 1),
    }


# ── 9.1 ───────────────────────────────────────────────────────────────
def list_books(engine: SearchEngine, subject: str | None = None) -> dict:
    books = engine.list_books(subject)
    return {"books": books, "count": len(books),
            "note": None if books else "書庫係空嘅。請先加入書本。"}


# ── 9.2 ───────────────────────────────────────────────────────────────
def search_book(engine: SearchEngine, query: str, book_id: str | None = None,
                subject: str | None = None, k: int = 8) -> dict:
    res = engine.search(query, k=k, book_id=book_id, subject=subject)
    return {
        "found": res["found"],
        "query": res.get("query"),
        "hits": [_trim_hit(h) for h in res["hits"]],
        "sections": [_trim_section(s) for s in res["sections"]],
        "note": res.get("note"),
    }


# ── 9.3 ───────────────────────────────────────────────────────────────
def list_sections(engine: SearchEngine, book_id: str) -> dict:
    res = engine.list_sections(book_id)
    if not res:
        return {"found": False, "book_id": book_id, "sections": [],
                "note": f"書庫入面搵唔到書 id「{book_id}」。可以用 list_books 睇下。"}
    return {"found": True, "book_id": res["book_id"], "title": res["title"],
            "subject": res["subject"], "sections": res["sections"], "note": None}


# ── 9.3b ──────────────────────────────────────────────────────────────
def list_chapters(engine: SearchEngine, book_id: str,
                  include_toc: bool = False) -> dict:
    """書嘅章節清單（~57 章），比 list_sections（~2,360 節）實用得多。"""
    res = engine.list_chapters(book_id, include_toc=include_toc)
    if not res:
        return {"found": False, "book_id": book_id, "chapters": [],
                "note": f"書庫入面搵唔到書 id「{book_id}」。可以用 list_books 睇下。"}
    out = {"found": True, **res}
    out.setdefault("note", None)
    return out


def chapter_sections(engine: SearchEngine, book_id: str, chapter_idx: int) -> dict:
    """一章之內嘅所有節（配合 list_chapters 用）。"""
    res = engine.chapter_sections(book_id, chapter_idx)
    if not res:
        return {"found": False, "book_id": book_id, "chapter_idx": chapter_idx,
                "sections": [],
                "note": "搵唔到呢一章。可以用 list_chapters 睇下章號。"}
    return {"found": True, **res, "note": None}


# ── 9.4 ───────────────────────────────────────────────────────────────
def read_section(engine: SearchEngine, book_id: str,
                 section_id: str | None = None, match: str | None = None,
                 part: int = 1) -> dict:
    sec = None
    if section_id:
        sec = engine.read_section(section_id, part)
    elif match:
        found = engine.find_section(book_id, match)
        if found:
            sec = engine.read_section(found["section_id"], part)
    else:
        return {"found": False, "note": "要提供 section_id 或者 match 其中一個。"}

    if not sec:
        return {"found": False, "book_id": book_id, "note":
                "搵唔到呢一節。可以用 list_sections 睇下書嘅目錄。"}

    out = {
        "found": True,
        "section_id": sec["section_id"],
        "title": sec["title"],
        "citation": sec["citation"],
        "text": sec["text"],
        "chars": sec["chars"],
        "tables": sec["tables"],
        "truncated": sec["truncated"],
        "parts": sec["parts"],
        "part": sec["part"],
        "hint": READ_HINT,
        "note": None,
    }
    if sec["truncated"]:
        out["note"] = (f"呢一節太長（{sec['chars']:,} 字），已分 {sec['parts']} 段，"
                       f"而家係第 {sec['part']} 段。要睇下一段就再叫一次，part="
                       f"{sec['part'] + 1}。")
    return out


# ── 9.5 ───────────────────────────────────────────────────────────────
def high_yield(engine: SearchEngine, subject: str | None = None,
               book_id: str | None = None, top_n: int = 20) -> dict:
    res = _high_yield(engine.conn, subject=subject, book_id=book_id, top_n=top_n)
    for t in res.get("topics", []):
        t.pop("section_ids", None)
    return res


# ── 9.6 ───────────────────────────────────────────────────────────────
def question_sources(engine: SearchEngine, topic: str, qtype: str = "mcq",
                     n: int = 5, subject: str | None = None,
                     book_id: str | None = None) -> dict:
    res = engine.search(topic, k=max(n, 5), book_id=book_id, subject=subject)
    if not res["found"]:
        return {"found": False, "topic": topic, "qtype": qtype, "sources": [],
                "hint": QUESTION_HINT,
                "note": "書庫入面搵唔到呢個 topic 嘅原文，唔可以出題。"}
    return {
        "found": True,
        "topic": topic,
        "qtype": qtype,
        "n": n,
        "sources": [_trim_section(s) for s in res["sections"]],
        "hint": QUESTION_HINT,
        "note": "呢個工具唔會出題，只提供原文素材。",
    }


# ── 9.7 ───────────────────────────────────────────────────────────────
def answer_key(engine: SearchEngine, topic: str, question: str,
               user_answer: str | None = None, subject: str | None = None) -> dict:
    query = f"{topic} {question}".strip()
    res = engine.search(query, k=5, subject=subject)
    if not res["found"]:
        return {"found": False, "sources": [], "hint": ANSWER_HINT,
                "note": "書庫入面搵唔到可以對照嘅原文，唔可以判斷對錯。"}

    sources = []
    for s in res["sections"]:
        sources.append({"citation": s["citation"], "text": s["text"],
                        "chars": s["chars"], "tables": s["tables"]})
    for h in res["hits"][:3]:
        sources.append({"citation": h["citation"], "text": h["text"],
                        "chars": len(h["text"]), "tables": int(h["has_table"])})
    return {"found": True, "topic": topic, "question": question,
            "user_answer": user_answer, "sources": sources, "hint": ANSWER_HINT,
            "note": None}


# ── 9.8 ───────────────────────────────────────────────────────────────
def record_progress(engine: SearchEngine, topic: str, correct: bool,
                    subject: str = "", quality: int | None = None,
                    notes: str | None = None) -> dict:
    return _record_progress(engine.conn, topic=topic, correct=correct,
                            subject=subject, quality=quality, notes=notes)


# ── 9.9 ───────────────────────────────────────────────────────────────
def due_review(engine: SearchEngine, subject: str | None = None,
               limit: int = 10) -> dict:
    return _due_review(engine.conn, subject=subject, limit=limit)


def progress_overview(engine: SearchEngine, subject: str | None = None,
                      limit: int = 50) -> list[dict]:
    return progress_overview(engine.conn, subject=subject, limit=limit)


__all__ = [
    "list_books", "search_book", "list_sections", "list_chapters",
    "chapter_sections", "read_section", "high_yield",
    "question_sources", "answer_key", "record_progress", "due_review",
    "progress_overview", "QUESTION_HINT", "ANSWER_HINT", "READ_HINT",
]
