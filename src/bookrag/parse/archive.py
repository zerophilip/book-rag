"""ZIP → 逐個檔分派。

兩種情況：
  1. ZIP 內含多個 .md / .txt → 合成一本書（每個檔可以再按標題切節）
  2. ZIP 內含單一 PDF / EPUB / MOBI → 直接交返俾對應 parser

唔支援嘅格式會跳過並記錄落 `warnings`（唔會拋錯）。
"""
from __future__ import annotations

import tempfile
import zipfile
from pathlib import Path

from . import ParseError

TEXT_EXTS = (".md", ".markdown", ".txt")
BOOK_EXTS = (".pdf", ".epub", ".mobi", ".azw3")

# 壓縮檔入面要跳過嘅垃圾
JUNK_NAMES = {"__MACOSX", ".DS_Store", "Thumbs.db"}


def _is_junk(rel: Path) -> bool:
    return any(part in JUNK_NAMES or part.startswith("._") for part in rel.parts)


def convert(zip_path: Path, out_root: Path) -> dict:
    if not zipfile.is_zipfile(zip_path):
        raise ParseError("呢個檔案唔係有效嘅壓縮檔（ZIP）。")

    from . import text as text_parser

    with tempfile.TemporaryDirectory(prefix="bookrag-zip-") as tmp:
        tmpdir = Path(tmp)
        with zipfile.ZipFile(zip_path) as zf:
            members = [m for m in zf.infolist() if not m.is_dir()]
            safe = []
            for m in members:
                rel = Path(m.filename)
                if _is_junk(rel) or rel.is_absolute() or ".." in rel.parts:
                    continue
                safe.append(rel)
            zf.extractall(tmpdir, members=[
                m for m in members if not _is_junk(Path(m.filename))])

        text_files = [tmpdir / r for r in safe if r.suffix.lower() in TEXT_EXTS]
        book_files = [tmpdir / r for r in safe if r.suffix.lower() in BOOK_EXTS]
        skipped = [str(r) for r in safe
                   if r.suffix.lower() not in TEXT_EXTS + BOOK_EXTS]

        if text_files:
            report = text_parser.build_book_from_files(
                text_files, zip_path.stem, out_root, source_format="zip")
            if skipped:
                report["warnings"].append(
                    f"壓縮檔入面有 {len(skipped)} 個唔支援嘅檔案，已跳過"
                    f"（例如 {skipped[0]}）。")
            return report

        if len(book_files) == 1:
            from . import parse_book
            report = parse_book(book_files[0], out_root)
            report["warnings"].append("內容來自壓縮檔，已自動解壓處理。")
            return report

        if len(book_files) > 1:
            raise ParseError(
                f"呢個壓縮檔入面有 {len(book_files)} 本書，一次只可以處理一本。"
                "請解壓之後逐本上傳。")

        raise ParseError(
            "呢個壓縮檔入面冇任何支援嘅檔案。"
            "支援：.md、.txt、.pdf、.epub、.mobi、.azw3。")
