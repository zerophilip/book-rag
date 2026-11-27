#!/usr/bin/env python3
"""本地索引建立器：markdown → 切塊 → 嵌入 → SQLite（FTS5 + 向量）

設計要點（全部實測過）：
  - **零伺服器、零 Ollama**：只用 fastembed（CPU）+ numpy + stdlib sqlite3
  - 向量用 SQLite BLOB 存 float32；搜尋用 numpy 暴力 cosine
    （26,000 × 512 維 = 53MB，matmul 十幾毫秒 → 呢個規模唔需要向量資料庫）
  - 中文全文檢索**必須**用 FTS5 `trigram` tokenizer
    （預設 unicode61 會把成句中文當一個 token，搜「診斷準則」係 0 命中）
  - parent-child：section = parent（原文），chunk = child（檢索單位）
  - 表格係原子嘅：一個表格永遠唔會被切開

用法：
  python build_index.py                       # 建立索引（增量）
  python build_index.py --rebuild             # 砍掉重練
  python build_index.py --model <model_name>  # 換嵌入模型
  python build_index.py --list-models         # 睇有咩模型可以揀
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
import time
from pathlib import Path

import numpy as np

DEFAULT_MODEL = "BAAI/bge-small-zh-v1.5"
TARGET_CHARS = 700      # 目標 chunk 大細（中文約 500 token）
OVERLAP_CHARS = 120     # 重疊，避免答案被切斷
BATCH_EMBED = 256       # 每次交幾多條俾嵌入器（外層 buffer，控制 commit 頻率）
EMBED_BATCH_SIZE = 16   # ⚠️ 真正影響記憶體嘅參數。實測（bge-small-zh，512 token）：
                        #    bs=8 → 448MB / 105 條每秒
                        #    bs=16 → 710MB / 107 條每秒
                        #    bs=128 → 3.3GB / 96 條每秒
                        #    速度一樣，但記憶體差 7 倍 → 用 16。
                        #    默認值 256 會令峰值衝到 7GB 而被 OOM kill。
SKIP_PATTERN = re.compile(r"^(\d+-)?(目錄|目录|toc|contents)\.md$|^_全書\.md$", re.I)

SCHEMA = """
CREATE TABLE IF NOT EXISTS books (
  id TEXT PRIMARY KEY, title TEXT, subject TEXT, source TEXT,
  section_count INTEGER DEFAULT 0, chunk_count INTEGER DEFAULT 0,
  chars INTEGER DEFAULT 0, model TEXT, created_at INTEGER
);
CREATE TABLE IF NOT EXISTS sections (
  id TEXT PRIMARY KEY, book_id TEXT NOT NULL, ordinal INTEGER NOT NULL,
  title TEXT, char_count INTEGER, table_count INTEGER, path TEXT
);
CREATE TABLE IF NOT EXISTS chunks (
  id TEXT PRIMARY KEY, section_id TEXT NOT NULL, book_id TEXT NOT NULL,
  ordinal INTEGER NOT NULL, text TEXT NOT NULL, chars INTEGER,
  has_table INTEGER DEFAULT 0, vec BLOB
);
CREATE INDEX IF NOT EXISTS idx_sections_book ON sections(book_id, ordinal);
CREATE INDEX IF NOT EXISTS idx_chunks_section ON chunks(section_id);
CREATE INDEX IF NOT EXISTS idx_chunks_book ON chunks(book_id);
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
  text, chunk_id UNINDEXED, tokenize='trigram'
);
CREATE TABLE IF NOT EXISTS index_meta (key TEXT PRIMARY KEY, value TEXT);
"""


def slugify(name: str, limit: int = 60) -> str:
    name = re.sub(r'[\\/:*?"<>|\r\n\t]', " ", name)
    return (re.sub(r"\s+", " ", name).strip(" .")[:limit].rstrip() or "untitled")


def split_blocks(text: str) -> list[tuple[str, str]]:
    """切成 block；表格區塊標記為 'table'（之後唔可以切開）。"""
    blocks: list[tuple[str, str]] = []
    buf: list[str] = []
    in_table = False

    def flush(kind: str) -> None:
        nonlocal buf
        body = "\n".join(buf).strip()
        if body:
            blocks.append((kind, body))
        buf = []

    for line in text.split("\n"):
        stripped = line.strip()
        is_row = stripped.startswith("|") and stripped.endswith("|") and len(stripped) > 1
        if is_row and not in_table:
            flush("text")
            in_table = True
        elif not is_row and in_table:
            flush("table")
            in_table = False
        buf.append(line)
    flush("table" if in_table else "text")
    return blocks


def chunk_text(text: str, target: int = TARGET_CHARS, overlap: int = OVERLAP_CHARS) -> list[dict]:
    """把一節切成 chunk。表格永遠獨立成 chunk，唔會被切開。"""
    blocks = split_blocks(text)
    chunks: list[dict] = []
    buf: list[str] = []
    size = 0

    def emit(has_table: bool) -> None:
        nonlocal buf, size
        body = "\n\n".join(buf).strip()
        if body:
            chunks.append({"text": body, "chars": len(body), "has_table": has_table})
        buf, size = [], 0

    for kind, body in blocks:
        if kind == "table":
            # 表格獨立成 chunk（除非太細，就同上下文併埋）
            if size and size + len(body) > target * 1.6:
                emit(False)
            buf.append(body)
            size += len(body)
            emit(True)
            continue

        paragraphs = [p for p in body.split("\n\n") if p.strip()]
        for para in paragraphs:
            if size and size + len(para) > target:
                tail = "\n\n".join(buf)[-overlap:] if overlap else ""
                emit(False)
                if tail.strip():
                    buf.append(tail)
                    size = len(tail)
            buf.append(para)
            size += len(para)
    emit(False)
    return chunks


def load_sections(book_dir: Path) -> list[dict]:
    """一本書嘅節 = 一個 .md 檔（轉換器已經按章節切好）。"""
    out = []
    files = sorted(p for p in book_dir.glob("*.md") if not SKIP_PATTERN.match(p.name))
    if not files:
        # 只有合併檔嘅書（例如純 TXT 來源，冇逐節檔案）→ 就用 _全書.md
        files = [p for p in sorted(book_dir.glob("*.md")) if p.name == "_全書.md"]
    for i, path in enumerate(files, 1):
        text = path.read_text(encoding="utf-8").strip()
        if not text:
            continue
        first = text.split("\n", 1)[0]
        title = re.sub(r"^#+\s*", "", first).strip() or path.stem
        table_rows = sum(1 for ln in text.split("\n")
                         if ln.strip().startswith("|") and ln.strip().endswith("|"))
        out.append({"ordinal": i, "title": title, "path": str(path),
                    "text": text, "chars": len(text),
                    "table_count": table_rows // 3 if table_rows >= 3 else 0})
    return out


def build(library: Path, db_path: Path, model_name: str, rebuild: bool) -> None:
    from fastembed import TextEmbedding

    db_path.parent.mkdir(parents=True, exist_ok=True)
    if rebuild and db_path.exists():
        db_path.unlink()
    conn = sqlite3.connect(db_path)
    conn.executescript(SCHEMA)

    done = {r[0] for r in conn.execute("SELECT id FROM books")}
    book_dirs = sorted(d for d in library.iterdir() if d.is_dir())

    t_model = time.time()
    model = TextEmbedding(model_name)
    print(f"模型 {model_name} 載入完成（{time.time()-t_model:.1f}s）\n")

    total_chunks = total_chars = 0
    t_all = time.time()

    for book_dir in book_dirs:
        book_id = slugify(book_dir.name, 50)
        if book_id in done and not rebuild:
            print(f"⏭  {book_id}（已索引，用 --rebuild 重做）")
            continue

        sections = load_sections(book_dir)
        if not sections:
            continue

        conn.execute("DELETE FROM chunks WHERE book_id=?", (book_id,))
        conn.execute("DELETE FROM sections WHERE book_id=?", (book_id,))
        conn.execute("DELETE FROM chunks_fts WHERE chunk_id LIKE ?", (f"{book_id}#%",))

        for sec in sections:
            sec_id = f"{book_id}#{sec['ordinal']:03d}"
            conn.execute(
                "INSERT OR REPLACE INTO sections VALUES (?,?,?,?,?,?,?)",
                (sec_id, book_id, sec["ordinal"], sec["title"], sec["chars"],
                 sec["table_count"], sec["path"]))

        # 分批：切塊 → 嵌入 → 寫入 → commit。一次過做會爆記憶體
        # （實測：5M 字嘅書，單一 transaction 內建 trigram 索引會被 SIGKILL）
        t0 = time.time()
        n_chunks = 0
        buffer: list[tuple] = []

        def flush() -> None:
            nonlocal buffer, n_chunks
            if not buffer:
                return
            vectors = list(model.embed([row[4] for row in buffer],
                                      batch_size=EMBED_BATCH_SIZE))
            for row, vec in zip(buffer, vectors):
                conn.execute(
                    "INSERT OR REPLACE INTO chunks VALUES (?,?,?,?,?,?,?,?)",
                    row + (np.asarray(vec, dtype=np.float32).tobytes(),))
                conn.execute("INSERT INTO chunks_fts(text, chunk_id) VALUES (?,?)",
                             (row[4], row[0]))
            n_chunks += len(buffer)
            buffer = []
            conn.commit()

        for sec in sections:
            sec_id = f"{book_id}#{sec['ordinal']:03d}"
            for j, ch in enumerate(chunk_text(sec["text"]), 1):
                # chunk 文字前面加 section 前綴，大幅提升檢索命中率
                prefixed = f"[{book_dir.name} > {sec['title']}] {ch['text']}"
                buffer.append((f"{sec_id}#{j:03d}", sec_id, book_id, j,
                               prefixed, ch["chars"], int(ch["has_table"])))
                if len(buffer) >= BATCH_EMBED:
                    flush()
        flush()
        elapsed = time.time() - t0

        chars = sum(s["chars"] for s in sections)
        conn.execute(
            "INSERT OR REPLACE INTO books VALUES (?,?,?,?,?,?,?,?,?)",
            (book_id, book_dir.name, None, str(book_dir), len(sections),
             n_chunks, chars, model_name, int(time.time())))
        conn.commit()

        total_chunks += n_chunks
        total_chars += chars
        speed = n_chunks / elapsed if elapsed else 0
        print(f"✓ {book_dir.name[:40]:<42} {len(sections):>5} 節 "
              f"{n_chunks:>6} chunk  {chars:>10,} 字  {elapsed:>6.1f}s ({speed:.0f}/s)",
              flush=True)

    conn.execute("INSERT OR REPLACE INTO index_meta VALUES ('model', ?)", (model_name,))
    conn.execute("INSERT OR REPLACE INTO index_meta VALUES ('built_at', ?)",
                 (str(int(time.time())),))
    conn.commit()

    n_books = conn.execute("SELECT count(*) FROM books").fetchone()[0]
    n_chunks = conn.execute("SELECT count(*) FROM chunks").fetchone()[0]
    size_mb = db_path.stat().st_size / 1024 / 1024
    print(f"\n{'='*72}")
    print(f"書 {n_books} 本 · chunk {n_chunks:,} 條 · 字 {total_chars:,} · "
          f"DB {size_mb:.1f} MB · 總耗時 {time.time()-t_all:.1f}s")
    conn.close()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    root = Path(__file__).parent
    ap.add_argument("--library", type=Path, default=root / "library")
    ap.add_argument("--db", type=Path, default=root / "index" / "bookrag.db")
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--rebuild", action="store_true")
    ap.add_argument("--list-models", action="store_true")
    args = ap.parse_args()

    if args.list_models:
        from fastembed import TextEmbedding
        for m in TextEmbedding.list_supported_models():
            print(f"{m['model']:<58}{m.get('dim'):>6}  "
                  f"{round(m.get('size_in_GB', 0) * 1024):>5} MB")
        return 0

    build(args.library, args.db, args.model, args.rebuild)
    return 0


if __name__ == "__main__":
    sys.exit(main())
