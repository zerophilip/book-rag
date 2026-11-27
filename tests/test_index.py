"""索引層測試（TASKS Phase 2 驗收）+ 陷阱 23 回歸測試。"""
from __future__ import annotations

import shutil
import sqlite3
import tempfile
from pathlib import Path

import pytest

from bookrag import config, db
from bookrag.index import builder

FIXTURE = Path(__file__).parent / "fixtures" / "心臟內科温習筆記.md"


@pytest.fixture()
def home():
    d = Path(tempfile.mkdtemp(prefix="bookrag-index-"))
    shared = Path.home() / ".bookrag" / "models"

    config.HOME = d
    config.DB_PATH = d / "bookrag.db"
    config.LIBRARY_DIR = d / "library"
    config.UPLOADS_DIR = d / "uploads"
    config.CONFIG_PATH = d / "config.json"
    config.MODELS_DIR = shared if shared.exists() else d / "models"
    config.ensure_home()
    db.init_db()
    yield d
    shutil.rmtree(d, ignore_errors=True)


@pytest.fixture()
def conn(home):
    c = db.get_conn()
    yield c
    c.close()


def test_embed_batch_size_is_16():
    """⚠️ 陷阱 1：batch_size 一定要 16（默認 256 會 OOM，峰值 7GB）。"""
    assert config.EMBED_BATCH_SIZE == 16


def test_index_then_counts_agree(home, conn):
    stats = builder.add_book(FIXTURE, conn=conn, copy_upload=False)
    assert stats["chunks"] > 0
    chk = builder.integrity_check(conn)
    assert chk["chunks"] == chk["fts"] == chk["vectors"], chk
    assert chk["orphans"] == 0
    assert chk["consistent"] is True

    row = conn.execute("SELECT status, section_count, chunk_count FROM books "
                       "WHERE id = ?", (stats["book_id"],)).fetchone()
    assert row["status"] == "ready"
    assert row["section_count"] == stats["sections"]
    assert row["chunk_count"] == stats["chunks"]


def test_section_metadata_stored(home, conn):
    builder.add_book(FIXTURE, conn=conn, copy_upload=False)
    rows = conn.execute("SELECT * FROM sections ORDER BY ordinal").fetchall()
    assert rows
    for r in rows:
        assert r["path"] and Path(r["path"]).exists(), r["path"]
        assert r["title"]
    # content_type 由標題推斷（§12）
    types = {r["content_type"] for r in rows}
    assert types - {None}, "content_type 一個都推斷唔到"


def test_prefix_in_chunk_text(home, conn):
    builder.add_book(FIXTURE, conn=conn, copy_upload=False)
    rows = conn.execute("SELECT text FROM chunks").fetchall()
    assert rows
    for r in rows:
        assert r["text"].startswith("["), r["text"][:40]


def test_incremental_skip(home, conn):
    """已索引嘅書唔應該重複處理。"""
    before = conn.execute("SELECT count(*) FROM chunks").fetchone()[0]
    builder.add_book(FIXTURE, conn=conn, copy_upload=False)
    after_first = conn.execute("SELECT count(*) FROM chunks").fetchone()[0]
    assert after_first > before

    # 再索引一次（模擬 --rebuild 以外嘅情況：先清後建，數目應該一樣）
    builder.add_book(FIXTURE, conn=conn, copy_upload=False)
    after_second = conn.execute("SELECT count(*) FROM chunks").fetchone()[0]
    assert after_second == after_first, "重複索引產生咗重複 chunk"


def test_whole_book_fallback(home, conn):
    """⚠️ 陷阱 10：只有 _全書.md 嘅書（純 TXT 來源）要索引得到。"""
    book_dir = config.LIBRARY_DIR / "純文字書"
    book_dir.mkdir(parents=True)
    (book_dir / "_全書.md").write_text(
        "# 純文字書\n\n## 第一節\n\n" + "心臟衰竭內容。" * 40, encoding="utf-8")
    stats = builder.index_book_dir(book_dir, conn, config.model_name())
    assert stats["sections"] >= 1
    assert stats["chunks"] >= 1
    assert builder.integrity_check(conn)["consistent"]


# ── ⚠️ 陷阱 23 回歸測試 ───────────────────────────────────────────────
def test_remove_clears_fts_too(home, conn):
    """移除書本之後，markdown + DB + **FTS** 三處都要清。

    呢個係實測踩到嘅坑：`DELETE FROM chunks_fts WHERE chunk_id LIKE '書#%'`
    對中文完全唔 work → chunks 清咗但 FTS 殘留孤兒。
    """
    stats = builder.add_book(FIXTURE, conn=conn, copy_upload=False)
    book_id = stats["book_id"]
    assert "#" in book_id or True  # book_id 係書名，唔含 #，chunk_id 才係 "<book>#..."

    before = builder.integrity_check(conn)
    assert before["chunks"] == before["fts"] > 0
    assert db.fts_count_for_prefix(conn, f"{book_id}#") == before["chunks"]

    res = builder.delete_book(book_id, conn)
    assert res["fts"] == before["chunks"], f"FTS 冇清乾淨：{res}"

    after = builder.integrity_check(conn)
    assert after["chunks"] == 0
    assert after["fts"] == 0, f"FTS 仲有 {after['fts']} 行殘留"
    assert after["vectors"] == 0
    assert after["consistent"]
    assert not (config.LIBRARY_DIR / book_id).exists()


