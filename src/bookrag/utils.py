"""共用小工具。"""
from __future__ import annotations

import re
import unicodedata


def slugify(name: str, limit: int = 60) -> str:
    """把書名／節名變成安全嘅檔名同 id。保留中文，只清走危險字元。"""
    name = unicodedata.normalize("NFC", str(name or ""))
    name = re.sub(r'[\\/:*?"<>|\r\n\t]', " ", name)
    name = re.sub(r"\s+", " ", name).strip(" .")
    return (name[:limit].rstrip() or "untitled")


def normalize_query(q: str) -> str:
    """查詢正規化：trim + 全形轉半形（§8 步驟 1）。"""
    if not q:
        return ""
    out = []
    for ch in q.strip():
        code = ord(ch)
        if code == 0x3000:          # 全形空格
            out.append(" ")
        elif 0xFF01 <= code <= 0xFF5E:  # 全形 ASCII
            out.append(chr(code - 0xFEE0))
        else:
            out.append(ch)
    return re.sub(r"\s+", " ", "".join(out)).strip()


def clamp(value: int, low: int, high: int) -> int:
    return max(low, min(high, value))


def human_size(num_bytes: int) -> str:
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:.1f} {unit}" if unit != "B" else f"{int(size)} B"
        size /= 1024
    return f"{size:.1f} TB"


def human_duration(seconds: float) -> str:
    seconds = max(0, int(seconds))
    if seconds < 60:
        return f"{seconds} 秒"
    if seconds < 3600:
        return f"{seconds // 60} 分鐘"
    return f"{seconds // 3600} 小時 {seconds % 3600 // 60} 分鐘"


def count_markdown_tables(text: str) -> int:
    """數 markdown pipe table 數目（連續表格行 ÷ 3 粗略估算，同原轉換器一致）。"""
    rows = sum(1 for ln in text.split("\n")
               if ln.strip().startswith("|") and ln.strip().endswith("|") and len(ln.strip()) > 1)
    return rows // 3 if rows >= 3 else 0
