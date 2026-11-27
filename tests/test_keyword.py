"""關鍵字路測試（§15）。

重點：
  - **中文必須用 trigram**（默認 unicode61 搜「診斷準則」係 0 命中）
  - **多詞要逐詞 OR**（整句當短語 MATCH 會 0 命中）
  - 短詞（< 3 字）要退回 LIKE，唔可以拋錯
"""
from __future__ import annotations

import sqlite3

import pytest

from bookrag.db import SCHEMA
from bookrag.retrieve.keyword import (expand_term, keyword_search, split_terms)

DOCS = [
    ("d1", "心臟衰竭的診斷準則包括 Framingham 準則，需要 2 個主要準則。"),
    ("d2", "CHA2DS2-VASc 分數男性大於等於 2 分就要考慮口服抗凝藥。"),
    ("d3", "肺癌 TNM 分期：T3N1M0 屬於 IIIA 期。"),
    ("d4", "利尿劑 furosemide 40 mg 每日一次，只用於控制體液滯留。"),
    ("d5", "尚皮耶 波岡斯 川普 三個字都唔相鄰出現。"),
]


@pytest.fixture()
def conn():
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    c.executescript(SCHEMA)
    for cid, text in DOCS:
        c.execute("INSERT INTO chunks(id, section_id, book_id, ordinal, text, chars,"
                  " has_table) VALUES (?,?,?,?,?,?,0)",
                  (cid, f"b#{cid}", "b", 1, text, len(text)))
        c.execute("INSERT INTO chunks_fts(text, chunk_id) VALUES (?,?)", (text, cid))
    c.commit()
    return c


def test_trigram_tokenizer_is_used(conn):
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE name='chunks_fts'").fetchone()
    assert "trigram" in row["sql"], "FTS5 一定要用 trigram tokenizer"


def test_chinese_substring_hits(conn):
    """搜「診斷準則」要命中（用默認 tokenizer 會 0 命中）。"""
    hits = keyword_search(conn, "診斷準則", 10)
    assert [c for c, _ in hits] == ["d1"], hits


def test_multi_term_or(conn):
    """三個唔相鄰嘅詞都要命中（唔可以整句當短語）。"""
    hits = keyword_search(conn, "尚皮耶 波岡斯 川普", 10)
    assert [c for c, _ in hits] == ["d5"], hits


def test_multi_term_ranking_by_hit_count(conn):
    hits = dict(keyword_search(conn, "肺癌 分期 TNM", 10))
    assert hits.get("d3") == 3.0, hits


def test_short_term_falls_back_to_like(conn):
    """2 字詞 trigram 索引唔到 → 退回 LIKE，唔可以拋錯。"""
    hits = keyword_search(conn, "抗凝", 10)
    assert [c for c, _ in hits] == ["d2"], hits


def test_long_cjk_query_splits_into_windows(conn):
    """長中文查詢（冇空格）要拆窗口，唔可以整句 MATCH 得 0 命中。"""
    terms = split_terms("心衰竭嘅診斷準則")
    assert terms == ["心衰竭嘅診斷準則"]
    assert len(expand_term(terms[0])) >= 3
    hits = keyword_search(conn, "心衰竭嘅診斷準則", 10)
    assert [c for c, _ in hits] == ["d1"], hits


def test_no_match_returns_empty(conn):
    assert keyword_search(conn, "完全唔存在嘅字眼xyz", 10) == []


def test_empty_query(conn):
    assert keyword_search(conn, "", 10) == []
    assert keyword_search(conn, "   ", 10) == []


def test_quotes_do_not_break_fts(conn):
    """含引號／特殊字元唔可以令 FTS 拋錯。"""
    for q in ['"診斷準則"', "a AND b", "NOT", "診斷*", "(", "肺癌 OR"]:
        keyword_search(conn, q, 5)   # 唔應該拋錯


def test_book_filter(conn):
    conn.execute("INSERT INTO chunks(id, section_id, book_id, ordinal, text, chars,"
                 " has_table) VALUES ('x1','b2#x1','b2',1,'肺癌分期 TNM',8,0)")
    conn.execute("INSERT INTO chunks_fts(text, chunk_id) VALUES ('肺癌分期 TNM','x1')")
    conn.commit()
    only_b2 = keyword_search(conn, "肺癌 分期", 10, book_id="b2")
    assert [c for c, _ in only_b2] == ["x1"], only_b2


# ── 陷阱 34：單詞命中唔可以令無關查詢「搵到嘢」 ──────────────────────
NOISE_DOCS = [
    ("n1", "See also the web site at www.example.com for further information."),
    ("n2", "Framingham 準則係心衰竭診斷嘅主要依據之一，需要兩個主要準則。"),
]


@pytest.fixture()
def noise_conn():
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    c.executescript(SCHEMA)
    for cid, text in NOISE_DOCS:
        c.execute("INSERT INTO chunks(id, section_id, book_id, ordinal, text, chars,"
                  " has_table) VALUES (?,?,?,?,?,?,0)",
                  (cid, f"b#{cid}", "b", 1, text, len(text)))
        c.execute("INSERT INTO chunks_fts(text, chunk_id) VALUES (?,?)", (text, cid))
    c.commit()
    return c


def test_generic_single_term_hit_is_rejected_for_multiword_query(noise_conn):
    """實測：「點樣用 Python 寫一個 web scraper」→ 只有 `web` 命中，唔應該當搵到。"""
    hits = keyword_search(noise_conn, "點樣用 Python 寫一個 web scraper", 5)
    assert hits == [], hits


def test_distinctive_single_term_hit_still_works(noise_conn):
    """`Framingham`（10 字）一個詞就夠獨特，唔應該被陷阱 34 嘅規則誤殺。"""
    hits = keyword_search(noise_conn, "Framingham 準則係咩", 5)
    assert any(cid == "n2" for cid, _ in hits), hits


def test_two_terms_matched_is_enough(noise_conn):
    hits = keyword_search(noise_conn, "Framingham 準則", 5)
    assert any(cid == "n2" for cid, _ in hits), hits


def test_single_word_query_unaffected(noise_conn):
    """單詞查詢（例如 `web`）維持原本行為 —— 佢本身就係查嗰個字。"""
    hits = keyword_search(noise_conn, "web", 5)
    assert any(cid == "n1" for cid, _ in hits), hits
