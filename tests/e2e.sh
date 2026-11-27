#!/usr/bin/env bash
# 端到端測試：加入 → 索引 → 檢索 → MCP（TASKS 6.9）
#
# 一鍵跑完，全部通過就 exit 0。
#
# 用法：
#   ./tests/e2e.sh              # 用預設 Python（要已經 pip install -e .）
#   PYTHON=.venv/bin/python ./tests/e2e.sh

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

PY="${PYTHON:-.venv/bin/python}"
FIXTURE="$ROOT/tests/fixtures/心臟內科温習筆記.md"
HOME_DIR="$(mktemp -d -t bookrag-e2e-XXXXXX)"
export BOOKRAG_HOME="$HOME_DIR"

PASS=0
FAIL=0
cleanup() { rm -rf "$HOME_DIR"; }
trap cleanup EXIT

ok()   { echo "  ✓ $1"; PASS=$((PASS + 1)); }
bad()  { echo "  ✗ $1"; FAIL=$((FAIL + 1)); }
step() { echo; echo "▶ $1"; }

if [ ! -x "$PY" ] && ! command -v "$PY" >/dev/null 2>&1; then
  echo "✗ 搵唔到 Python：${PY}（先跑 ./install.sh）" >&2
  exit 1
fi

echo "BookRAG 端到端測試"
echo "  資料目錄：$HOME_DIR"

# ── 1. init ───────────────────────────────────────────────────────────
step "1/8 初始化資料庫"
if "$PY" -m bookrag init >/dev/null 2>&1 && [ -f "$HOME_DIR/bookrag.db" ]; then
  ok "建到 bookrag.db"
else
  bad "初始化失敗"; exit 1
fi

MODE="$("$PY" - <<'PY'
import sqlite3, os, pathlib
p = pathlib.Path(os.environ["BOOKRAG_HOME"]) / "bookrag.db"
print(sqlite3.connect(p).execute("PRAGMA journal_mode").fetchone()[0])
PY
)"
[ "$MODE" = "wal" ] && ok "journal_mode = wal" || bad "journal_mode = ${MODE}（應該係 wal）"

# ── 2. 解析（convert） ────────────────────────────────────────────────
step "2/8 解析書本（唔索引）"
OUT="$("$PY" -m bookrag convert "$FIXTURE" 2>&1)"
echo "$OUT" | grep -q "節" && ok "解析成功" || bad "解析失敗：$OUT"

# ── 3. 索引 ───────────────────────────────────────────────────────────
step "3/8 索引書本"
IDX="$("$PY" -m bookrag index "$FIXTURE" 2>&1)"
echo "$IDX" | grep -q "成功 1" && ok "索引成功" || bad "索引失敗：$IDX"
echo "$IDX" | grep -q "✓ 一致" && ok "chunk 數 == FTS 數 == 向量數" \
  || bad "三者唔一致：$(echo "$IDX" | grep 一致性)"

# ── 4. 書庫 ───────────────────────────────────────────────────────────
step "4/8 列出書庫"
BOOKS="$("$PY" -m bookrag books 2>&1)"
echo "$BOOKS" | grep -q "心臟內科温習筆記" && ok "書庫見到本書" || bad "書庫冇本書：$BOOKS"

# ── 5. 檢索（三類） ───────────────────────────────────────────────────
step "5/8 檢索（概念題 / 精確字串題 / 表格題）"
check_query() {
  local q="$1" expect="$2" label="$3"
  local res
  res="$("$PY" -m bookrag search "$q" --k 8 --no-expand 2>/dev/null || true)"
  if echo "$res" | head -40 | grep -q "$expect"; then
    ok "${label}：「${q}」"
  else
    bad "${label}：「${q}」搵唔到「${expect}」"
  fi
}
check_query "心衰竭嘅診斷準則" "診斷準則" "概念題"
check_query "CHA2DS2-VASc 幾多分要抗凝" "CHA2DS2-VASc" "精確字串題"
check_query "肺癌 TNM 分期表" "TNM" "表格題"

# ── 6. 搵唔到要老實講 ─────────────────────────────────────────────────
step "6/8 無關查詢要回「搵唔到」"
RES="$("$PY" -m bookrag search "今日天氣點呀" --k 8 2>&1 || true)"
echo "$RES" | grep -q "搵唔到" && ok "老實回搵唔到" || bad "無關查詢竟然有結果：$RES"

