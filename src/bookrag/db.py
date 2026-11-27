"""SQLite schema、連線、WAL 設定（§5.2）。

⚠️ 陷阱 9：GUI process 同 MCP process 會同時開同一個 DB。
   一定要開 WAL，寫入用短 transaction（見 index/builder.py）。
"""
from __future__ import annotations

import sqlite3
import time
from pathlib import Path

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS books (
  id            TEXT PRIMARY KEY,
  title         TEXT NOT NULL,
  subject       TEXT,
  author        TEXT,
  source_file   TEXT,
  source_format TEXT,
  page_count    INTEGER,
  section_count INTEGER DEFAULT 0,
  chunk_count   INTEGER DEFAULT 0,
  chars         INTEGER DEFAULT 0,
  status        TEXT NOT NULL DEFAULT 'pending',
  error         TEXT,
  owner         TEXT,
  created_at    INTEGER NOT NULL,
  indexed_at    INTEGER
);

CREATE TABLE IF NOT EXISTS sections (
  id           TEXT PRIMARY KEY,
  book_id      TEXT NOT NULL,
  ordinal      INTEGER NOT NULL,
  title        TEXT NOT NULL,
  level        INTEGER,
  chapter      TEXT,
  page_start   INTEGER,
  page_end     INTEGER,
  content_type TEXT,
  path         TEXT NOT NULL,
  char_count   INTEGER,
  table_count  INTEGER
);
CREATE INDEX IF NOT EXISTS idx_sections_book ON sections(book_id, ordinal);

CREATE TABLE IF NOT EXISTS chunks (
  id         TEXT PRIMARY KEY,
  section_id TEXT NOT NULL,
  book_id    TEXT NOT NULL,
  ordinal    INTEGER NOT NULL,
  text       TEXT NOT NULL,
  chars      INTEGER,
  has_table  INTEGER DEFAULT 0,
  vec        BLOB
);
CREATE INDEX IF NOT EXISTS idx_chunks_book ON chunks(book_id);
CREATE INDEX IF NOT EXISTS idx_chunks_section ON chunks(section_id);

-- ⚠️ 陷阱 2：中文必須用 trigram tokenizer。
--    默認 unicode61 會把成句中文當一個 token，搜「診斷準則」係 0 命中。
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
  text, chunk_id UNINDEXED, tokenize='trigram'
);

-- 導師層：進度（SM-2）
CREATE TABLE IF NOT EXISTS progress (
  topic         TEXT NOT NULL,
  subject       TEXT NOT NULL DEFAULT '',
  attempts      INTEGER NOT NULL DEFAULT 0,
  correct       INTEGER NOT NULL DEFAULT 0,
  ease          REAL NOT NULL DEFAULT 2.5,
  interval_days REAL NOT NULL DEFAULT 0,
  due_at        INTEGER,
  last_seen     INTEGER,
  notes         TEXT,
  PRIMARY KEY (topic, subject)
);
CREATE INDEX IF NOT EXISTS idx_progress_due ON progress(due_at);

-- 導師層：出題記錄
CREATE TABLE IF NOT EXISTS questions (
  id         INTEGER PRIMARY KEY,       -- 唔用 AUTOINCREMENT
  topic      TEXT, subject TEXT, qtype TEXT,
  question   TEXT NOT NULL,
  answer     TEXT NOT NULL,
  citations  TEXT,                      -- JSON
  created_at INTEGER NOT NULL
);

-- 背景工作（GUI 進度用）
CREATE TABLE IF NOT EXISTS jobs (
  id         TEXT PRIMARY KEY,
  kind       TEXT NOT NULL,             -- parse|index|reindex|delete
  book_id    TEXT,
  stage      TEXT,
  total      INTEGER DEFAULT 0,
  done       INTEGER DEFAULT 0,
  status     TEXT NOT NULL,             -- running|done|failed
  error      TEXT,
  created_at INTEGER,
  updated_at INTEGER
);

CREATE TABLE IF NOT EXISTS index_meta (key TEXT PRIMARY KEY, value TEXT);

