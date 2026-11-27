"""TXT / Markdown → Markdown（按章節切節）。

  - TXT：用正則偵測 `第X章` / `第X節` / `Chapter N` 切節；搵唔到就按長度切
  - MD：按標題層級（# / ## / ### …）切節

編碼：順序試 utf-8-sig → utf-8 → gb18030 → big5 → cp1252 → latin-1（最後一定成功）。
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from ..utils import count_markdown_tables, slugify
from . import ParseError, finalize_report

ENCODINGS = ("utf-8-sig", "utf-8", "gb18030", "big5", "cp1252")

# 中英文章節標記
CHAPTER_RE = re.compile(
    r"^\s*(?:"
    r"第\s*[0-9一二三四五六七八九十百千零兩两]+\s*[章節节篇部卷]"
    r"|Chapter\s+[0-9IVXLCDM]+"
    r"|CHAPTER\s+[0-9IVXLCDM]+"
    r"|Part\s+[0-9IVXLCDM]+"
    r")\b.*$",
    re.M)

HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")

FALLBACK_SECTION_CHARS = 30000


def read_text_file(path: Path) -> str:
    raw = path.read_bytes()
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig", "replace")
    for enc in ENCODINGS:
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", "replace")


def split_by_headings(text: str) -> list[dict]:
    """Markdown：按標題切節。回傳 [{title, level, body}]。"""
    sections: list[dict] = []
    current: dict | None = None
    for line in text.split("\n"):
        m = HEADING_RE.match(line)
        if m:
            if current:
                sections.append(current)
            current = {"title": m.group(2).strip(), "level": len(m.group(1)), "lines": []}
        else:
            if current is None:
                current = {"title": "開頭", "level": 1, "lines": []}
            current["lines"].append(line)
    if current:
        sections.append(current)
    for sec in sections:
        sec["body"] = "\n".join(sec["lines"]).strip()
    return [s for s in sections if s["body"] or s["title"] != "開頭"]


def split_by_chapters(text: str) -> list[dict]:
    """純文字：按章節標記切節；冇標記就按長度切。"""
    marks = [m.start() for m in CHAPTER_RE.finditer(text)]
    sections: list[dict] = []
    if marks:
        # 第一個標記之前嘅前言
        if marks[0] > 0 and text[:marks[0]].strip():
            sections.append({"title": "前言", "level": 1, "body": text[:marks[0]].strip()})
        for i, start in enumerate(marks):
            end = marks[i + 1] if i + 1 < len(marks) else len(text)
            block = text[start:end].strip()
            if not block:
                continue
            first_line = block.split("\n", 1)[0].strip()
            title = first_line[:60] or f"第 {i + 1} 節"
            body = block[len(first_line):].strip()
            sections.append({"title": title, "level": 1,
                             "body": body or block})
        return sections

    # 冇章節標記 → 按段落切，每節約 30,000 字
    paragraphs = [p for p in re.split(r"\n\s*\n", text) if p.strip()]
    buf: list[str] = []
    size = 0
    part = 1
    for para in paragraphs:
        if buf and size + len(para) > FALLBACK_SECTION_CHARS:
            sections.append({"title": f"第 {part} 部分", "level": 1,
                             "body": "\n\n".join(buf)})
            buf, size, part = [], 0, part + 1
        buf.append(para)
        size += len(para)
    if buf:
        sections.append({"title": f"第 {part} 部分" if part > 1 else "全文",
                         "level": 1, "body": "\n\n".join(buf)})
    return sections


def convert(path: Path, out_root: Path) -> dict:
    fmt = "md" if path.suffix.lower() in (".md", ".markdown") else "txt"
    text = read_text_file(path).replace("\r\n", "\n").replace("\r", "\n")
    if not text.strip():
        raise ParseError("呢個檔案係空嘅，冇任何內容。")

    warnings: list[str] = []
    book_title = path.stem
    if fmt == "md":
        # 文件開頭嘅 H1 通常係書名 → 當做書名，唔好變成一個「節」
        lines = text.split("\n")
        for i, ln in enumerate(lines[:5]):
            if not ln.strip():
                continue
            m = HEADING_RE.match(ln)
            if m and len(m.group(1)) == 1:
                book_title = m.group(2).strip() or book_title
                lines[i] = ""
                text = "\n".join(lines)
            break
        raw_sections = split_by_headings(text)
    else:
        raw_sections = split_by_chapters(text)
        if not CHAPTER_RE.search(text):
            warnings.append("呢個文字檔搵唔到章節標記，系統按篇幅自動分段。")

    if not raw_sections:
        raise ParseError("呢個檔案抽唔到任何內容。")

    out_dir = out_root / slugify(book_title, 50)
    out_dir.mkdir(parents=True, exist_ok=True)

    sections: list[dict] = []
    seen: dict[str, int] = {}
    for i, sec in enumerate(raw_sections, 1):
        name = slugify(sec["title"], 50)
        seen[name] = seen.get(name, 0) + 1
        filename = f"{i:03d}-{name}{'' if seen[name] == 1 else f'-{seen[name]}'}.md"
        (out_dir / filename).write_text(
            f"# {sec['title']}\n\n{sec['body']}\n", encoding="utf-8")
        sections.append({
            "title": sec["title"], "level": sec.get("level", 1),
            "page_start": None, "page_end": None, "file": filename,
            "chars": len(sec["body"]), "tables": count_markdown_tables(sec["body"]),
        })

    meta = {"title": book_title, "creator": "", "language": "", "identifier": ""}
    toc_lines = [f"# {book_title} — 目錄", "",
                 f"共 {len(sections)} 節，{sum(s['chars'] for s in sections):,} 字", ""]
    toc_lines += [f"{i:>4}. [{s['title']}]({s['file']}) — {s['chars']:,} 字"
                  for i, s in enumerate(sections, 1)]
    (out_dir / "00-目錄.md").write_text("\n".join(toc_lines) + "\n", encoding="utf-8")

    whole = [f"# {book_title}\n"]
    for s in sections:
        whole.append(f"\n\n<!-- {s['file']} -->\n")
        whole.append((out_dir / s["file"]).read_text(encoding="utf-8"))
    (out_dir / "_全書.md").write_text("\n".join(whole), encoding="utf-8")

    report = finalize_report(sections, book_title, meta, out_dir, fmt,
                             warnings=warnings, pages=None)
    (out_dir / "meta.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


# 供 archive.py 重用：由一堆文字檔砌一本書
def build_book_from_files(files: list[Path], book_title: str, out_root: Path,
                          source_format: str = "zip") -> dict:
    """把多個 .md / .txt 合成一本書（每檔可以再按標題切節）。"""
    if not files:
        raise ParseError("呢個壓縮檔入面冇任何支援嘅文字檔（.md / .txt）。")

    out_dir = out_root / slugify(book_title, 50)
    out_dir.mkdir(parents=True, exist_ok=True)

    sections: list[dict] = []
    seen: dict[str, int] = {}
    idx = 0
    for f in sorted(files):
        text = read_text_file(f).replace("\r\n", "\n").replace("\r", "\n")
        if not text.strip():
            continue
        if f.suffix.lower() in (".md", ".markdown"):
            raw = split_by_headings(text)
        else:
            raw = split_by_chapters(text)
        for sec in raw:
            idx += 1
            name = slugify(sec["title"], 50)
            seen[name] = seen.get(name, 0) + 1
            filename = f"{idx:03d}-{name}{'' if seen[name] == 1 else f'-{seen[name]}'}.md"
            (out_dir / filename).write_text(
                f"# {sec['title']}\n\n{sec['body']}\n", encoding="utf-8")
            sections.append({
                "title": sec["title"], "level": sec.get("level", 1),
                "page_start": None, "page_end": None, "file": filename,
                "chars": len(sec["body"]),
                "tables": count_markdown_tables(sec["body"]),
                "source_file": str(f.name),
            })

    if not sections:
        raise ParseError("呢個壓縮檔入面嘅文字檔都係空嘅。")

    meta = {"title": book_title, "creator": "", "language": "", "identifier": ""}
    toc_lines = [f"# {book_title} — 目錄", "",
                 f"共 {len(sections)} 節，{sum(s['chars'] for s in sections):,} 字", ""]
    toc_lines += [f"{i:>4}. [{s['title']}]({s['file']}) — {s['chars']:,} 字"
                  for i, s in enumerate(sections, 1)]
    (out_dir / "00-目錄.md").write_text("\n".join(toc_lines) + "\n", encoding="utf-8")

    whole = [f"# {book_title}\n"]
    for s in sections:
        whole.append(f"\n\n<!-- {s['file']} -->\n")
        whole.append((out_dir / s["file"]).read_text(encoding="utf-8"))
    (out_dir / "_全書.md").write_text("\n".join(whole), encoding="utf-8")

    report = finalize_report(sections, book_title, meta, out_dir, source_format, pages=None)
    (out_dir / "meta.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report