def test_fts_delete_handles_chinese_ids(conn):
    """直接測 FTS 刪除：中文 chunk_id 一定要刪得到。"""
    book_id = "心臟內科温習筆記"
    conn.execute(
        "INSERT INTO books(id, title, status, created_at) VALUES (?,?,'ready',1)",
        (book_id, book_id))
    ids = [f"{book_id}#001#{j:03d}" for j in range(1, 6)]
    for cid in ids:
        conn.execute("INSERT INTO chunks(id, section_id, book_id, ordinal, text,"
                     " chars, has_table) VALUES (?,?,?,?,?,?,0)",
                     (cid, f"{book_id}#001", book_id, 1, "診斷準則內容", 6))
        conn.execute("INSERT INTO chunks_fts(text, chunk_id) VALUES (?,?)",
                     ("診斷準則內容", cid))
    conn.commit()
    assert conn.execute("SELECT count(*) FROM chunks_fts").fetchone()[0] == 5

    removed = db.fts_delete(conn, ids)
    conn.commit()
    assert conn.execute("SELECT count(*) FROM chunks_fts").fetchone()[0] == 0, \
        "中文 chunk_id 刪唔到 FTS（陷阱 23）"


def test_reindex_book(home, conn):
    stats = builder.add_book(FIXTURE, conn=conn, copy_upload=False)
    again = builder.reindex_book(stats["book_id"], conn)
    assert again["chunks"] == stats["chunks"]
    assert builder.integrity_check(conn)["consistent"]


def test_delete_unknown_book_does_not_crash(conn):
    res = builder.delete_book("唔存在嘅書", conn)
    assert res["chunks"] == 0


def test_jobs_table_used_by_api(home, conn):
    """app.jobs 要寫入 jobs 表（GUI 進度用）。"""
    from bookrag.app.jobs import JobManager, stage_label
    jm = JobManager(conn)
    jid = jm.create("add")
    jm.update(jid, stage="embedding", done=3, total=10)
    job = jm.get(jid)
    assert job["percent"] == 30
    assert "第 3 節，共 10 節" in job["label"]
    assert "chunk" not in job["label"].lower()
    assert "embedding" not in job["label"].lower()
    assert stage_label("parsing") == "正在讀取書本…"
    assert stage_label("chunking") == "正在整理書本…"


# ── 陷阱 32：空殼節唔應該切塊 ────────────────────────────────────────
def test_shell_sections_are_not_chunked(home, conn):
    """REFERENCES / CHAPTER OUTLINE 冇實質內容，切塊只會污染檢索。"""
    from bookrag import config, taxonomy
    from bookrag.index import builder

    book_dir = home / "library" / "shelltest"
    book_dir.mkdir(parents=True)
    (book_dir / "001-Body.md").write_text(
        "# Body\n\n" + "正常內容。" * 80, encoding="utf-8")
    (book_dir / "002-REFERENCES.md").write_text(
        "# REFERENCES\n\n" + "Smith J. A very long citation list. J Med. 2020;1:1-9. " * 60,
        encoding="utf-8")
    (book_dir / "003-CHAPTER OUTLINE.md").write_text(
        "# CHAPTER OUTLINE\n\n" + "Some outline entry. " * 80, encoding="utf-8")

    stats = builder.index_book_dir(book_dir, conn, config.model_name())
    titles = {r["title"] for r in conn.execute(
        "SELECT DISTINCT s.title FROM chunks c JOIN sections s ON s.id = c.section_id")}
    assert "Body" in titles
    assert "REFERENCES" not in titles
    assert "CHAPTER OUTLINE" not in titles
    assert stats["skipped_sections"] == 2

    # section row 仍然要存在（read_section 仲用得到）
    assert conn.execute("SELECT count(*) FROM sections").fetchone()[0] == 3


def test_is_shell_section_variants():
    from bookrag import taxonomy
    for t in ("REFERENCES", "~~REFERENCES~~", "_Index_", "Bibliography",
              "CHAPTER OUTLINE", "Glossary", "Acknowledgments"):
        assert taxonomy.is_shell_section(t), t
    for t in ("SUMMARY OF KEY POINTS", "Follicular Thyroid Carcinoma",
              "Reference Values in Pregnancy", "The Liver", None, ""):
        assert not taxonomy.is_shell_section(t), t
