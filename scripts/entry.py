"""PyInstaller 入口（唔可以直接用 __main__.py，因為要 --paths src）。

打包之後嘅行為（§3）：
  BookRAG           → 開桌面窗口（GUI）
  BookRAG mcp       → stdio MCP server（俾任何 AI 助手接入）
  BookRAG <其他>     → CLI 子命令
"""
from __future__ import annotations

import multiprocessing
import sys


def _ensure_stdio() -> None:
    """確保 stdin/stdout/stderr 可用。

    ⚠️ Windows 用 `--noconsole` 打包時，如果父進程（AI 助手）冇提供管道，
       Python 會將 sys.stdout 設成 None → MCP 直接死。
       呢度試下重新綁定原本嘅 fd；唔成功就保持原狀（macOS 下係 no-op）。

    ⚠️ 呢段**未喺真 Windows 機實測過**。如果 Windows 上 `BookRAG mcp` 冇反應，
       改用 `python scripts/build_app.py --console` 重 build。
    """
    if not getattr(sys, "frozen", False):
        return
    for name, fd, mode in (("stdin", 0, "r"), ("stdout", 1, "w"), ("stderr", 2, "w")):
        if getattr(sys, name, None) is not None:
            continue
        try:
            setattr(sys, name, open(fd, mode, encoding="utf-8",
                                    errors="replace", buffering=1, closefd=False))
        except OSError:
            pass


if __name__ == "__main__":
    # PyInstaller + multiprocessing 一定要呢句，否則會無限 spawn
    multiprocessing.freeze_support()

    _ensure_stdio()

    from bookrag.__main__ import main
    sys.exit(main())
