#!/usr/bin/env bash
# BookRAG 開發者安裝腳本（TASKS 0.5）
#
# 只做三件事：建 venv → 裝依賴 → 初始化資料庫，最後印出連接 AI 助手要嘅設定。
#
# ⚠️ 用戶唔需要跑呢個腳本 —— 用戶用安裝包（.dmg / setup.exe），唔需要裝 Python。
#    呢個腳本係俾開發者同維護者用嘅。

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

PY="${PYTHON:-python3}"

echo "▶ BookRAG 開發環境安裝"
echo "  專案目錄：$ROOT"

# ── 1. Python 版本檢查 ────────────────────────────────────────────────
if ! command -v "$PY" >/dev/null 2>&1; then
  echo "✗ 搵唔到 ${PY}。請先安裝 Python 3.11 或以上：https://www.python.org/downloads/" >&2
  exit 1
fi

PYVER="$("$PY" -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
PYMAJ="${PYVER%%.*}"; PYMIN="${PYVER##*.}"
if [ "$PYMAJ" -lt 3 ] || { [ "$PYMAJ" -eq 3 ] && [ "$PYMIN" -lt 11 ]; }; then
  echo "✗ Python 版本太舊（${PYVER}）。需要 3.11 或以上。" >&2
  exit 1
fi
echo "✓ Python $PYVER"

# ── 2. 建 venv ────────────────────────────────────────────────────────
if [ ! -d ".venv" ]; then
  echo "▶ 建立虛擬環境 .venv …"
  "$PY" -m venv .venv
else
  echo "✓ 已經有 .venv"
fi

VENV_PY=".venv/bin/python"
PIP=".venv/bin/pip"

"$VENV_PY" -m pip install --upgrade pip --quiet

# ── 3. 裝依賴 ─────────────────────────────────────────────────────────
echo "▶ 安裝依賴（會下載 onnxruntime / pyobjc，第一次要幾分鐘）…"
if ! "$PIP" install --no-cache-dir -e . 2>&1 | tail -5; then
  echo "⚠️ 直接安裝失敗。試下先裝 proxy_tools（pip 26.x 解 sdist 有 bug）…"
  "$PIP" install --no-cache-dir proxy_tools || true
  "$PIP" install --no-cache-dir -e .
fi

# ── 4. 初始化資料庫 ───────────────────────────────────────────────────
echo "▶ 初始化資料庫…"
"$VENV_PY" -m bookrag init

# ── 5. 自我檢查 ───────────────────────────────────────────────────────
echo "▶ 自我檢查…"
"$VENV_PY" - <<'PY'
import importlib
missing = []
for mod in ("webview", "fastembed", "numpy", "mcp", "pymupdf", "pymupdf4llm",
            "bs4", "lxml", "bookrag"):
    try:
        importlib.import_module(mod)
    except Exception as exc:
        missing.append(f"{mod} ({exc})")
if missing:
    print("✗ 缺少：" + ", ".join(missing))
    raise SystemExit(1)
print("✓ 所有依賴齊全")
PY

# ── 6. 印出 MCP 設定 ──────────────────────────────────────────────────
echo
echo "▶ 連接 AI 助手用嘅設定（任何支援 MCP 嘅助手都用得）"
"$VENV_PY" -m bookrag mcp-config
echo
echo "✅ 安裝完成。"
echo "   開桌面窗口： .venv/bin/bookrag serve"
echo "   加入一本書： .venv/bin/bookrag index <檔案>"
echo "   教學文字：   .venv/bin/bookrag mcp-config --guide"
