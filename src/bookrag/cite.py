"""引用格式（§11）—— 統一由呢度產生，唔准喺其他地方手砌。

格式：`《<書名>》<章> · <節標題> · p.<頁碼>`

例：`《Harrison's Principles of Internal Medicine 21e》Ch.252 · Heart Failure: Diagnosis · p.1234`
"""
from __future__ import annotations


def cite(book_title: str, section_title: str | None = None,
         chapter: str | None = None,
         page_start: int | None = None, page_end: int | None = None) -> str:
    """砌一條引用字串。缺嘅部分自動省略，唔會出現「None」。"""
    parts = [f"《{book_title}》"]

    head = ""
    if chapter:
        head = str(chapter).strip()
    if section_title:
        head = f"{head} · {section_title}" if head else str(section_title).strip()
    if head:
        parts.append(head)

    if page_start:
        if page_end and page_end != page_start:
            parts.append(f"p.{page_start}-{page_end}")
        else:
            parts.append(f"p.{page_start}")
    return " ".join(parts)


def cite_row(book_title: str, section: dict) -> str:
    """由 section 資料列砌引用。"""
    return cite(
        book_title,
        section_title=section.get("title"),
        chapter=section.get("chapter"),
        page_start=section.get("page_start"),
        page_end=section.get("page_end"),
    )
