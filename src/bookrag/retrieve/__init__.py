"""檢索層：向量 + 關鍵字 → RRF → parent 展開（§8）。

    SearchEngine 係 MCP 工具同 GUI 共用嘅唯一入口。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

from .. import config, db
from ..cite import cite_row
from ..utils import human_size, normalize_query
from .expand import expand_sections, find_section_by_match, read_section
from .fuse import reciprocal_rank_fusion, routes_agreed
from .keyword import keyword_search
from .vector import VectorIndex

ROUTE_NAMES = ["vec", "kw"]


class SearchEngine:
    """混合檢索引擎。"""

    def __init__(self, conn: sqlite3.Connection | None = None,
                 db_path: Path | None = None, model_name: str | None = None):
        self._own_conn = conn is None
        self.conn = conn or db.get_conn(db_path)
        self.model_name = model_name or db.get_meta(self.conn, "model") \
            or config.DEFAULT_MODEL
        self.vector = VectorIndex(self.conn, self.model_name)
        self._chunk_count: int | None = None

    def close(self) -> None:
        if self._own_conn:
            self.conn.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def reload(self) -> None:
        """索引改動之後清快取。"""
        self.vector.reload()
        self._chunk_count = None

    def _maybe_reload(self) -> None:
        """GUI（另一個 process）改動過索引就自動重新載入向量。

        用 chunk 總數做版本號 —— count(*) 喺 26k 行都只係幾毫秒。
        """
        try:
            n = self.conn.execute("SELECT count(*) FROM chunks").fetchone()[0]
        except sqlite3.OperationalError:
            return
        if self._chunk_count is None:
            self._chunk_count = n
            return
        if n != self._chunk_count:
            self._chunk_count = n
            self.vector.reload()
            self.model_name = db.get_meta(self.conn, "model") or self.model_name
            self.vector.model_name = self.model_name

    # ── 核心檢索（§8） ────────────────────────────────────────────────
    def search(self, query: str, k: int | None = None,
               book_id: str | None = None, subject: str | None = None,
               pool: int | None = None, expand: bool = True) -> dict:
        k = k or config.DEFAULT_TOP_K
        pool = pool or config.POOL_SIZE
        q = normalize_query(query)
        self._maybe_reload()

        if not q or len(q) < config.MIN_QUERY_CHARS:
            return {"found": False, "hits": [], "sections": [], "query": q,
                    "note": "請輸入多少少字先搵得到。"}

        if not self.conn.execute(
                "SELECT 1 FROM books WHERE status = 'ready' LIMIT 1").fetchone():
            return {"found": False, "hits": [], "sections": [], "query": q,
                    "note": "書庫係空嘅。請先加入書本。"}

        # 科目過濾：一個科目可能有好幾本書 → 要用 book_ids 一齊過濾
        book_ids: set[str] | None = None
        if subject and not book_id:
            book_ids = {r["id"] for r in self.conn.execute(
                "SELECT id FROM books WHERE subject = ?", (subject,))}
            if not book_ids:
                return {"found": False, "hits": [], "sections": [], "query": q,
                        "note": f"書庫入面冇「{subject}」呢個科目嘅書。"}

        vec_hits = [(c, s) for c, s in self.vector.search(q, pool, book_id, book_ids)
                    if s >= config.MIN_VEC_SCORE]
        kw_hits = keyword_search(self.conn, q, pool, book_id, book_ids)

        fused, detail = reciprocal_rank_fusion({"vec": vec_hits, "kw": kw_hits})
        top = fused[:k]

        hits: list[dict] = []
        for cid, score in top:
            row = self.conn.execute(
                "SELECT c.id, c.text, c.has_table, c.section_id, c.book_id, "
                "       s.title AS section_title, s.chapter, s.page_start, s.page_end, "
                "       s.content_type, b.title AS book_title "
                "FROM chunks c "
                "JOIN sections s ON s.id = c.section_id "
                "JOIN books b ON b.id = c.book_id WHERE c.id = ?", (cid,)).fetchone()
            if not row:
                continue
            d = detail.get(cid, {})
            hits.append({
                "chunk_id": cid,
                "score": round(score, 5),
                "text": row["text"],
                "has_table": bool(row["has_table"]),
                "both_routes": routes_agreed(d, ROUTE_NAMES),
                "vec_rank": d.get("vec_rank"),
                "kw_rank": d.get("kw_rank"),
                "vec_score": d.get("vec_score"),
                "section_id": row["section_id"],
                "section_title": row["section_title"],
                "content_type": row["content_type"],
                "citation": cite_row(row["book_title"], {
                    "title": row["section_title"],
                    "chapter": row["chapter"],
                    "page_start": row["page_start"],
                    "page_end": row["page_end"],
                }),
            })

        if not hits:
            # ⚠️ 唔可以「搵唔到都照回一堆嘢」—— WorkBuddy 會以為真係搵到。
            return {"found": False, "hits": [], "sections": [], "query": q,
                    "note": "書庫入面搵唔到相關內容。"
                            "可以試下換關鍵字，或者用 list_sections 睇下書嘅結構。"}

        sections = expand_sections(
            self.conn, [h["section_id"] for h in hits]) if expand else []
        return {"found": True, "hits": hits, "sections": sections,
                "query": q, "note": None}

    # ── 書庫 ──────────────────────────────────────────────────────────
    def list_books(self, subject: str | None = None) -> list[dict]:
        sql = ("SELECT id, title, subject, author, source_format, page_count, "
               "section_count, chunk_count, chars, status, error, indexed_at "
               "FROM books")
        params: list = []
        if subject:
            sql += " WHERE subject = ?"
            params.append(subject)
        sql += " ORDER BY title"
        out = []
        for r in self.conn.execute(sql, params):
            d = dict(r)
            d["book_id"] = d.pop("id")
            out.append(d)
        return out

    def get_book(self, book_id: str) -> dict | None:
        row = self.conn.execute("SELECT * FROM books WHERE id = ?",
                                (book_id,)).fetchone()
        return dict(row) if row else None

    def list_sections(self, book_id: str) -> dict | None:
        book = self.get_book(book_id)
        if not book:
            return None
        rows = self.conn.execute(
            "SELECT id, ordinal, title, level, chapter, page_start, page_end, "
            "       content_type, char_count, table_count "
            "FROM sections WHERE book_id = ? ORDER BY ordinal", (book_id,))
        sections = []
        for r in rows:
            d = dict(r)
            d["section_id"] = d.pop("id")
            d["chars"] = d.pop("char_count")
            d["tables"] = d.pop("table_count")
            d["citation"] = cite_row(book["title"], d)
            sections.append(d)
        return {"book_id": book_id, "title": book["title"],
                "subject": book["subject"], "sections": sections}

    # ── 章節結構（§7.4） ──────────────────────────────────────────────
    def list_chapters(self, book_id: str, include_toc: bool = False) -> dict | None:
        """書嘅章節清單（權威結構，唔使讀 PDF）。

        ⚠️ `list_sections` 會回全部 2,360 節（太長），呢個只回 ~57 章。
        """
        book = self.get_book(book_id)
        if not book:
            return None
        chapters = []
        for r in self.conn.execute(
                "SELECT idx, number, title, page_start, page_end, has_key_points"
                " FROM book_chapters WHERE book_id = ? ORDER BY idx", (book_id,)):
            d = dict(r)
            d["label"] = (f"Ch.{d['number']} {d['title']}" if d["number"]
                          else d["title"])
            d["has_key_points"] = bool(d["has_key_points"])
            chapters.append(d)
        out = {"book_id": book_id, "title": book["title"],
               "count": len(chapters), "chapters": chapters}
        if include_toc:
            out["toc"] = [
                {"level": r["level"], "title": r["title"], "page": r["page"]}
                for r in self.conn.execute(
                    "SELECT level, title, page FROM book_toc"
                    " WHERE book_id = ? ORDER BY ordinal", (book_id,))]
        if not chapters:
            out["note"] = ("呢本書冇章節結構資料（可能係非 PDF 格式，"
                           "或者加入時未支援）。可以用 list_sections 睇目錄。")
        return out

    def chapter_sections(self, book_id: str, chapter_idx: int) -> dict | None:
        """一章之內嘅所有節（用嚟逐章深入）。"""
        book = self.get_book(book_id)
        if not book:
            return None
        row = self.conn.execute(
            "SELECT * FROM book_chapters WHERE book_id = ? AND idx = ?",
            (book_id, chapter_idx)).fetchone()
        if not row:
            return None
        ch = dict(row)
        ch["label"] = f"Ch.{ch['number']} {ch['title']}" if ch["number"] else ch["title"]
        sections = []
        for r in self.conn.execute(
                "SELECT id, ordinal, title, page_start, page_end, content_type,"
                " char_count, table_count FROM sections"
                " WHERE book_id = ? AND page_start >= ? AND page_start <= ?"
                " ORDER BY ordinal", (book_id, ch["page_start"], ch["page_end"])):
            d = dict(r)
            d["section_id"] = d.pop("id")
            d["chars"] = d.pop("char_count")
            d["tables"] = d.pop("table_count")
            d["citation"] = cite_row(book["title"], d)
            sections.append(d)
        return {"book_id": book_id, "title": book["title"], "chapter": ch,
                "sections": sections}

    def read_section(self, section_id: str, part: int = 1) -> dict | None:
        return read_section(self.conn, section_id, part)

    def find_section(self, book_id: str, match: str) -> dict | None:
        return find_section_by_match(self.conn, book_id, match)

    # ── 統計 ──────────────────────────────────────────────────────────
    def stats(self) -> dict:
        n_books = self.conn.execute("SELECT count(*) FROM books").fetchone()[0]
        n_ready = self.conn.execute(
            "SELECT count(*) FROM books WHERE status='ready'").fetchone()[0]
        n_sections = self.conn.execute("SELECT count(*) FROM sections").fetchone()[0]
        n_chunks = self.conn.execute("SELECT count(*) FROM chunks").fetchone()[0]
        chars = self.conn.execute("SELECT coalesce(sum(chars),0) FROM books").fetchone()[0]
        size = config.DB_PATH.stat().st_size if config.DB_PATH.exists() else 0
        due = self.conn.execute(
            "SELECT count(*) FROM progress WHERE due_at IS NOT NULL "
            "AND due_at <= ?", (int(__import__("time").time()),)).fetchone()[0]
        return {"books": n_books, "books_ready": n_ready, "sections": n_sections,
                "chunks": n_chunks, "chars": chars, "db_bytes": size,
                "db_size": human_size(size), "model": self.model_name,
                "due_reviews": due}


def open_engine(db_path: Path | None = None) -> SearchEngine:
    return SearchEngine(db_path=db_path)
