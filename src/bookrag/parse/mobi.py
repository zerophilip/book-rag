"""MOBI / AZW3 → Markdown（經 Calibre 轉 EPUB 再走 EPUB parser）。

⚠️ 陷阱 11：MOBI 唔係純 zip，唔可以直接解 → 一定要經 Calibre `ebook-convert`。
冇裝 Calibre 要報**友善**錯誤（提示點裝），唔好 traceback。
"""
from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

from . import ParseError

# Calibre 常見安裝位置（PATH 搵唔到時再試呢啲）
CALIBRE_CANDIDATES = [
    "ebook-convert",
    "/Applications/calibre.app/Contents/MacOS/ebook-convert",
    "/usr/bin/ebook-convert",
    "/usr/local/bin/ebook-convert",
    str(Path.home() / "Applications/calibre.app/Contents/MacOS/ebook-convert"),
    r"C:\Program Files\Calibre2\ebook-convert.exe",
    r"C:\Program Files (x86)\Calibre2\ebook-convert.exe",
]

INSTALL_HINT = (
    "呢個係 MOBI / AZW3 檔案，需要 Calibre 幫手轉換。\n"
    "請先安裝 Calibre（免費）：https://calibre-ebook.com/download\n"
    "裝好之後再試一次就得。"
)


def find_calibre() -> str | None:
    for cand in CALIBRE_CANDIDATES:
        found = shutil.which(cand) if not cand.startswith(("/", "C:")) else (
            cand if Path(cand).exists() else None)
        if found:
            return found
    return None


def convert(mobi_path: Path, out_root: Path) -> dict:
    calibre = find_calibre()
    if not calibre:
        raise ParseError(INSTALL_HINT)

    from . import epub as epub_parser

    with tempfile.TemporaryDirectory(prefix="bookrag-mobi-") as tmp:
        epub_path = Path(tmp) / (mobi_path.stem + ".epub")
        try:
            proc = subprocess.run(
                [calibre, str(mobi_path), str(epub_path)],
                capture_output=True, text=True, timeout=900)
        except subprocess.TimeoutExpired as exc:
            raise ParseError("轉換 MOBI 太耐（超過 15 分鐘），可能檔案有問題。") from exc
        except OSError as exc:
            raise ParseError(f"叫唔到 Calibre 轉換：{exc}") from exc

        if proc.returncode != 0 or not epub_path.exists():
            tail = (proc.stderr or proc.stdout or "").strip().splitlines()[-3:]
            detail = " / ".join(tail) if tail else "冇錯誤訊息"
            raise ParseError(
                "Calibre 轉換失敗。可能係檔案損壞或者有 DRM 保護。\n"
                f"（技術訊息：{detail}）")

        report = epub_parser.convert(epub_path, out_root)
        report["source_format"] = mobi_path.suffix.lower().lstrip(".")
        report["converted_via"] = "calibre"
        return report
