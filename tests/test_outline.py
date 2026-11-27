"""章節大綱測試（§7.4 / 陷阱 31）。

⚠️ 唔會讀真 PDF：用合成 toc / sections / page_text 驗證推導邏輯。
"""
from __future__ import annotations

import pytest

from bookrag import outline


# ── clean / is_key_points ─────────────────────────────────────────────
@pytest.mark.parametrize("raw,want", [
    ("**SUMMARY OF KEY POINTS**", True),
    ("~~SUMMARY KEY POINTS~~", True),
    ("SUMMARY OF KEY POINTS", True),
    ("Summary of Key Points", True),
    ("~~Key Points of Ultrasound Elastography~~", False),
    ("Key Points", False),
    ("SUMMARY", False),
])
def test_is_key_points(raw, want):
    assert outline.is_key_points(raw) is want


def test_clean_strips_markdown():
    assert outline.clean("~~REFERENCES~~") == "REFERENCES"
    assert outline.clean("_Linear Arrays_") == "Linear Arrays"
    assert outline.clean("**Bold**") == "Bold"


# ── build_chapters ────────────────────────────────────────────────────
TOC = [
    (1, "Cover", 1),
    (1, "5TH EDITION", 3),
    (1, "Physics of Ultrasound", 4),
    (2, "Some Subsection", 10),
    (1, "The Liver", 77),
    (1, "The Spleen", 142),
    (2, "THE BILIARY TREE", 169),      # 書籤漏標成 level-2
]


def _secs(pages_titles):
    return [{"ordinal": i, "title": t, "page_start": p}
            for i, (p, t) in enumerate(pages_titles, 1)]


def test_cover_and_edition_pages_are_not_chapters():
    secs = _secs([(4, "SUMMARY OF KEY POINTS"), (77, "SUMMARY OF KEY POINTS"),
                  (142, "SUMMARY OF KEY POINTS"), (168, "SUMMARY OF KEY POINTS")])
    chs = outline.build_chapters(TOC, secs)
    titles = [c["title"] for c in chs]
    assert "Cover" not in titles and "5TH EDITION" not in titles
    assert len(chs) == 4, titles


def test_key_points_page_becomes_chapter_anchor():
    """書籤漏標嘅章（p168）都要靠 key points 節捉到。"""
    secs = _secs([(4, "SUMMARY OF KEY POINTS"), (77, "SUMMARY OF KEY POINTS"),
                  (142, "SUMMARY OF KEY POINTS"), (168, "SUMMARY OF KEY POINTS")])
    chs = outline.build_chapters(TOC, secs)
    assert [c["page_start"] for c in chs] == [4, 77, 142, 168]


def test_page_ranges_are_contiguous():
    secs = _secs([(4, "SUMMARY OF KEY POINTS"), (77, "SUMMARY OF KEY POINTS"),
                  (142, "SUMMARY OF KEY POINTS"), (168, "SUMMARY OF KEY POINTS")])
    chs = outline.build_chapters(TOC, secs, total_pages=200)
    assert [(c["page_start"], c["page_end"]) for c in chs] == [
        (4, 76), (77, 141), (142, 167), (168, 200)]


def test_running_header_supplies_number_and_clean_title():
    secs = _secs([(4, "SUMMARY OF KEY POINTS"), (77, "SUMMARY OF KEY POINTS")])
    pages = {4: "CHAPTER\n1\nPhysics of Ultrasound\nAuthor Name\n",
             77: "CHAPTER 4  The Liver\n100\n"}
    chs = outline.build_chapters(TOC, secs, page_text=lambda p: pages.get(p, ""))
    assert (chs[0]["number"], chs[0]["title"]) == (1, "Physics of Ultrasound")
    assert (chs[1]["number"], chs[1]["title"]) == (4, "The Liver")


def test_falls_back_to_bookmark_title_when_no_header():
    secs = _secs([(4, "SUMMARY OF KEY POINTS"), (77, "SUMMARY OF KEY POINTS")])
    chs = outline.build_chapters(TOC, secs, page_text=lambda p: "")
    assert chs[0]["title"] == "Physics of Ultrasound"   # 來自 level-1 書籤
    assert chs[0]["number"] is None


def test_header_from_previous_chapter_is_rejected():
    """⚠️ 章首頁冇 header 時，唔可以抽到上一章嘅（實測第 28 章撞過）。"""
    secs = _secs([(100, "SUMMARY OF KEY POINTS"), (200, "SUMMARY OF KEY POINTS")])
    toc = [(1, "Chapter One", 100), (1, "Chapter Two", 200)]
    pages = {
        100: "CHAPTER 1  Chapter One\n",
        200: "",                       # 本章首頁冇 header
        201: "CHAPTER 1  Chapter One\n",   # 殘留上一章 header
        202: "CHAPTER 2  Chapter Two\n",   # 真正嘅
    }
    chs = outline.build_chapters(toc, secs, page_text=lambda p: pages.get(p, ""))
    assert chs[1]["title"] == "Chapter Two"
    assert chs[1]["number"] == 2


def test_looks_forward_not_backward():
    """只向前搵 header —— 向前一頁搵會攞到上一章。"""
    secs = _secs([(100, "SUMMARY OF KEY POINTS"), (200, "SUMMARY OF KEY POINTS")])
    toc = [(1, "Alpha", 100), (1, "Beta", 200)]
    pages = {99: "CHAPTER 1  Alpha\n", 100: "CHAPTER 1  Alpha\n",
             200: "CHAPTER 2  Beta\n"}
    chs = outline.build_chapters(toc, secs, page_text=lambda p: pages.get(p, ""))
    assert chs[1]["title"] == "Beta"


def test_empty_toc_and_no_key_points_returns_empty():
    assert outline.build_chapters([], _secs([(1, "Intro")])) == []


# ── assign_outline ────────────────────────────────────────────────────
def test_assign_outline_sets_chapter_and_level():
    chapters = [
        {"idx": 1, "number": 1, "title": "Physics", "page_start": 4,
         "page_end": 76, "has_key_points": True},
        {"idx": 2, "number": 2, "title": "Liver", "page_start": 77,
         "page_end": 141, "has_key_points": True},
    ]
    secs = [
        {"ordinal": 1, "title": "SUMMARY OF KEY POINTS", "page_start": 4},
        {"ordinal": 2, "title": "Doppler", "page_start": 20},
        {"ordinal": 3, "title": "SUMMARY OF KEY POINTS", "page_start": 77},
    ]
    outline.assign_outline(secs, chapters)
    assert secs[0]["chapter"] == "Ch.1 Physics" and secs[0]["level"] == 1
    assert secs[1]["chapter"] == "Ch.1 Physics" and secs[1]["level"] == 2
    assert secs[2]["chapter"] == "Ch.2 Liver"


def test_assign_outline_ignores_sections_before_first_chapter():
    chapters = [{"idx": 1, "number": 1, "title": "X", "page_start": 10,
                 "page_end": 20, "has_key_points": True}]
    secs = [{"ordinal": 1, "title": "Cover", "page_start": 1},
            {"ordinal": 2, "title": "Body", "page_start": 12}]
    outline.assign_outline(secs, chapters)
    assert secs[0].get("chapter") is None
    assert secs[1]["chapter"] == "Ch.1 X"


def test_chapter_label_without_number():
    assert outline.chapter_label({"number": None, "title": "Virtual"}) == "Virtual"
    assert outline.chapter_label({"number": 7, "title": "Pancreas"}) == "Ch.7 Pancreas"