-- ── 章節結構（§7.4 / 陷阱 31） ────────────────────────────────────────
-- ⚠️ 唔可以靠 sections.level / chapter 還原章節結構（markdown 標題層級唔可靠）。
--    呢兩張表係權威來源，agent 靠佢就唔使再讀 PDF。
CREATE TABLE IF NOT EXISTS book_chapters (
  book_id        TEXT NOT NULL,
  idx            INTEGER NOT NULL,      -- 1-based 章序
  number         INTEGER,               -- 書上印嘅章號（可能冇）
  title          TEXT NOT NULL,
  page_start     INTEGER,
  page_end       INTEGER,
  has_key_points INTEGER DEFAULT 0,
  PRIMARY KEY (book_id, idx)
);

CREATE TABLE IF NOT EXISTS book_toc (
  book_id TEXT NOT NULL,
  ordinal INTEGER NOT NULL,             -- 原始書籤次序
  level   INTEGER NOT NULL,
  title   TEXT NOT NULL,
  page    INTEGER
);
CREATE INDEX IF NOT EXISTS idx_book_toc ON book_toc(book_id, ordinal);
"""


def connect(db_path: Path | None = None) -> sqlite3.Connection:
    """開一個連線（WAL、row_factory=Row）。唔會自動建表。

    ⚠️ `check_same_thread=False`：MCP server 會喺 thread pool 入面執行工具，
       GUI 亦會喺背景執行緒做索引。SQLite 編譯時係 SERIALIZED 模式，
       每個調用各自開 cursor，所以跨執行緒共用連線係安全嘅。
    """
    path = Path(db_path) if db_path else config.DB_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=30.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = NORMAL")
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def get_conn(db_path: Path | None = None) -> sqlite3.Connection:
    """公開入口：開連線 + 確保 schema 存在。"""
    conn = connect(db_path)
    conn.executescript(SCHEMA)
    conn.commit()
    return conn


def init_db(db_path: Path | None = None) -> Path:
    """建立資料目錄同 schema，寫入 schema_version。回傳 DB 路徑。"""
    config.ensure_home()
    path = Path(db_path) if db_path else config.DB_PATH
    conn = get_conn(path)
    conn.execute(
        "INSERT OR REPLACE INTO index_meta(key, value) VALUES ('schema_version', ?)",
        (str(config.SCHEMA_VERSION),))
    conn.execute(
        "INSERT OR REPLACE INTO index_meta(key, value) VALUES ('created_at', ?)",
        (str(int(time.time())),))
    conn.commit()
    conn.close()
    return path


def set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute("INSERT OR REPLACE INTO index_meta(key, value) VALUES (?, ?)",
                 (key, str(value)))


def get_meta(conn: sqlite3.Connection, key: str, default: str | None = None) -> str | None:
    row = conn.execute("SELECT value FROM index_meta WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


# ── FTS 刪除（⚠️ 陷阱 23） ─────────────────────────────────────────────
# `DELETE FROM chunks_fts WHERE chunk_id LIKE ?` **唔可靠**：
#   - FTS5 對 UNINDEXED 欄位嘅 LIKE 支援有問題，中文值會完全 match 唔到
#     （實測：ASCII 有時得，中文一律 0 命中）
#   - 結果係「移除書本」之後 chunks 清咗，但 FTS 索引仍然殘留 → 檢索會撈到孤兒
# 正確做法：用 `chunk_id IN (...)` 精確刪除（實測中文完全冇問題）。
FTS_DELETE_BATCH = 500


def fts_delete(conn: sqlite3.Connection, chunk_ids, batch: int = FTS_DELETE_BATCH) -> int:
    """由 FTS 索引精確刪除一批 chunk_id。回傳刪咗幾多行。"""
    ids = [c for c in chunk_ids if c]
    if not ids:
        return 0
    removed = 0
    for i in range(0, len(ids), batch):
        group = ids[i:i + batch]
        placeholders = ",".join("?" * len(group))
        cur = conn.execute(
            f"DELETE FROM chunks_fts WHERE chunk_id IN ({placeholders})", group)
        removed += cur.rowcount if cur.rowcount and cur.rowcount > 0 else 0
    return removed


def fts_count_for_prefix(conn: sqlite3.Connection, prefix: str) -> int:
    """數 FTS 索引入面屬於某本書嘅行數（唔可以用 LIKE，見上面陷阱 23）。"""
    return sum(1 for r in conn.execute("SELECT chunk_id FROM chunks_fts")
               if (r["chunk_id"] or "").startswith(prefix))