# ── 7. MCP 工具（唔經網絡，直接呼叫） ────────────────────────────────
step "7/8 MCP 工具"
"$PY" - <<'PY'
import sys
from bookrag.retrieve import SearchEngine
from bookrag.mcp import tools
from bookrag.mcp.server import build_server, describe
from bookrag.mcp.compat import tool_names

expected = {"list_books", "search_book", "list_sections", "read_section",
            "high_yield", "question_sources", "answer_key", "record_progress",
            "due_review"}
server = build_server()
names = set(tool_names(server))
assert names == expected, f"工具唔齊：{expected - names} / 多：{names - expected}"
print(f"  ✓ 9 個工具都註冊好")

for n in expected - {"list_books", "list_sections", "due_review"}:
    d = describe(n)
    assert "唔准用自己嘅知識補" in d, f"{n} 冇防幻覺規則"
print("  ✓ 每個工具都有防幻覺規則")

engine = SearchEngine()
books = tools.list_books(engine)
assert books["count"] >= 1, books
print(f"  ✓ list_books：{books['count']} 本")

res = tools.search_book(engine, "心衰竭嘅診斷準則", k=3)
assert res["found"] and res["hits"], res
assert res["hits"][0]["citation"].startswith("《"), res["hits"][0]
print(f"  ✓ search_book 有 citation：{res['hits'][0]['citation']}")

book_id = books["books"][0]["book_id"]
secs = tools.list_sections(engine, book_id)
assert secs["found"] and secs["sections"], secs
print(f"  ✓ list_sections：{len(secs['sections'])} 節")

sec = tools.read_section(engine, book_id, match="診斷")
assert sec["found"] and sec["text"], sec
print(f"  ✓ read_section：{sec['title']}（{sec['chars']} 字）")

hy = tools.high_yield(engine, top_n=5)
assert hy["caveat"] and "唔係真實考試分佈" in hy["caveat"]
print(f"  ✓ high_yield 有 caveat")

qs = tools.question_sources(engine, "心衰竭", n=3)
assert qs["found"] and qs["sources"] and "唔會出題" in qs["note"]
print("  ✓ question_sources 只回素材，唔出題")

ak = tools.answer_key(engine, "心衰竭", "診斷準則係咩？")
assert ak["found"] and ak["sources"]
print("  ✓ answer_key 只回原文，唔判斷對錯")

p1 = tools.record_progress(engine, "Heart Failure", correct=False, subject="cardiology")
assert p1["attempts"] == 1 and p1["interval_days"] == 1.0, p1
p2 = tools.record_progress(engine, "Heart Failure", correct=True, subject="cardiology")
assert p2["interval_days"] == 6.0, p2
print("  ✓ record_progress SM-2 正常")

due = tools.due_review(engine)
assert "summary" in due
print("  ✓ due_review 有 summary")
PY
if [ $? -eq 0 ]; then PASS=$((PASS + 10)); else bad "MCP 工具測試失敗"; fi

# ── 8. 移除要清乾淨（三處） ───────────────────────────────────────────
step "8/8 移除書本（markdown + DB + FTS 三處都要清）"
BOOK_ID="$("$PY" - <<'PY'
from bookrag.retrieve import SearchEngine
print(SearchEngine().list_books()[0]["book_id"])
PY
)"
DIR="$HOME_DIR/library/$BOOK_ID"
[ -d "$DIR" ] && ok "移除前有內容檔案" || bad "移除前竟然冇內容檔案"
"$PY" -m bookrag remove "$BOOK_ID" >/dev/null
[ ! -d "$DIR" ] && ok "內容檔案已清" || bad "內容檔案仲喺度"
LEFT="$("$PY" - <<'PY'
from bookrag.retrieve import SearchEngine
e = SearchEngine()
c = e.conn
print(c.execute("SELECT count(*) FROM chunks").fetchone()[0],
      c.execute("SELECT count(*) FROM chunks_fts").fetchone()[0],
      c.execute("SELECT count(*) FROM books").fetchone()[0])
PY
)"
[ "$LEFT" = "0 0 0" ] && ok "DB + FTS 都清乾淨（${LEFT}）" || bad "仲有殘留：$LEFT"

# ── 結果 ──────────────────────────────────────────────────────────────
echo
echo "══════════════════════════════════════"
if [ "$FAIL" -eq 0 ]; then
  echo "✅ 全部通過（$PASS 項）"
  exit 0
else
  echo "✗ 有 $FAIL 項失敗（通過 $PASS 項）"
  exit 1
fi
