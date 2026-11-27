"""桌面窗口（pywebview）—— §10 / TASKS 5B。

⚠️ 陷阱 15：pywebview **冇檔案拖放事件**（實測原始碼冇 `file_drop`）
   → 改用 `create_file_dialog()` 開原生檔案選擇器（對長者嚟講仲好）。

⚠️ 陷阱 14：Windows 冇 WebView2 Runtime 會**靜靜地**回退去 MSHTML（舊 IE 引擎），
   介面會完全爛 → 啟動時強制 `gui='edgechromium'`，並先檢查 WebView2。

⚠️ 陷阱 17：PyInstaller 要打包平台後端（macOS: pyobjc/WebKit；Windows: pythonnet/clr）。
"""
from __future__ import annotations

import sys
from pathlib import Path

from .. import config, db

WINDOW_TITLE = "智能書庫"


def _resolve_ui_dir() -> Path:
    """搵前端檔案位置。

    ⚠️ PyInstaller 凍結之後 `__file__` 指去 `_MEIPASS` 內部，
       同 `--add-data` 落嘅 `bookrag/ui` 未必對得上 → 兩個位都試。
    """
    if getattr(sys, "frozen", False):
        base = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
        for cand in (base / "bookrag" / "ui", base / "ui"):
            if (cand / "index.html").exists():
                return cand
    return Path(__file__).resolve().parent.parent / "ui"


UI_DIR = _resolve_ui_dir()

# 中文化原生對話框（TASKS 5.9）
LOCALIZATION = {
    "global.quitConfirmation": "確定要關閉嗎？",
    "global.ok": "確定",
    "global.cancel": "取消",
    "global.quit": "關閉",
    "global.saveFile": "儲存檔案",
    "global.chooseFile": "選擇檔案",
    "linux.openFile": "選擇檔案",
    "linux.openFiles": "選擇檔案",
    "linux.openFolder": "選擇資料夾",
}

WEBVIEW2_HINT = (
    "你部電腦缺少「Microsoft Edge WebView2」組件，程式介面會顯示唔正常。\n\n"
    "解決方法：\n"
    "1. 打開瀏覽器去 https://go.microsoft.com/fwlink/p/?LinkId=2124703\n"
    "2. 下載並安裝「Evergreen Bootstrapper」\n"
    "3. 裝好之後重新開一次本程式就得"
)


def _pick_gui() -> str | None:
    """揀 WebView 後端。

    Windows 一定要 `edgechromium` —— 否則會靜靜地回退去 MSHTML，介面爛晒。
    """
    if sys.platform.startswith("win"):
        return "edgechromium"
    if sys.platform == "darwin":
        return "cocoa"
    return None      # Linux：交俾 pywebview 自己揀（gtk / qt）


def _check_webview2() -> bool:
    """Windows：檢查有冇裝 WebView2 Runtime。其他平台一律 True。"""
    if not sys.platform.startswith("win"):
        return True
    try:
        import winreg
    except ImportError:
        return True
    guid = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
    keys = [
        (winreg.HKEY_LOCAL_MACHINE,
         rf"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{guid}"),
        (winreg.HKEY_LOCAL_MACHINE,
         rf"SOFTWARE\Microsoft\EdgeUpdate\Clients\{guid}"),
        (winreg.HKEY_CURRENT_USER,
         rf"SOFTWARE\Microsoft\EdgeUpdate\Clients\{guid}"),
    ]
    for root, path in keys:
        try:
            with winreg.OpenKey(root, path) as key:
                version, _ = winreg.QueryValueEx(key, "pv")
                if version and version != "0.0.0.0":
                    return True
        except OSError:
            continue
    return False


def _warn_no_webview2() -> None:
    """彈一個白話提示（唔用 traceback）。"""
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, WEBVIEW2_HINT, WINDOW_TITLE, 0x30)
    except Exception:  # noqa: BLE001
        print(WEBVIEW2_HINT, file=sys.stderr)


def start(db_path: Path | None = None, debug: bool = False) -> int:
    """開窗口。回傳 process exit code。"""
    try:
        import webview
    except ImportError:
        print("缺少 pywebview。請執行：pip install -e .", file=sys.stderr)
        return 2

    config.ensure_home()
    db.init_db(db_path)

    if not _check_webview2():
        _warn_no_webview2()
        return 3

    from .api import Api
    api = Api(db_path)

    index_html = UI_DIR / "index.html"
    if not index_html.exists():
        print(f"搵唔到介面檔案：{index_html}", file=sys.stderr)
        return 4

    window = webview.create_window(
        WINDOW_TITLE,
        url=index_html.as_uri(),
        js_api=api,
        width=1000,
        height=780,
        min_size=(860, 640),
        confirm_close=True,
        text_select=True,
        localization=LOCALIZATION,
    )
    api.set_window(window)

    try:
        webview.start(gui=_pick_gui(), debug=debug)
    except Exception as exc:  # noqa: BLE001
        print(f"開窗口失敗：{exc}", file=sys.stderr)
        if sys.platform.startswith("win"):
            _warn_no_webview2()
        return 5
    return 0


__all__ = ["start", "WINDOW_TITLE", "LOCALIZATION", "UI_DIR"]
