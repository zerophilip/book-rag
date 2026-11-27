"""章節大綱（§7.4）：由 PDF 書籤 + 內文推導正確嘅章節結構。

**為何需要呢個模組**

原本 `sections.chapter` 係由 markdown 標題層級推導（`parse.assign_chapters`），
但 pymupdf4llm 對排版複雜嘅教科書產生嘅標題層級唔可靠 ——
實測 2009 頁醫療書：2,360 節只有 **4 個** distinct `chapter` 值，
`level` 有 2,356 節都係 6。結果 citation 出現「開頭 · REFERENCES」咁嘅嘢，
agent 想知「本書有幾章、每章幾頁」唯有 fallback 去讀 PDF。呢個模組就係要消滅嗰個 fallback。

**做法（實測驗證）**

1. **錨點** = PDF 書籤 level-1 頁碼 ∪ 每章開頭 `SUMMARY OF KEY POINTS` 節頁碼
   - 呢本書：54 個 level-1（已剔除 Cover / 版次頁）+ 3 個書籤漏標嘅章（Biliary Tree /
     Pancreas / Kidneys，書籤裡被標成 level-2）= **57 章**
2. **標題** = 錨點頁面 running header `CHAPTER N  <Title>`
   （實測 p213 有「CHAPTER 7 The Pancreas」；p212 有「CHAPTER 6 The Biliary Tree and Gallbladder」）
   → 有埋章號。搵唔到就退回 level-1 書籤標題。
3. **範圍** = 錨點頁 → 下一個錨點前一頁

呢個做法唔會亂加嘢：書籤同 key points 節都係原書自己嘅資料，唔係猜。
"""
from __future__ import annotations

import re
from typing import Callable, Iterable

# running header：`CHAPTER 7  The Pancreas` / `CHAPTER 6 The Biliary Tree and Gallbladder`
CHAPTER_HEADER_RE = re.compile(r"^CHAPTER\s+(\d{1,3})\b[\s.:|—-]*(.*)$", re.I)

# 每章開頭嘅官方重點摘要。實測有兩種寫法：`SUMMARY OF KEY POINTS` 同 `SUMMARY KEY POINTS`
KEY_POINTS_RE = re.compile(r"^summary\s+(?:of\s+)?key\s+points\b", re.I)

# level-1 書籤入面唔係章嘅嘢
_JUNK_LV1_RE = re.compile(
    r"^(cover|front matter|title page|copyright|contents|"
    r"index|appendix|glossary|"
    r"\d{1,2}(?:st|nd|rd|th)\s+edition)\b", re.I)

_CLEAN_RE = re.compile(r"[*_~`]+")


def clean(text: str | None) -> str:
    """剝走 markdown 裝飾（`**`、`_`、`~~`、backtick）。"""
    return _CLEAN_RE.sub("", text or "").strip()


def is_key_points(title: str | None) -> bool:
    """係唔係「每章重點摘要」節。"""
    return bool(KEY_POINTS_RE.match(clean(title)))


_PAGE_NUM_RE = re.compile(r"^\d{1,4}$")
_CHAPTER_WORD_RE = re.compile(r"^CHAPTER$", re.I)


def _scan_header(lines: list[str]) -> tuple[int, str] | None:
    """喺一頁嘅文字行入面搵 running header。

    兩種排版都要處理（實測同一本書兩種都有）：
      A. 單行   ：`CHAPTER 7  The Pancreas`
      B. 分三行 ：`CHAPTER` ⏎ `7` ⏎ `The Pancreas`   ← 章首頁通常係咁
    """
    for i, line in enumerate(lines):
        m = CHAPTER_HEADER_RE.match(line)
        if m:
            title = clean(m.group(2))
            if len(title) > 3:
                return int(m.group(1)), title
        if _CHAPTER_WORD_RE.match(line) and i + 2 < len(lines):
            if _PAGE_NUM_RE.match(lines[i + 1]):
                title = clean(lines[i + 2])
                if len(title) > 3:
                    return int(lines[i + 1]), title
    return None


