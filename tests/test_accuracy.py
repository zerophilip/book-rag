"""準確度測試集（§15）—— **最重要嘅測試**。

20 條 query，每條標註正確答案喺邊一節，斷言正確 section 出現喺 top 8。

三類必須包含：
  1. 概念題（考驗向量路）
  2. 精確字串題（考驗關鍵字路）
  3. 表格題（考驗表格保真）
"""
from __future__ import annotations

from pathlib import Path

import pytest

from bookrag import config
from bookrag.index import builder
from bookrag.retrieve import SearchEngine

FIXTURE = Path(__file__).parent / "fixtures" / "心臟內科温習筆記.md"

# (query, 期望命中所屬嘅節標題, 類別)
QUERY_SET: list[tuple[str, str, str]] = [
    # ── 1. 概念題 ─────────────────────────────────────────────────────
    ("心衰竭嘅診斷準則係咩", "心衰竭的診斷準則", "concept"),
    ("心臟衰竭有咩症狀", "心衰竭的臨床表現", "concept"),
    ("心臟衰竭嘅定義", "心衰竭的定義與概述", "concept"),
    ("心衰竭嘅治療方案", "心衰竭的治療與劑量", "concept"),
    ("心衰竭會有咩併發症", "心衰竭的併發症", "concept"),
    ("心衰竭嘅預後如何", "心衰竭的預後", "concept"),
    ("BNP 嘅正常值係幾多", "利鈉肽", "concept"),
    ("NT-proBNP 幾多先算高", "利鈉肽", "concept"),
    ("利尿劑喺心衰竭嘅角色", "心衰竭的治療與劑量", "concept"),
    ("心衰竭藥物四大支柱", "心衰竭的治療與劑量", "concept"),
    # ── 2. 精確字串題（考驗關鍵字路） ──────────────────────────────────
    ("CHA2DS2-VASc 幾多分要抗凝", "CHA2DS2-VASc", "exact"),
    ("T3N1M0 屬於第幾期", "肺癌的 TNM 分期", "exact"),
    ("apixaban 嘅劑量", "CHA2DS2-VASc", "exact"),
    ("bisoprolol 目標劑量", "心衰竭的治療與劑量", "exact"),
    ("Framingham 準則係咩", "心衰竭的診斷準則", "exact"),
    ("warfarin 目標 INR", "CHA2DS2-VASc", "exact"),
    # ── 3. 表格題（考驗表格保真） ──────────────────────────────────────
    ("肺癌 TNM 分期表", "肺癌的 TNM 分期", "table"),
    ("肺癌五年存活率", "肺癌的 TNM 分期", "table"),
    ("CHA2DS2-VASc 計分表", "CHA2DS2-VASc", "table"),
    ("LVEF 分類 HFrEF HFpEF", "心衰竭的定義與概述", "table"),
]


@pytest.fixture(scope="module")
def engine():
    """索引測試書，回傳 SearchEngine。

    ⚠️ 嵌入模型 cache 共用 `~/.bookrag/models`（唔想每個測試各下載一次 92MB）。
    ⚠️ 唔用 pytest 嘅 tmp_path_factory —— 有啲沙盒環境唔准喺系統臨時目錄 mkdir。
    """
    import shutil
    import tempfile

    home = Path(tempfile.mkdtemp(prefix="bookrag-accuracy-"))
    shared_models = Path.home() / ".bookrag" / "models"

    config.HOME = home
    config.DB_PATH = home / "bookrag.db"
    config.LIBRARY_DIR = home / "library"
    config.UPLOADS_DIR = home / "uploads"
    config.CONFIG_PATH = home / "config.json"
    config.MODELS_DIR = shared_models if shared_models.exists() else home / "models"

    config.ensure_home()
    from bookrag import db as db_mod
    db_mod.init_db()
    conn = db_mod.get_conn()
    builder.add_book(FIXTURE, conn=conn, copy_upload=False)
    eng = SearchEngine(conn=conn)
    yield eng
    conn.close()
    shutil.rmtree(home, ignore_errors=True)


@pytest.mark.parametrize("query,expected,kind", QUERY_SET,
                         ids=[f"{k}:{q}" for q, _, k in QUERY_SET])
def test_answer_in_top8(engine, query, expected, kind):
    res = engine.search(query, k=8)
    assert res["found"], f"[{kind}] 「{query}」搵唔到任何嘢"
    titles = [h["section_title"] for h in res["hits"]]
    assert any(expected in t for t in titles), (
        f"[{kind}] 「{query}」正確答案「{expected}」唔喺 top 8。"
        f"實際：{titles}")


def test_all_three_categories_present():
    kinds = {k for _, _, k in QUERY_SET}
    assert kinds == {"concept", "exact", "table"}


def test_query_set_size():
    assert len(QUERY_SET) >= 20, f"測試集要有 20 條，而家只有 {len(QUERY_SET)}"


def test_tables_are_retrievable_as_tables(engine):
    """表格題命中嘅 chunk 一定要標記 has_table。"""
    res = engine.search("肺癌 TNM 分期表", k=8)
    assert any(h["has_table"] for h in res["hits"]), "表格題竟然冇命中任何表格"


def test_irrelevant_query_returns_not_found(engine):
    """無關查詢要老實回 found=false，唔可以亂回一堆內容。"""
    for q in ["今日天氣點呀", "如何煮一碗好食嘅雲吞麵", "python 程式設計入門"]:
        res = engine.search(q, k=8)
        assert res["found"] is False, f"「{q}」竟然回 found=true：{res['hits'][:2]}"
        assert res["note"], "搵唔到要有 note 講清楚"
