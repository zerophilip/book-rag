#!/usr/bin/env python3
"""PDF -> Markdown 轉換器（按標題結構切節，保留表格）

針對**數碼版** PDF（文字可直接複製）。掃描版要先用 OCR（PaddleOCR / MinerU）。

為何唔用 ebooklib 嗰套：PDF 冇章節標記，要由字體大小／版面推斷標題層級；
而且醫療書嘅分期表、診斷準則、劑量表係考題核心，表格必須保真。

輸出（library/<書名>/）：
  NN-<節名>.md   每節一個檔（保留標題層級 + markdown 表格）
  00-目錄.md     節錄清單，附頁碼同表格數
  _全書.md       合併檔
  meta.json      供索引層用嘅 metadata

用法：
  python convert_pdf.py <book.pdf> [-o 輸出目錄] [--pages 1-50]
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pymupdf
import pymupdf4llm

HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
TABLE_ROW_RE = re.compile(r"^\s*\|.*\|\s*$")
MIN_SECTION_CHARS = 200  # 太短嘅節併入上一節（封面、版權頁等）


def clean_heading(text: str) -> str:
    """pymupdf4llm 會把標題包成 **粗體** 或留低 <u> 之類嘅 HTML，要剝走。"""
    text = re.sub(r"^\*+|\*+$", "", text.strip()).strip()
    text = re.sub(r"<[^>]+>", "", text)
    return re.sub(r"\s+", " ", text).strip()


def pick_title(meta: dict, pdf_path: Path) -> str:
    """PDF 內嵌 title 經常係垃圾（macOS Quartz 會塞 ' .pdf' 之類），要驗證。"""
    raw = (meta.get("title") or "").strip()
    if (len(raw) < 3
            or re.search(r"\.(pdf|docx?|pptx?|epub|xlsx?)$", raw, re.I)
            or raw.startswith(".")):
        return pdf_path.stem
    return raw


def slugify(name: str, limit: int = 60) -> str:
    name = re.sub(r'[\\/:*?"<>|\r\n\t]', " ", name)
    name = re.sub(r"\s+", " ", name).strip(" .")
    return (name[:limit].rstrip() or "untitled")


def parse_pages(spec: str) -> list[int]:
    """'1-50' -> [0..49]（0-based）"""
    if "-" in spec:
        a, b = spec.split("-", 1)
        return list(range(int(a) - 1, int(b)))
    return [int(spec) - 1]


def build_sections(pages: list[dict]) -> list[dict]:
    sections: list[dict] = []
    current: dict | None = None
    for idx, page in enumerate(pages):
        pno = page.get("metadata", {}).get("page_number") or (idx + 1)
        for line in (page.get("text") or "").split("\n"):
            match = HEADING_RE.match(line)
            if match:
                if current:
                    sections.append(current)
                current = {"title": clean_heading(match.group(2)), "level": len(match.group(1)),
                           "page": pno, "lines": []}
            else:
                if current is None:
                    current = {"title": "開頭", "level": 1, "page": pno, "lines": []}
                current["lines"].append(line)
    if current:
        sections.append(current)
    return sections


def finalize(sections: list[dict]) -> list[dict]:
    """合併太短嘅節，並統計表格數。"""
    merged: list[dict] = []
    for sec in sections:
        body = "\n".join(sec["lines"]).strip()
        sec["body"] = body
        if merged and len(body) < MIN_SECTION_CHARS:
            merged[-1]["body"] += "\n\n" + (f"## {sec['title']}\n\n{body}" if body else "")
        else:
            merged.append(sec)
    for sec in merged:
        lines = sec["body"].split("\n")
        rows = sum(1 for ln in lines if TABLE_ROW_RE.match(ln))
        sec["tables"] = rows // 3 if rows >= 3 else 0
        sec["chars"] = len(sec["body"])
    return merged


def convert(pdf_path: Path, out_root: Path, pages: list[int] | None = None) -> dict:
    doc = pymupdf.open(pdf_path)
    if pages is not None:
        pages = [p for p in pages if 0 <= p < doc.page_count] or None
    meta = doc.metadata or {}
    bookmarks = doc.get_toc() or []
    raw_pages = pymupdf4llm.to_markdown(str(pdf_path), page_chunks=True, pages=pages)
    sections = finalize(build_sections(raw_pages))
    chars_per_page = sum(len(p.get("text") or "") for p in raw_pages) / max(1, len(raw_pages))

    title = pick_title(meta, pdf_path)
    out_dir = out_root / slugify(title, 50)
    out_dir.mkdir(parents=True, exist_ok=True)

    records, seen = [], {}
    for i, sec in enumerate(sections, 1):
        name = slugify(sec["title"], 50)
        seen[name] = seen.get(name, 0) + 1
        filename = f"{i:03d}-{name}{'' if seen[name] == 1 else f'-{seen[name]}'}.md"
        (out_dir / filename).write_text(
            f"# {sec['title']}\n\n{sec['body']}\n", encoding="utf-8")
        records.append({"index": i, "title": sec["title"], "level": sec["level"],
                        "page": sec["page"], "file": filename,
                        "chars": sec["chars"], "tables": sec["tables"]})

    toc = [f"# {title} — 目錄", ""]
    if meta.get("author"):
        toc.append(f"作者：{meta['author']}")
    toc.append(f"共 {len(records)} 節 · {sum(r['chars'] for r in records):,} 字 · "
               f"{sum(r['tables'] for r in records)} 個表格 · 全書 {doc.page_count} 頁"
               + (f" · PDF 書籤 {len(bookmarks)} 個" if bookmarks else ""))
    toc.append("")
    toc += [f"{r['index']:>4}. [{r['title']}]({r['file']}) — p.{r['page']} · "
            f"{r['chars']:,} 字" + (f" · {r['tables']} 表" if r['tables'] else "")
            for r in records]
    (out_dir / "00-目錄.md").write_text("\n".join(toc) + "\n", encoding="utf-8")

    whole = [f"# {title}\n"]
    for r in records:
        whole.append(f"\n\n<!-- {r['file']} | p.{r['page']} -->\n")
        whole.append((out_dir / r["file"]).read_text(encoding="utf-8"))
    (out_dir / "_全書.md").write_text("\n".join(whole), encoding="utf-8")

    report = {"source": str(pdf_path), "book": title, "meta": meta,
              "out_dir": str(out_dir), "pages": doc.page_count,
              "bookmarks": bookmarks[:300],
              "chars_per_page": round(chars_per_page, 1),
              "likely_scanned": chars_per_page < 120,
              "sections": records, "total_chars": sum(r["chars"] for r in records),
              "total_tables": sum(r["tables"] for r in records)}
    (out_dir / "meta.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 1
    pdf = Path(sys.argv[1]).expanduser()
    out_root = Path(sys.argv[sys.argv.index("-o") + 1]).expanduser() if "-o" in sys.argv \
        else Path(__file__).parent / "library"
    pages = parse_pages(sys.argv[sys.argv.index("--pages") + 1]) if "--pages" in sys.argv else None
    report = convert(pdf, out_root, pages)
    print(f"✓ {report['book']}  ->  {report['out_dir']}")
    print(f"  {len(report['sections'])} 節 · {report['total_chars']:,} 字 · "
          f"{report['total_tables']} 個表格 · {report['pages']} 頁 "
          f"（{report['chars_per_page']} 字/頁）")
    if report["likely_scanned"]:
        print("  ⚠️ 每頁字數極少，呢個 PDF 大機會係掃描版（圖片）→ 要 OCR 先")
    return 0


if __name__ == "__main__":
    sys.exit(main())
