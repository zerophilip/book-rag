"""解析層：按副檔名分派去唔同 parser（§1）。

每個 parser 嘅 `convert(src, out_root)` 都回傳同一個 report 結構：

    {
      "book": str, "meta": dict, "out_dir": str, "source_format": str,
      "sections": [ {ordinal, title, level, chapter, page_start, page_end,
                     file, chars, tables, content_type} ],
      "total_chars": int, "total_tables": int, "pages": int | None,
      "warnings": [str],
    }

輸出目錄結構（同原轉換器一致，唔可以改，索引層依賴佢）：
    library/<書名>/NNN-<節名>.md     每節一個檔
    library/<書名>/00-目錄.md        節錄清單
    library/<書名>/_全書.md          合併檔
    library/<書名>/meta.json         metadata
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable

from .. import taxonomy
from ..cancel import CancelFn
from ..utils import slugify

# 進度回呼：progress(已讀頁數, 總頁數)。只有 PDF parser 會用。
ParseProgressFn = Callable[[int, int], None]

SUPPORTED_FORMATS = ("pdf", "epub", "mobi", "azw3", "txt", "md", "markdown", "zip")

FORMAT_LABELS = {
    "pdf": "PDF", "epub": "EPUB", "mobi": "MOBI", "azw3": "AZW3",
    "txt": "文字檔", "md": "Markdown", "markdown": "Markdown", "zip": "壓縮檔",
}


class ParseError(Exception):
    """友善嘅解析錯誤（訊息係白話中文，可以直接顯示俾用戶）。"""


def assign_chapters(sections: list[dict]) -> None:
    """為每個節填 `chapter`（最近一個層級更淺嘅祖先標題）。就地修改。"""
    stack: list[tuple[int, str]] = []
    for sec in sections:
        level = sec.get("level") or 1
        while stack and stack[-1][0] >= level:
            stack.pop()
        sec["chapter"] = stack[-1][1] if stack else None
        stack.append((level, sec.get("title") or ""))


def finalize_report(sections: list[dict], book: str, meta: dict, out_dir: Path,
                    source_format: str, warnings: list[str] | None = None,
                    pages: int | None = None,
                    chapters: list[dict] | None = None) -> dict:
    """統一補上 content_type、chapter，並砌好 report。

    `chapters` 有值（PDF 由書籤推導出嚟）就用佢做權威章節結構；
    冇（EPUB / TXT 等）就退回 markdown 標題層級推導。
    """
    for i, sec in enumerate(sections, 1):
        sec["ordinal"] = i
        sec.setdefault("content_type", taxonomy.guess_content_type(sec.get("title")))
    if chapters:
        for sec in sections:
            if sec.get("chapter") is None:
                sec["chapter"] = None
    else:
        assign_chapters(sections)

    total_chars = sum(s.get("chars") or 0 for s in sections)
    total_tables = sum(s.get("tables") or 0 for s in sections)
    return {
        "book": book,
        "meta": meta,
        "out_dir": str(out_dir),
        "source_format": source_format,
        "sections": sections,
        "chapters": list(chapters or []),
        "total_chars": total_chars,
        "total_tables": total_tables,
        "pages": pages,
        "warnings": list(warnings or []),
    }


def detect_format(path: Path) -> str:
    suffix = path.suffix.lower().lstrip(".")
    if suffix == "markdown":
        suffix = "md"
    return suffix


def parse_book(src: str | Path, out_root: Path,
               progress: ParseProgressFn | None = None,
               should_cancel: CancelFn | None = None) -> dict:
    """按副檔名分派。唔支援嘅格式拋 ParseError（白話訊息）。

    `progress` / `should_cancel` 只有 PDF 用得到 —— 佢係唯一一個
    要逐頁跑 layout 模型、動輒十幾分鐘嘅 parser（陷阱 29）。
    其餘格式（EPUB / MOBI / TXT / ZIP）解析得快，唔需要分批。
    """
    src = Path(src).expanduser()
    if not src.exists():
        raise ParseError(f"搵唔到呢個檔案：{src}")

    fmt = detect_format(src)
    if fmt == "pdf":
        from . import pdf
        return pdf.convert(src, out_root, progress=progress,
                           should_cancel=should_cancel)
    if fmt == "epub":
        from . import epub
        return epub.convert(src, out_root)
    if fmt in ("mobi", "azw3"):
        from . import mobi
        return mobi.convert(src, out_root)
    if fmt in ("txt", "md"):
        from . import text
        return text.convert(src, out_root)
    if fmt == "zip":
        from . import archive
        return archive.convert(src, out_root)
    raise ParseError(
        f"唔支援呢種檔案格式（.{fmt}）。"
        f"支援：PDF、EPUB、MOBI、AZW3、TXT、MD、ZIP。")


__all__ = ["parse_book", "detect_format", "ParseError", "SUPPORTED_FORMATS",
           "FORMAT_LABELS", "slugify", "finalize_report"]
