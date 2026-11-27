"""MCP 連線資訊：產生「教任何 AI 助手點接」嘅文字同 JSON 設定。

⚠️ 設計原則：**唔綁死任何一個 AI 客戶端**。
   呢個模組只負責「產生文字 + JSON」，唔會主動寫入任何 AI 嘅設定檔。
   用戶複製嗰段文字，貼去 WorkBuddy、Claude Desktop、Cursor、Cline……
   任何支援 MCP 嘅工具都用得。

關鍵：MCP 要指向一個**絕對路徑**，而呢個路徑對用戶嚟講完全陌生。
但因為程式自己知道自己在邊（`sys.executable`），所以可以自動填好。

`connect()` 係俾 CLI（`bookrag mcp-config --write`）用嘅便利功能，
幫 WorkBuddy 用戶一鍵寫入 —— 純粹係可選項，唔係唯一路徑。
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import time
from pathlib import Path

APP_NAME = "智能書庫"
SERVER_KEY = "smart-library"

# WorkBuddy 嘅 MCP 設定目錄（只有 `connect()` 用得到）
WORKBUDDY_DIR = Path.home() / ".workbuddy-ai"
MCP_JSON = WORKBUDDY_DIR / "mcp.json"

# 工具清單（寫入教學文字用；真正嘅定義喺 mcp/server.py）
TOOL_SUMMARY = (
    "list_books / search_book / list_sections / read_section / high_yield / "
    "question_sources / answer_key / record_progress / due_review"
)

GUIDE_TEMPLATE = """\
請幫我連接「{app}」呢個本機 MCP 伺服器。

【係咩嚟】
「{app}」係一個喺我自己部電腦度跑嘅本機程式，用 stdio 傳輸。
佢負責檢索我書庫入面嘅書本原文，**唔會生成答案** —— 生成答案、出題、
批改、總結全部由你（AI 助手）做。
佢提供呢 9 個工具：
  {tools}

【點接】
喺你嘅 MCP 客戶端設定檔（例如 claude_desktop_config.json、mcp.json，
或者任何支援 MCP 嘅工具嘅設定）加入以下 server：

{json}

【注意】
1. transport 係 stdio —— 唔需要 URL、唔需要 token、唔需要開 port。
2. command 一定要用上面嗰個**絕對路徑**，唔可以只寫程式名。
3. 加完之後要重啟／重新載入 MCP 連線，新 server 先會生效。
4. 連上之後，用 search_book 搵書入面嘅內容。
   所有事實都要由工具回傳嘅原文得出，並且附上 citation。
   搵唔到就照直講「書入面搵唔到」，唔准用自己嘅知識補。
   藥名、劑量、數字、分期必須逐字引用原文，唔准改寫。
"""


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def exe_path() -> str:
    """取得自己嘅絕對路徑。

    ⚠️ **唔可以用 `Path.resolve()`** —— 佢會跟 symlink。
       實測（macOS + venv）：`.venv/bin/python` 係 symlink 去 base interpreter，
       `resolve()` 之後會變成一個**冇裝 bookrag** 嘅 python，
       MCP 一啟動就 `ModuleNotFoundError: No module named 'bookrag'`。
       `os.path.abspath` 只做正規化，唔跟 symlink —— 呢個先係正確嘅。
    """
    return os.path.abspath(sys.executable)


def mcp_command() -> dict:
    """回傳要寫入 MCP 設定嘅 server 設定。

    - 打包後（PyInstaller）：`BookRAG` + `["mcp"]`
    - 開發模式：`<venv>/bin/python` + `["-m", "bookrag", "mcp"]`
    """
    if is_frozen():
        return {"command": exe_path(), "args": ["mcp"]}
    return {"command": exe_path(), "args": ["-m", "bookrag", "mcp"]}


def mcp_config(server_key: str = SERVER_KEY) -> dict:
    return {"mcpServers": {server_key: mcp_command()}}


def mcp_config_json(server_key: str = SERVER_KEY) -> str:
    return json.dumps(mcp_config(server_key), ensure_ascii=False, indent=2)


def connection_guide(server_key: str = SERVER_KEY) -> str:
    """一段可以直接複製俾任何 AI 助手嘅白話說明（含 JSON 設定）。

    ⚠️ 一定要有絕對路徑 —— 呢個係整個接駁過程最容易出錯嘅位。
    """
    return GUIDE_TEMPLATE.format(
        app=APP_NAME,
        tools=TOOL_SUMMARY,
        json=mcp_config_json(server_key),
    )


# ── 以下係俾 CLI `mcp-config --write` 用嘅便利功能（可選） ──────────────
def _read_json(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (json.JSONDecodeError, OSError):
        return {}


def detect_workbuddy() -> bool:
    """WorkBuddy 裝咗未（睇有冇 ~/.workbuddy-ai）。"""
    return WORKBUDDY_DIR.exists()


def connect(server_key: str = SERVER_KEY,
            target: Path | None = None) -> dict:
    """寫入（合併）WorkBuddy 嘅 MCP 配置。回傳結果摘要。

    ⚠️ 呢個係**可選**嘅便利功能，唔係接駁嘅唯一方法。
       唔想綁死 WorkBuddy 嘅話，直接用 `connection_guide()` 嗰段文字。
    ⚠️ 唔可以覆蓋其他 server —— 一定要 merge。
    ⚠️ 寫入前一定要備份。
    """
    target = target or MCP_JSON
    existed = target.exists()
    workbuddy_installed = target.parent.exists() or detect_workbuddy()

    target.parent.mkdir(parents=True, exist_ok=True)

    backup = None
    if existed:
        backup = target.with_suffix(target.suffix + ".bak")
        try:
            shutil.copy2(target, backup)
        except OSError:
            backup = None

    data = _read_json(target)
    servers = data.get("mcpServers")
    if not isinstance(servers, dict):
        servers = {}
    others = [k for k in servers if k != server_key]
    servers[server_key] = mcp_command()
    data["mcpServers"] = servers

    target.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n",
                      encoding="utf-8")

    # 驗證：讀返一次確認 JSON 有效
    verified = _read_json(target)
    ok = verified.get("mcpServers", {}).get(server_key) == mcp_command()

    message = ("已經寫好 WorkBuddy 嘅設定。跟住喺 WorkBuddy 入面："
               "連接器 → 右上角 → 撳「信任」，然後就可以直接問書入面嘅內容。")
    if not workbuddy_installed:
        message = ("已經幫你寫好設定檔。但係搵唔到 WorkBuddy 嘅設定目錄"
                   "（~/.workbuddy-ai）。如果你用嘅係其他 AI 助手，"
                   "請改用「連接 AI 助手」嗰段文字。")

    return {
        "ok": ok,
        "path": str(target),
        "backup": str(backup) if backup else None,
        "server_key": server_key,
        "command": mcp_command(),
        "preserved_servers": others,
        "workbuddy_installed": workbuddy_installed,
        "message": message,
        "written_at": int(time.time()),
    }
