"""MCP 連線資訊測試。

⚠️ 核心不變量：`mcp-config` 嘅輸出**唔綁死任何一個 AI 客戶端** ——
   只產生文字 + JSON，唔會主動寫入任何檔案。
"""
from __future__ import annotations

import json
import os
import sys

from bookrag import mcpconfig


def test_server_key_is_generic():
    assert mcpconfig.SERVER_KEY == "smart-library"


def test_app_name():
    assert mcpconfig.APP_NAME == "智能書庫"


def test_config_json_has_absolute_command():
    data = json.loads(mcpconfig.mcp_config_json())
    cmd = data["mcpServers"]["smart-library"]["command"]
    assert os.path.isabs(cmd), cmd           # 一定要絕對路徑
    assert data["mcpServers"]["smart-library"]["args"]


def test_exe_path_does_not_follow_symlinks():
    """⚠️ 實測踩過：`Path.resolve()` 會跟 symlink。

    macOS + venv 嘅 `.venv/bin/python` 係 symlink 去 base interpreter，
    resolve 之後會變成一個冇裝 bookrag 嘅 python → MCP 一啟動就死。
    """
    assert mcpconfig.exe_path() == os.path.abspath(sys.executable)
    # 關鍵：唔可以係 resolve() 之後嘅結果
    if os.path.realpath(sys.executable) != os.path.abspath(sys.executable):
        assert mcpconfig.exe_path() != os.path.realpath(sys.executable)


def test_exe_path_exists():
    assert os.path.exists(mcpconfig.exe_path())


def test_guide_mentions_no_single_client():
    """教學文字唔應該綁死 WorkBuddy —— 可以提，但唔可以係唯一出路。"""
    guide = mcpconfig.connection_guide()
    assert "MCP" in guide
    assert "stdio" in guide
    assert "絕對路徑" in guide
    assert mcpconfig.SERVER_KEY in guide
    assert "9 個工具" in guide


def test_guide_contains_valid_json_block():
    guide = mcpconfig.connection_guide()
    start = guide.index("{")
    end = guide.rindex("}") + 1
    data = json.loads(guide[start:end])
    assert mcpconfig.SERVER_KEY in data["mcpServers"]


def test_guide_lists_all_tools():
    guide = mcpconfig.connection_guide()
    for name in ("list_books", "search_book", "read_section", "high_yield",
                 "question_sources", "answer_key", "record_progress",
                 "due_review", "list_sections"):
        assert name in guide, name


def test_connect_writes_and_preserves_other_servers(tmp_path):
    """`connect()` 係可選嘅 WorkBuddy 便利功能 —— 唔可以覆蓋其他 server。"""
    target = tmp_path / "mcp.json"
    target.write_text(json.dumps(
        {"mcpServers": {"other": {"command": "x", "args": []}}}),
        encoding="utf-8")

    res = mcpconfig.connect(target=target)
    assert res["ok"] is True
    assert res["preserved_servers"] == ["other"]
    assert res["backup"] and res["backup"].endswith(".bak")

    data = json.loads(target.read_text(encoding="utf-8"))
    assert data["mcpServers"]["other"] == {"command": "x", "args": []}
    assert mcpconfig.SERVER_KEY in data["mcpServers"]
