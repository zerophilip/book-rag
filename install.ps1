# BookRAG 開發者安裝腳本（Windows / PowerShell）—— TASKS 0.5
#
# ⚠️ 用戶唔需要跑呢個腳本 —— 用戶用 setup.exe，唔需要裝 Python。
#
# 用法：
#   powershell -ExecutionPolicy Bypass -File install.ps1

$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

$Py = if ($env:PYTHON) { $env:PYTHON } else { "python" }

Write-Host "▶ BookRAG 開發環境安裝" -ForegroundColor Cyan
Write-Host "  專案目錄：$Root"

# ── 1. Python 版本檢查 ────────────────────────────────────────────────
try {
    $ver = & $Py -c "import sys; print('%d.%d' % sys.version_info[:2])"
} catch {
    Write-Host "✗ 搵唔到 Python。請先安裝 Python 3.11 或以上：https://www.python.org/downloads/" -ForegroundColor Red
    exit 1
}

$parts = $ver.Split(".")
if ([int]$parts[0] -lt 3 -or ([int]$parts[0] -eq 3 -and [int]$parts[1] -lt 11)) {
    Write-Host "✗ Python 版本太舊（$ver）。需要 3.11 或以上。" -ForegroundColor Red
    exit 1
}
Write-Host "✓ Python $ver"

# ── 2. 建 venv ────────────────────────────────────────────────────────
if (-not (Test-Path ".venv")) {
    Write-Host "▶ 建立虛擬環境 .venv …"
    & $Py -m venv .venv
} else {
    Write-Host "✓ 已經有 .venv"
}

$VenvPy = Join-Path $Root ".venv\Scripts\python.exe"
$Pip = Join-Path $Root ".venv\Scripts\pip.exe"

& $VenvPy -m pip install --upgrade pip --quiet

# ── 3. 裝依賴 ─────────────────────────────────────────────────────────
Write-Host "▶ 安裝依賴（第一次要幾分鐘）…"
& $Pip install --no-cache-dir -e .
if ($LASTEXITCODE -ne 0) {
    Write-Host "⚠️ 直接安裝失敗。試下先裝 proxy_tools（pip 26.x 解 sdist 有 bug）…" -ForegroundColor Yellow
    & $Pip install --no-cache-dir proxy_tools
    & $Pip install --no-cache-dir -e .
}

# ── 4. 初始化資料庫 ───────────────────────────────────────────────────
Write-Host "▶ 初始化資料庫…"
& $VenvPy -m bookrag init

# ── 5. 自我檢查 ───────────────────────────────────────────────────────
Write-Host "▶ 自我檢查…"
& $VenvPy -c @"
import importlib
missing = []
for mod in ('webview','fastembed','numpy','mcp','pymupdf','pymupdf4llm','bs4','lxml','bookrag'):
    try:
        importlib.import_module(mod)
    except Exception as exc:
        missing.append(f'{mod} ({exc})')
if missing:
    print('✗ 缺少：' + ', '.join(missing)); raise SystemExit(1)
print('✓ 所有依賴齊全')
"@
if ($LASTEXITCODE -ne 0) { exit 1 }

# ── 6. 印出 MCP 設定 ──────────────────────────────────────────────────
Write-Host ""
Write-Host "▶ 連接 AI 助手用嘅設定（任何支援 MCP 嘅助手都用得）" -ForegroundColor Cyan
& $VenvPy -m bookrag mcp-config

Write-Host ""
Write-Host "✅ 安裝完成。" -ForegroundColor Green
Write-Host "   開桌面窗口： .venv\Scripts\bookrag serve"
Write-Host "   加入一本書： .venv\Scripts\bookrag index <檔案>"
Write-Host "   教學文字：   .venv\Scripts\bookrag mcp-config --guide"
