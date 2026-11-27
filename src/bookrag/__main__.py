"""入口：`python -m bookrag`。

  - 冇參數        → 開桌面窗口（GUI）
  - `mcp`         → stdio MCP server（俾任何 AI 助手接入）
  - 其他參數      → 交俾 CLI

打包成單一執行檔之後：
  `BookRAG`       → GUI
  `BookRAG mcp`   → MCP server
兩個模式共用同一個 SQLite（WAL）。
"""
from __future__ import annotations

import sys


def main() -> int:
    argv = sys.argv[1:]
    if not argv:
        from .app.window import start
        return start()
    from .cli import main as cli_main
    return cli_main(argv)


if __name__ == "__main__":
    sys.exit(main())