def _title_from_page(page_text: Callable[[int], str] | None, page: int,
                     min_number: int = 0) -> tuple[int | None, str | None]:
    """由頁面 running header 抽 `(章號, 章名)`。

    ⚠️ 只向前搵（page → page+3），**唔可以向前一頁搵**：
       章首頁好多時冇 running header，往前搵會抽到**上一章**嘅 header
       （實測：第 28 章起於 p1017，往前搵會攞到 p1016 嘅「CHAPTER 27 Peripheral Vessels」）。
    ⚠️ 章號一定要**遞增**，否則都係抽到上一章。
    """
    if page_text is None:
        return None, None
    for p in range(page, page + 4):
        try:
            txt = page_text(p) or ""
        except Exception:  # noqa: BLE001 — 抽唔到就算，唔應該搞死解析
            continue
        got = _scan_header([l.strip() for l in txt.split("\n") if l.strip()])
        if got and got[0] > min_number:
            return got
    return None, None


def build_chapters(toc: Iterable[tuple] | None,
                   sections: list[dict],
                   page_text: Callable[[int], str] | None = None,
                   total_pages: int | None = None) -> list[dict]:
    """推導章節清單。

    `toc`        ：PDF 書籤 `[(level, title, page)]`，page 係 1-based PDF 頁碼
    `sections`   ：`finalize()` 出嘅節（要有 `page_start` 同 `title`）
    `page_text`  ：`page -> str`，用嚟抽 running header（可選）
    `total_pages`：最後一章嘅 `page_end` 上限

    回傳 `[{idx, number, title, page_start, page_end, has_key_points}]`
    """
    lv1: dict[int, str] = {}
    for entry in (toc or []):
        level, title, page = (list(entry) + [None, None, None])[:3]
        if level != 1 or page is None:
            continue
        t = clean(title)
        if not t or _JUNK_LV1_RE.match(t):
            continue
        lv1.setdefault(int(page), t)

    kp_pages = sorted({int(s["page_start"]) for s in sections
                       if s.get("page_start") and is_key_points(s.get("title"))})

    anchors = sorted(set(lv1) | set(kp_pages))
    if not anchors:
        return []

    last = total_pages or (10 ** 9)
    chapters: list[dict] = []
    prev_number = 0
    for i, start in enumerate(anchors):
        end = min(anchors[i + 1] - 1 if i + 1 < len(anchors) else last, last)
        number, title = _title_from_page(page_text, start, prev_number)
        if not title:
            title = lv1.get(start)          # 退回書籤標題（冇章號）
        if number:
            prev_number = number
        if not title:
            title = f"第 {i + 1} 章"
        chapters.append({
            "idx": i + 1,
            "number": number,
            "title": title,
            "page_start": start,
            "page_end": end,
            "has_key_points": start in kp_pages,
        })
    return chapters


def chapter_label(ch: dict) -> str:
    """顯示用標籤：`Ch.7 The Pancreas`（冇章號就淨係標題）。"""
    n = ch.get("number")
    return f"Ch.{n} {ch['title']}" if n else ch["title"]


def assign_outline(sections: list[dict], chapters: list[dict]) -> None:
    """按頁碼把章節結構寫入 sections（就地修改）。

    - `chapter`      → `Ch.<n> <章名>`（citation 用）
    - `chapter_idx`  → 章序號（1-based）
    - `level`        → 1 = 章嘅起始節，2 = 其餘
    """
    if not chapters:
        return
    starts = {c["page_start"] for c in chapters}
    for sec in sections:
        page = sec.get("page_start")
        if not page:
            continue
        hit = next((c for c in chapters
                    if c["page_start"] <= page <= c["page_end"]), None)
        if hit is None:
            continue
        sec["chapter"] = chapter_label(hit)
        sec["chapter_idx"] = hit["idx"]
        sec["level"] = 1 if page in starts else 2


__all__ = ["build_chapters", "assign_outline", "chapter_label",
           "clean", "is_key_points"]
