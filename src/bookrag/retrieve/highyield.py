"""高頻考點分析（§9.5）—— 冇題庫時嘅替代方案，基於書本內部信號推算。

方法：按節標題聚類（bigram 相似度 > 0.6 視為同一 topic）
     + 篇幅 + 表格數 + 強調標記加權排序。

⚠️ `caveat` 欄位一定要回，唔可以省 —— 呢個唔係真實考試分佈。
"""
from __future__ import annotations

import re
import sqlite3

from ..tutor import HIGHLIGHT_MARKERS

SIMILARITY_THRESHOLD = 0.6

# 標題前面嘅編號／裝飾
TITLE_NOISE_RE = re.compile(r"^[\s\d\.\-–—:：、)）(（\[\]【】#*]+")
PUNCT_RE = re.compile(r"[\s\.,;:!?，。；：！？、·—\-–_/\\()（）\[\]【】<>《》\"'`]+")

CAVEAT = ("⚠️ 冇 past papers，呢個係教科書內部信號嘅推算，唔係真實考試分佈。"
          "最有效嘅升級係攞到官方 syllabus / blueprint 同任何 past papers。")
METHOD = "按節標題聚類（bigram 相似度 > 0.6）+ 篇幅 + 表格數 + 強調標記加權"


def normalize_title(title: str) -> str:
    t = TITLE_NOISE_RE.sub("", (title or "").strip().lower())
    t = PUNCT_RE.sub(" ", t)
    return re.sub(r"\s+", " ", t).strip()


def bigrams(text: str) -> set[str]:
    compact = text.replace(" ", "")
    if len(compact) < 2:
        return {compact} if compact else set()
    return {compact[i:i + 2] for i in range(len(compact) - 1)}


def similarity(a: str, b: str) -> float:
    """Jaccard 相似度（字元 bigram）。"""
    ba, bb = bigrams(a), bigrams(b)
    if not ba or not bb:
        return 0.0
    return len(ba & bb) / len(ba | bb)


def _fetch_sections(conn: sqlite3.Connection, subject: str | None,
                    book_id: str | None) -> list[dict]:
    sql = ("SELECT s.id, s.book_id, s.title, s.chapter, s.page_start, s.page_end, "
           "       s.char_count, s.table_count, s.content_type, s.path, "
           "       b.title AS book_title, b.subject AS subject "
           "FROM sections s JOIN books b ON b.id = s.book_id WHERE 1=1")
    params: list = []
    if subject:
        sql += " AND b.subject = ?"
        params.append(subject)
    if book_id:
        sql += " AND s.book_id = ?"
        params.append(book_id)
    sql += " ORDER BY s.book_id, s.ordinal"
    return [dict(r) for r in conn.execute(sql, params)]


def _markers_in_text(path: str) -> list[str]:
    """掃節原文，搵強調標記。"""
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as fh:
            text = fh.read(200_000).lower()
    except OSError:
        return []
    return [m for m in HIGHLIGHT_MARKERS if m.lower() in text]


def high_yield(conn: sqlite3.Connection, subject: str | None = None,
               book_id: str | None = None, top_n: int = 20) -> dict:
    """聚類 + 加權 → 高頻考點清單。"""
    rows = _fetch_sections(conn, subject, book_id)
    if not rows:
        return {"topics": [], "method": METHOD, "caveat": CAVEAT,
                "note": "書庫入面冇相關嘅書。"}

    # 聚類：逐節歸入最相似嘅既有 cluster
    clusters: list[dict] = []
    for row in rows:
        key = normalize_title(row["title"])
        if not key:
            continue
        best, best_sim = None, 0.0
        for cl in clusters:
            sim = similarity(key, cl["key"])
            if sim > best_sim:
                best, best_sim = cl, sim
        if best is not None and best_sim >= SIMILARITY_THRESHOLD:
            best["sections"].append(row)
        else:
            clusters.append({"key": key, "label": row["title"],
                             "sections": [row]})

    topics = []
    for cl in clusters:
        secs = cl["sections"]
        chars = sum(s["char_count"] or 0 for s in secs)
        tables = sum(s["table_count"] or 0 for s in secs)
        books = {s["book_id"] for s in secs}
        markers: set[str] = set()
        for s in secs:
            markers.update(_markers_in_text(s["path"]))

        # 加權：重複出現（跨書更重要）> 表格 > 標記 > 篇幅
        score = (len(secs) * 3.0 + len(books) * 4.0 + tables * 1.5
                 + len(markers) * 2.0 + min(chars / 5000.0, 4.0))
        citations = []
        seen_cites = set()
        for s in secs:
            from ..cite import cite_row
            c = cite_row(s["book_title"], s)
            if c not in seen_cites:
                seen_cites.add(c)
                citations.append(c)

        topics.append({
            "topic": cl["label"],
            "signals": {
                "sections": len(secs),
                "books": len(books),
                "chars": chars,
                "table_count": tables,
                "markers": sorted(markers),
                "content_types": sorted({s["content_type"] for s in secs
                                         if s["content_type"]}),
            },
            "score": round(score, 2),
            "citations": citations[:5],
            "section_ids": [s["id"] for s in secs][:8],
        })

    topics.sort(key=lambda t: -t["score"])
    return {"topics": topics[:top_n], "method": METHOD, "caveat": CAVEAT,
            "note": None}
