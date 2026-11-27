#!/usr/bin/env python3
"""本地檢索：向量路 + 關鍵字路 → RRF 融合 → parent 展開

設計（全部實測過）：
  - 向量路：numpy 暴力 cosine。26,000 × 512 維 = 41MB，matmul 十幾毫秒
    → 呢個規模唔需要向量資料庫，唔好為咗「用返個 DB」而加依賴
  - 關鍵字路：SQLite FTS5 `trigram` tokenizer（中文必須；unicode61 係 0 命中）
  - 融合：RRF（Reciprocal Rank Fusion），k=60，兩路都有命中的自然加分
  - parent 展開：命中 chunk 之後讀返所屬節嘅完整原文（總結／翻譯用）

用法：
  python query.py "心衰竭嘅診斷準則"
  python query.py "CHA2DS2-VASc" --k 5 --no-expand
  python query.py --interactive
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from pathlib import Path

import numpy as np

DEFAULT_DB = Path(__file__).parent / "index" / "bookrag.db"
RRF_K = 60


class Index:
    def __init__(self, db_path: Path, model_name: str | None = None):
        self.conn = sqlite3.connect(db_path)
        self.conn.row_factory = sqlite3.Row
        row = self.conn.execute("SELECT value FROM index_meta WHERE key='model'").fetchone()
        self.model_name = model_name or (row["value"] if row else "BAAI/bge-small-zh-v1.5")
        self._model = None
        self._ids: list[str] | None = None
        self._mat: np.ndarray | None = None

    @property
    def model(self):
        if self._model is None:
            from fastembed import TextEmbedding
            self._model = TextEmbedding(self.model_name)
        return self._model

    def _vectors(self) -> tuple[list[str], np.ndarray]:
        if self._mat is None:
            rows = self.conn.execute(
                "SELECT id, vec FROM chunks WHERE vec IS NOT NULL").fetchall()
            self._ids = [r["id"] for r in rows]
            mat = np.vstack([np.frombuffer(r["vec"], dtype=np.float32) for r in rows])
            self._mat = mat / np.linalg.norm(mat, axis=1, keepdims=True)
        return self._ids, self._mat

    def vector_search(self, query: str, k: int, book_id: str | None = None) -> list[tuple[str, float]]:
        ids, mat = self._vectors()
        q = np.asarray(next(self.model.embed([query])), dtype=np.float32)
        q = q / np.linalg.norm(q)
        scores = mat @ q
        if book_id:
            allowed = {r["id"] for r in self.conn.execute(
                "SELECT id FROM chunks WHERE book_id=?", (book_id,))}
            mask = np.array([i in allowed for i in ids])
            scores = np.where(mask, scores, -np.inf)
        top = np.argpartition(-scores, min(k, len(scores) - 1))[:k]
        top = top[np.argsort(-scores[top])]
        return [(ids[i], float(scores[i])) for i in top]

    def keyword_search(self, query: str, k: int, book_id: str | None = None) -> list[tuple[str, float]]:
        """逐個詞查再合併，按命中詞數排序。

        ⚠️ 唔可以整句當一個短語 match —— 「尚皮耶 波岡斯 川普」唔會連續出現，
           當短語處理會變成 0 命中（實測踩過）。
        FTS5 trigram 需要 ≥3 個字元；短詞退回 LIKE。
        """
        terms = [t for t in re.split(r"[\s,，、;；]+", query.strip()) if t]
        if not terms:
            return []
        scored: dict[str, int] = {}
        for term in terms:
            term = term.strip('"\'')
            if not term:
                continue
            try:
                if len(term) >= 3:
                    sql = ("SELECT f.chunk_id AS id FROM chunks_fts f "
                           "JOIN chunks c ON c.id = f.chunk_id WHERE chunks_fts MATCH ?")
                    params: list = [f'"{term}"']
                else:
                    sql = "SELECT c.id FROM chunks c WHERE c.text LIKE ?"
                    params = [f"%{term}%"]
                if book_id:
                    sql += " AND c.book_id = ?"
                    params.append(book_id)
                sql += " LIMIT ?"
                params.append(k * 4)
                rows = self.conn.execute(sql, params).fetchall()
            except sqlite3.OperationalError:
                rows = self.conn.execute(
                    "SELECT id FROM chunks WHERE text LIKE ? LIMIT ?",
                    (f"%{term}%", k * 4)).fetchall()
            for r in rows:
                scored[r["id"]] = scored.get(r["id"], 0) + 1
        return sorted(scored.items(), key=lambda x: -x[1])[:k]

    def search(self, query: str, k: int = 8, book_id: str | None = None,
               pool: int = 40) -> list[dict]:
        vec = self.vector_search(query, pool, book_id)
        kw = self.keyword_search(query, pool, book_id)

        fused: dict[str, float] = {}
        detail: dict[str, dict] = {}
        for rank, (cid, score) in enumerate(vec, 1):
            fused[cid] = fused.get(cid, 0) + 1 / (RRF_K + rank)
            detail.setdefault(cid, {})["vec_rank"] = rank
            detail[cid]["vec_score"] = round(score, 4)
        for rank, (cid, _) in enumerate(kw, 1):
            fused[cid] = fused.get(cid, 0) + 1 / (RRF_K + rank)
            detail.setdefault(cid, {})["kw_rank"] = rank

        ranked = sorted(fused.items(), key=lambda x: -x[1])[:k]
        out = []
        for cid, score in ranked:
            row = self.conn.execute(
                "SELECT c.id, c.text, c.has_table, c.section_id, c.book_id, "
                "       s.title AS section_title, s.path "
                "FROM chunks c JOIN sections s ON s.id = c.section_id "
                "WHERE c.id = ?", (cid,)).fetchone()
            b = self.conn.execute("SELECT title FROM books WHERE id=?",
                                  (row["book_id"],)).fetchone()
            out.append({
                "chunk_id": cid, "rrf": round(score, 5),
                "book": b["title"] if b else row["book_id"],
                "section": row["section_title"], "section_id": row["section_id"],
                "has_table": bool(row["has_table"]),
                "both_routes": "vec_rank" in detail[cid] and "kw_rank" in detail[cid],
                **detail[cid],
                "text": row["text"],
            })
        return out

    def read_section(self, section_id: str) -> dict | None:
        row = self.conn.execute(
            "SELECT s.*, b.title AS book_title FROM sections s "
            "JOIN books b ON b.id = s.book_id WHERE s.id = ?", (section_id,)).fetchone()
        if not row:
            return None
        text = Path(row["path"]).read_text(encoding="utf-8") if Path(row["path"]).exists() else ""
        return {"section_id": section_id, "title": row["title"],
                "book": row["book_title"], "ordinal": row["ordinal"],
                "chars": row["char_count"], "tables": row["table_count"], "text": text}

    def list_books(self) -> list[dict]:
        return [dict(r) for r in self.conn.execute(
            "SELECT id, title, section_count, chunk_count, chars, model FROM books "
            "ORDER BY title")]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("query", nargs="?", help="查詢字串")
    ap.add_argument("--db", type=Path, default=DEFAULT_DB)
    ap.add_argument("--k", type=int, default=5)
    ap.add_argument("--book", help="只喺呢本書搵（book_id）")
    ap.add_argument("--no-expand", action="store_true", help="唔展開 parent 原文")
    ap.add_argument("--books", action="store_true", help="列出書庫")
    ap.add_argument("--interactive", action="store_true")
    args = ap.parse_args()

    idx = Index(args.db)

    if args.books:
        for b in idx.list_books():
            print(f"{b['id'][:44]:<46}{b['section_count']:>6} 節 "
                  f"{b['chunk_count']:>7} chunk {b['chars']:>12,} 字")
        return 0

    def run(q: str) -> None:
        hits = idx.search(q, k=args.k, book_id=args.book)
        if not hits:
            print("書庫入面搵唔到相關內容。")
            return
        for i, h in enumerate(hits, 1):
            flags = []
            if h.get("vec_rank"):
                flags.append(f"向量#{h['vec_rank']}")
            if h.get("kw_rank"):
                flags.append(f"關鍵字#{h['kw_rank']}")
            if h["both_routes"]:
                flags.append("兩路都中")
            if h["has_table"]:
                flags.append("含表格")
            print(f"\n[{i}] RRF {h['rrf']}  ({' · '.join(flags)})")
            print(f"    《{h['book']}》> {h['section']}")
            print(f"    {h['text'][:220].replace(chr(10), ' ')}…")
        if not args.no_expand:
            secs = {h["section_id"]: h["section"] for h in hits}
            print(f"\n{'='*70}\nparent 展開（{len(secs)} 節完整原文，供總結／翻譯用）")
            for sid, name in secs.items():
                sec = idx.read_section(sid)
                print(f"  · {name} — {sec['chars']:,} 字 · {sec['tables']} 個表格")

    if args.interactive:
        print("輸入查詢（Ctrl-C 離開）")
        while True:
            try:
                run(input("\n> ").strip())
            except (EOFError, KeyboardInterrupt):
                print()
                break
    elif args.query:
        run(args.query)
    else:
        print(__doc__)
    return 0


if __name__ == "__main__":
    sys.exit(main())
