"""Parent 展開（§8 步驟 5–6）。

命中 chunk 之後，讀返所屬節嘅**完整原文**（parent），餵俾 LLM 做總結／翻譯。
最多取 MAX_SECTIONS 節，每節超過 MAX_SECTION_CHARS 字就分 part。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

from .. import config
from ..cite import cite_row


def read_section(conn: sqlite3.Connection, section_id: str,
                 part: int = 1) -> dict | None:
    """讀一節嘅完整原文。太長會分 part 回傳。"""
    row = conn.execute(
        "SELECT s.*, b.title AS book_title FROM sections s "
        "JOIN books b ON b.id = s.book_id WHERE s.id = ?", (section_id,)).fetchone()
    if not row:
        return None

    path = Path(row["path"])
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    total = len(text)
    limit = config.MAX_SECTION_CHARS
    truncated = total > limit
    parts = (total + limit - 1) // limit if limit else 1
    part = max(1, min(part, parts))
    if truncated:
        text = text[(part - 1) * limit: part * limit]

    return {
        "section_id": section_id,
        "title": row["title"],
        "book": row["book_title"],
        "book_id": row["book_id"],
        "ordinal": row["ordinal"],
        "chapter": row["chapter"],
        "content_type": row["content_type"],
        "page_start": row["page_start"],
        "page_end": row["page_end"],
        "citation": cite_row(row["book_title"], dict(row)),
        "chars": total,
        "tables": row["table_count"] or 0,
        "truncated": truncated,
        "parts": parts,
        "part": part,
        "text": text,
    }


def expand_sections(conn: sqlite3.Connection, section_ids: list[str],
                    max_sections: int | None = None) -> list[dict]:
    """按出現次序展開最多 max_sections 節（去重）。"""
    max_sections = max_sections or config.MAX_SECTIONS
    seen: list[str] = []
    for sid in section_ids:
        if sid and sid not in seen:
            seen.append(sid)
        if len(seen) >= max_sections:
            break
    out: list[dict] = []
    for sid in seen:
        sec = read_section(conn, sid)
        if sec:
            out.append(sec)
    return out


def find_section_by_match(conn: sqlite3.Connection, book_id: str,
                          match: str) -> dict | None:
    """用關鍵字喺一本書嘅目錄入面搵最似嘅一節（§9.4 嘅 `match` 參數）。"""
    rows = conn.execute(
        "SELECT id, title FROM sections WHERE book_id = ? ORDER BY ordinal",
        (book_id,)).fetchall()
    if not rows:
        return None
    needle = (match or "").strip().lower()
    if not needle:
        return None

    exact = [r for r in rows if r["title"].lower() == needle]
    if exact:
        return read_section(conn, exact[0]["id"])
    contains = [r for r in rows if needle in r["title"].lower()]
    if contains:
        return read_section(conn, contains[0]["id"])
    # 逐字元重疊度（應付中英夾雜／簡繁差異）
    def score(title: str) -> float:
        t = title.lower()
        return len(set(needle) & set(t)) / max(1, len(set(needle)))
    best = max(rows, key=lambda r: score(r["title"]))
    return read_section(conn, best["id"]) if score(best["title"]) > 0.4 else None
