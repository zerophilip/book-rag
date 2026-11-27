"""PyInstaller 打包腳本（§13.1 / TASKS 6.1–6.3）。

⚠️ 一定要記住嘅陷阱：
  16. Windows 要 `--noconsole`，否則會彈黑色命令視窗，長者以為中毒
  17. 要打包 pywebview 嘅平台後端（macOS: pyobjc/WebKit；Windows: pythonnet/clr）
      —— 漏咗會喺**用戶部機**才爆（自己部機冇事）
  18. PyInstaller **唔可以交叉編譯** → 一定要各自平台 build（用 GitHub Actions matrix）
  19. 用 `onedir` 唔好用 `onefile`（onefile 每次啟動解壓 300MB，第一次開十幾秒）
  13. 模型 cache 路徑要指去 ~/.bookrag/models（程式碼已經處理，見 embedder.py）

用法：
    python scripts/build_app.py            # 打包
    python scripts/build_app.py --clean    # 先清乾淨再打包
"""
from __future__ import annotations

import argparse
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP_NAME = "BookRAG"
ENTRY = ROOT / "scripts" / "entry.py"
UI_DIR = ROOT / "src" / "bookrag" / "ui"
DIST = ROOT / "dist"
BUILD = ROOT / "build"

# ── 各平台要打包嘅 pywebview 後端 + 其他 hidden imports（陷阱 17） ─────
HIDDEN_MACOS = [
    "webview.platforms.cocoa",
    "objc", "Foundation", "AppKit", "WebKit", "Quartz", "Security",
    "UniformTypeIdentifiers", "CoreFoundation", "PyObjCTools",
    "proxy_tools",
]
HIDDEN_WINDOWS = [
    "webview.platforms.edgechromium",
    "webview.platforms.winforms",
    "clr_loader", "pythonnet", "clr", "System", "System.Windows.Forms",
    "proxy_tools",
]
HIDDEN_COMMON = [
    "webview", "bottle", "fastembed", "onnxruntime", "numpy", "mcp",
    "pymupdf", "pymupdf4llm", "bs4", "lxml", "lxml.etree", "lxml._elementpath",
    "bookrag.app.window", "bookrag.app.api", "bookrag.mcp.server",
    "bookrag.parse.pdf", "bookrag.parse.epub", "bookrag.parse.mobi",
    "bookrag.parse.text", "bookrag.parse.archive",
]


def collect_data_args() -> list[str]:
    sep = ";" if platform.system() == "Windows" else ":"
    return [
        f"--add-data={UI_DIR}{sep}bookrag/ui",       # 前端（陷阱 21：唔可以靠 CDN）
    ]


def project_version() -> str:
    """由 pyproject.toml 讀版本號。"""
    try:
        text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    except OSError:
        return "0.0.0"
    m = re.search(r'^version\s*=\s*"([^"]+)"', text, re.M)
    return m.group(1) if m else "0.0.0"


def fix_macos_bundle(app: Path, version: str) -> None:
    """把版本號寫入 Info.plist，再重新 ad-hoc 簽名。

    ⚠️ PyInstaller 預設寫 `CFBundleShortVersionString = 0.0.0`（spec 冇得用 CLI 設）。
       改完 Info.plist 會令原本嘅 ad-hoc 簽名失效 → 一定要重新簽，
       否則 macOS 會當個 app 損毀，開唔到。
    """
    plist = app / "Contents" / "Info.plist"
    if not plist.exists():
        return
    for key in ("CFBundleShortVersionString", "CFBundleVersion"):
        subprocess.run(["plutil", "-replace", key, "-string", version, str(plist)],
                       check=False, capture_output=True)
    r = subprocess.run(["codesign", "--force", "--deep", "--sign", "-", str(app)],
                       check=False, capture_output=True, text=True)
    if r.returncode == 0:
        print(f"▶ Info.plist 版本設為 {version}，並重新 ad-hoc 簽名")
    else:
        print(f"⚠️ 重新簽名失敗（唔影響本機執行）：{r.stderr.strip()[:200]}")


