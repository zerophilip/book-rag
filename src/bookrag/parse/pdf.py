"""PDF → Markdown（按標題結構切節，保留表格）。

移植自 `convert_pdf.py`（已實測：24 個表格完整保真、頁碼準確、掃描版偵測）。

保留嘅修正：
  - 陷阱 4：PDF 內嵌 title 係垃圾（macOS Quartz 塞 ' .pdf'）→ 驗證後改用檔名
  - 陷阱 5：`pymupdf4llm` 用 `metadata.page_number`，唔係 `metadata.page`
  - 陷阱 6：標題殘留 `**` 同 `<u>` → 正則清走
  - 陷阱 7：`pages` 參數超出 PDF 頁數會拋錯 → clamp

針對**數碼版** PDF（文字可直接複製）。掃描版要先用 OCR（PaddleOCR / MinerU）。
醫療書嘅分期表、診斷準則、劑量表係考題核心，表格必須保真。
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Callable

from .. import config, outline
from ..cancel import CancelFn, Cancelled
from ..utils import count_markdown_tables, slugify
from . import ParseError, finalize_report

# 進度回呼：progress(已讀頁數, 總頁數)
ProgressFn = Callable[[int, int], None]

HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
MIN_SECTION_CHARS = 200   # 太短嘅節併入上一節（封面、版權頁等）
SCANNED_CHARS_PER_PAGE = 120
SCANNED_MIN_CHARS = 500   # 全書字數低過呢個 = 肯定係掃描版


def clean_heading(text: str) -> str:
    """pymupdf4llm 會把標題包成 **粗體** 或留低 <u> 之類嘅 HTML，要剝走。"""
    text = re.sub(r"^\*+|\*+$", "", text.strip()).strip()
    text = re.sub(r"<[^>]+>", "", text)
    return re.sub(r"\s+", " ", text).strip()


def pick_title(meta: dict, pdf_path: Path) -> str:
    """⚠️ 陷阱 4：PDF 內嵌 title 經常係垃圾（macOS Quartz 會塞 ' .pdf' 之類），要驗證。"""
    raw = (meta.get("title") or "").strip()
    if (len(raw) < 3
            or re.search(r"\.(pdf|docx?|pptx?|epub|xlsx?)$", raw, re.I)
            or raw.startswith(".")):
        return pdf_path.stem
    return raw


def parse_pages(spec: str) -> list[int]:
    """'1-50' → [0..49]（0-based）"""
    if "-" in spec:
        a, b = spec.split("-", 1)
        return list(range(int(a) - 1, int(b)))
    return [int(spec) - 1]


def build_sections(pages: list[dict]) -> list[dict]:
    sections: list[dict] = []
    current: dict | None = None
    for idx, page in enumerate(pages):
        pno = (page.get("metadata") or {}).get("page_number") or (idx + 1)
        for line in (page.get("text") or "").split("\n"):
            match = HEADING_RE.match(line)
            if match:
                if current:
                    sections.append(current)
                current = {"title": clean_heading(match.group(2)),
                           "level": len(match.group(1)), "pages": [pno], "lines": []}
            else:
                if current is None:
                    current = {"title": "開頭", "level": 1, "pages": [pno], "lines": []}
                current["pages"].append(pno)
                current["lines"].append(line)
    if current:
        sections.append(current)
    return sections


def finalize(sections: list[dict]) -> list[dict]:
    """合併太短嘅節，並統計表格數、頁碼範圍。"""
    merged: list[dict] = []
    for sec in sections:
        body = "\n".join(sec["lines"]).strip()
        sec["body"] = body
        if merged and len(body) < MIN_SECTION_CHARS:
            prev = merged[-1]
            prev["body"] += "\n\n" + (f"## {sec['title']}\n\n{body}" if body else "")
            prev["pages"].extend(sec["pages"])
        else:
            merged.append(sec)
    for sec in merged:
        body = sec["body"]
        sec["tables"] = count_markdown_tables(body)
        sec["chars"] = len(body)
        pages = [p for p in sec.get("pages", []) if isinstance(p, int)]
        sec["page_start"] = min(pages) if pages else None
        sec["page_end"] = max(pages) if pages else None
    return merged


def _layout_resources_available() -> bool:
    """PyMuPDF ≥1.28 嘅 layout 模型資源（onnx + yaml）在唔在。

    ⚠️ 陷阱 22：PyInstaller 打包時如果漏收 `pymupdf/layout/resources/`，
       `import pymupdf.layout` **仍然會成功**（`.so` 在 bundle 入面），
       但一 `activate()` 就爆 FileNotFoundError。
       → 唔可以只靠 ImportError 判斷，要主動檢查資源檔本身。
    """
    try:
        import pymupdf
    except Exception:  # noqa: BLE001
        return False
    root = Path(pymupdf.__file__).parent / "layout" / "resources" / "onnx"
    if not root.is_dir():
        return False
    try:
        return any(root.glob("layout_*.yaml")) and any(root.glob("layout_*.onnx"))
    except OSError:
        return False


def _to_markdown_batched(pymupdf4llm, pdf_path: Path, page_list: list[int],
                         layout_ok: bool,
                         progress: ProgressFn | None,
                         should_cancel: CancelFn | None) -> list[dict]:
    """分批解析，每批之間報進度 + 檢查取消。

    ⚠️ 陷阱 29：**`pymupdf4llm` 完全冇進度回呼。**
       `helpers/progress.py` 只係一條寫 stdout 嘅文字進度條，
       而 `document_layout.py:1425` 個 parse loop 係單進程 serial，
       一個 `to_markdown(pages=None)` 就要等成本書解析完 ——
       2009 頁嘅書實測 11 分鐘，期間 UI 只有 0%。
       唯一做法：**喺我哋自己層面切批**，每批完就報一次進度。

    ⚠️ 分批唔會搞亂頁碼：`metadata["page_number"]` 係 PDF 嘅**真頁碼**
       （1-based），唔係批次內嘅索引 —— 2026-10-16 實測
       `pages=[500,501,502]` 回 `page_number` 501/502/503。✓

    ⚠️ 代價：每批會重新載入一次 layout 模型（實測約 +0.3 秒/批）。
       100 頁一批 → 2009 頁書多約 6 秒，換到 21 次進度更新，抵。
    """
    total = len(page_list)
    raw_pages: list[dict] = []
    fallback_used = not layout_ok

    # 先報一次 (0, total) —— 等 UI 即刻知道「共 2009 頁」，
    # 而唔係等到第一批解析完（可能成 30 秒）先有數字。
    if progress:
        progress(0, total)

    for start in range(0, total, config.PARSE_BATCH_PAGES):
        if should_cancel and should_cancel():
            raise Cancelled()

        batch = page_list[start:start + config.PARSE_BATCH_PAGES]
        try:
            chunk = pymupdf4llm.to_markdown(str(pdf_path), page_chunks=True,
                                            pages=batch)
        except Exception as exc:  # noqa: BLE001
            # 陷阱 22 後備：如果係 layout 相關錯誤（例如資源中途唔齊），
            # 關掉 layout 再由呢一批重新試，好過直接放棄成本書。
            if not fallback_used and "layout" in str(exc).lower():
                try:
                    pymupdf4llm.use_layout(False)
                except Exception:  # noqa: BLE001
                    pass
                fallback_used = True
                try:
                    chunk = pymupdf4llm.to_markdown(str(pdf_path),
                                                    page_chunks=True, pages=batch)
                except Exception as exc2:  # noqa: BLE001
                    raise ParseError(f"讀取 PDF 內容失敗：{exc2}") from exc2
            else:
                raise ParseError(f"讀取 PDF 內容失敗：{exc}") from exc

        raw_pages.extend(chunk or [])
        if progress:
            progress(min(start + len(batch), total), total)

    return raw_pages


def convert(pdf_path: Path, out_root: Path, pages: list[int] | None = None,
            progress: ProgressFn | None = None,
            should_cancel: CancelFn | None = None) -> dict:
    import pymupdf
    import pymupdf4llm

    # ⚠️ 陷阱 22：`pymupdf4llm` 一 import 就會「import 得到就強制啟用 layout」。
    #    資源唔齊時要主動降級，否則解析任何 PDF 都硬爆。
    layout_ok = _layout_resources_available()
    if not layout_ok:
        try:
            pymupdf4llm.use_layout(False)
        except Exception:  # noqa: BLE001
            pass

    try:
        doc = pymupdf.open(pdf_path)
    except Exception as exc:  # noqa: BLE001
        raise ParseError(f"開唔到呢個 PDF：{exc}") from exc

    if doc.needs_pass:
        raise ParseError("呢個 PDF 有密碼保護，請先解除密碼再上傳。")
    if doc.page_count == 0:
        raise ParseError("呢個 PDF 冇任何頁面。")

    # ⚠️ 陷阱 7：pages 超出範圍會拋錯 → clamp
    if pages is not None:
        page_list = sorted({p for p in pages if 0 <= p < doc.page_count})
    else:
        page_list = list(range(doc.page_count))
    if not page_list:
        raise ParseError("呢個 PDF 冇任何頁面可以讀。")

    meta = doc.metadata or {}
    bookmarks = doc.get_toc() or []

    raw_pages = _to_markdown_batched(pymupdf4llm, pdf_path, page_list,
                                     layout_ok, progress, should_cancel)

    warnings: list[str] = []
    if not raw_pages:
        raise ParseError("呢個 PDF 抽唔到任何內容。")

    sections = finalize(build_sections(raw_pages))
    chars_per_page = sum(len(p.get("text") or "") for p in raw_pages) / max(1, len(raw_pages))
    total_chars = sum(s["chars"] for s in sections)
    likely_scanned = chars_per_page < SCANNED_CHARS_PER_PAGE

    # ── 章節結構（§7.4 / 陷阱 31） ─────────────────────────────────────
    # ⚠️ 唔可以靠 markdown 標題層級：pymupdf4llm 對複雜排版嘅教科書會出錯
    #    （實測 2,360 節只有 4 個 distinct chapter 值）。改用 PDF 書籤 +
    #    每章開頭嘅 SUMMARY OF KEY POINTS 做錨點，再用頁面 running header 補標題。
    chapters = outline.build_chapters(
        bookmarks, sections,
        page_text=lambda p: doc[p - 1].get_text() if 1 <= p <= doc.page_count else "",
        total_pages=doc.page_count)
    outline.assign_outline(sections, chapters)

    warnings: list[str] = []
    if likely_scanned:
        warnings.append(
            "呢個 PDF 每頁字數極少，好可能係影印本（掃描圖片）。"
            "系統讀唔到文字，要先用 OCR 軟件轉換。")

    # 完全冇文字 → 唔應該照索引一本空白書，直接報白話錯誤
    if likely_scanned and total_chars < SCANNED_MIN_CHARS:
        raise ParseError(
            "呢個 PDF 讀唔到任何文字（每頁只有 "
            f"{chars_per_page:.0f} 個字元），好肯定係影印本（掃描圖片）。\n"
            "解決方法：用 OCR 軟件（例如 Adobe Acrobat、ABBYY、或免費嘅 "
            "PaddleOCR）先轉成可選取文字嘅 PDF，再上傳。")

    title = pick_title(meta, pdf_path)
    out_dir = out_root / slugify(title, 50)
    out_dir.mkdir(parents=True, exist_ok=True)

    records: list[dict] = []
    seen: dict[str, int] = {}
    for i, sec in enumerate(sections, 1):
        name = slugify(sec["title"], 50)
        seen[name] = seen.get(name, 0) + 1
        filename = f"{i:03d}-{name}{'' if seen[name] == 1 else f'-{seen[name]}'}.md"
        (out_dir / filename).write_text(
            f"# {sec['title']}\n\n{sec['body']}\n", encoding="utf-8")
        records.append({
            "title": sec["title"], "level": sec["level"],
            "chapter": sec.get("chapter"), "chapter_idx": sec.get("chapter_idx"),
            "page_start": sec["page_start"], "page_end": sec["page_end"],
            "file": filename, "chars": sec["chars"], "tables": sec["tables"],
        })

    toc = [f"# {title} — 目錄", ""]
    if meta.get("author"):
        toc.append(f"作者：{meta['author']}")
    toc.append(f"共 {len(records)} 節 · {sum(r['chars'] for r in records):,} 字 · "
               f"{sum(r['tables'] for r in records)} 個表格 · 全書 {doc.page_count} 頁"
               + (f" · PDF 書籤 {len(bookmarks)} 個" if bookmarks else ""))
    toc.append("")
    toc += [f"{i:>4}. [{r['title']}]({r['file']}) — p.{r['page_start']} · "
            f"{r['chars']:,} 字" + (f" · {r['tables']} 表" if r["tables"] else "")
            for i, r in enumerate(records, 1)]
    (out_dir / "00-目錄.md").write_text("\n".join(toc) + "\n", encoding="utf-8")

    whole = [f"# {title}\n"]
    for r in records:
        whole.append(f"\n\n<!-- {r['file']} | p.{r['page_start']} -->\n")
        whole.append((out_dir / r["file"]).read_text(encoding="utf-8"))
    (out_dir / "_全書.md").write_text("\n".join(whole), encoding="utf-8")

    doc.close()

    report = finalize_report(records, title, meta, out_dir, "pdf",
                             warnings=warnings, pages=len(raw_pages),
                             chapters=chapters)
    report["chars_per_page"] = round(chars_per_page, 1)
    report["likely_scanned"] = likely_scanned
    report["bookmarks"] = bookmarks[:300]
    report["toc"] = [[int(l), str(t), int(p)] for l, t, p in bookmarks[:5000]]
    (out_dir / "meta.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report