def build_command(onefile: bool = False, debug: bool = False,
                  console: bool = False) -> list[str]:
    system = platform.system()
    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm",
        "--clean" if not debug else "--noconfirm",
        "--onedir" if not onefile else "--onefile",
        "--name", APP_NAME,
        "--paths", str(ROOT / "src"),
        # 唔好壓縮，加快啟動（onedir 本身已經細）
        "--noupx",
    ]

    if system == "Windows":
        # 陷阱 16：唔要黑色命令視窗（長者以為中毒）
        # ⚠️ 但如果 MCP 嘅 stdio 喺 --noconsole 下壞咗，用 --console 重 build。
        if not console:
            cmd.append("--noconsole")
    elif system == "Darwin":
        # macOS：出正式 .app bundle（用戶由 Finder 雙擊、拖入 Applications）
        # ✅ 實測（2026-10-16）：--windowed 之後，bundle 內
        #    Contents/MacOS/BookRAG 直接跑 `mcp` 時 stdio 仍然正常，
        #    initialize / tools/list / tools/call 全部通過，stderr 乾淨。
        cmd.append("--windowed")
        cmd += ["--osx-bundle-identifier", "com.bookrag.medtutor"]
    if console:
        cmd.append("--console")
    if debug:
        cmd.append("--debug=imports")

    cmd += collect_data_args()

    for mod in HIDDEN_COMMON:
        cmd += ["--hidden-import", mod]
    if system == "Darwin":
        for mod in HIDDEN_MACOS:
            cmd += ["--hidden-import", mod]
    elif system == "Windows":
        for mod in HIDDEN_WINDOWS:
            cmd += ["--hidden-import", mod]

    # fastembed / onnxruntime 嘅 metadata 要收埋（佢會讀 package metadata）
    for pkg in ("fastembed", "onnxruntime", "mcp", "pywebview",
                "pymupdf", "pymupdf4llm"):
        cmd += ["--copy-metadata", pkg]

    # ⚠️ 陷阱 22：PyMuPDF ≥1.28 **自帶 layout 分析模型**，放在
    #    `pymupdf/layout/resources/onnx/`（實測 50 MB：layout_rf2.4.1+imf1.onnx
    #    + .yaml 等）。PyInstaller 預設只收 `.so`，**唔會**收呢個 resources 目錄。
    #    而 `pymupdf4llm/__init__.py` 開頭係咁寫的：
    #        try:    import pymupdf.layout
    #        except ImportError: use_layout(False)
    #        else:   use_layout(True)      # ← 永遠行呢條
    #    即係 import 成功就**強制啟用** layout。打包後 import 得到（.so 在）
    #    但 resources 唔在 → 一 call 就：
    #        FileNotFoundError: .../pymupdf/layout/resources/onnx/layout_rf2.4.1+imf1.yaml
    #    2026-10-16 實測：加 PDF 100% 死（`convert` 同 GUI 都死）。
    #    → 一定要 `--collect-data pymupdf`。
    cmd += ["--collect-data", "pymupdf"]

    cmd.append(str(ENTRY))
    return cmd


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--onefile", action="store_true",
                    help="（唔建議）打成單一檔案")
    ap.add_argument("--clean", action="store_true", help="先刪 dist/ 同 build/")
    ap.add_argument("--debug", action="store_true", help="開 PyInstaller debug")
    ap.add_argument("--console", action="store_true",
                    help="保留命令視窗（Windows 專用；MCP stdio 有問題時用）")
    ap.add_argument("--dry-run", action="store_true", help="只印出指令")
    args = ap.parse_args()

    if args.clean:
        for d in (DIST, BUILD):
            if d.exists():
                print(f"▶ 刪除 {d}")
                shutil.rmtree(d)

    if not ENTRY.exists():
        print(f"✗ 搵唔到入口檔案：{ENTRY}", file=sys.stderr)
        return 1

    cmd = build_command(args.onefile, args.debug, args.console)
    print("▶ PyInstaller 指令：")
    print("  " + " \\\n  ".join(cmd))

    if args.dry_run:
        return 0

    try:
        import PyInstaller  # noqa: F401
    except ImportError:
        print("\n✗ 未裝 PyInstaller。請執行：pip install pyinstaller", file=sys.stderr)
        return 2

    print("\n▶ 開始打包…（第一次要幾分鐘）")
    result = subprocess.run(cmd, cwd=ROOT)
    if result.returncode != 0:
        print("✗ 打包失敗。", file=sys.stderr)
        return result.returncode

    # macOS：PyInstaller 會同時出 `BookRAG/`（COLLECT）同 `BookRAG.app`（BUNDLE），
    # 後者係前者嘅完整副本 → 白白多佔一倍空間。.app 自給自足，刪走前者。
    if platform.system() == "Darwin" and not args.onefile:
        app = DIST / f"{APP_NAME}.app"
        plain = DIST / APP_NAME
        if app.is_dir():
            if plain.is_dir():
                shutil.rmtree(plain, ignore_errors=True)
                print(f"▶ 刪除重複嘅 {plain}（.app 已包含全部內容）")
            fix_macos_bundle(app, project_version())
            target = app
        else:
            target = plain
    elif platform.system() == "Windows":
        target = DIST / f"{APP_NAME}.exe"
    else:
        target = DIST / APP_NAME

    print(f"\n✅ 打包完成：{target}")
    print("\n▶ 驗收（TASKS 6.1）：攞去一部冇裝 Python 嘅機試下開")
    if platform.system() == "Darwin":
        app = DIST / f"{APP_NAME}.app"
        binary = app / "Contents" / "MacOS" / APP_NAME
        print(f"   open '{app}'                     # GUI")
        print(f"   '{binary}' mcp                    # MCP server")
        print(f"   '{binary}' stats                  # CLI")
        print(f"\n▶ 打包後嘅 MCP 指令（app 會自動填）：")
        print(f'   {{"command": "{binary}", "args": ["mcp"]}}')
    else:
        binary = DIST / APP_NAME / f"{APP_NAME}.exe"
        print(f"   '{binary}'")
        print(f"\n▶ 打包後嘅 MCP 指令（app 會自動填）：")
        print(f'   {{"command": "{binary}", "args": ["mcp"]}}')
    return 0


if __name__ == "__main__":
    sys.exit(main())
