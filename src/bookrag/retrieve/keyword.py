"""關鍵字路：SQLite FTS5 + trigram tokenizer（§8）。

⚠️ 陷阱 2：中文**必須**用 `trigram` tokenizer。
   默認 `unicode61` 會把成句中文當一個 token → 搜「診斷準則」係 0 命中。

⚠️ 陷阱 3：多詞查詢唔可以整句當短語 MATCH。
   「尚皮耶 波岡斯 川普」唔會連續出現，當短語處理會變 0 命中（實測踩過）。
   做法：**逐詞 OR**，按命中詞數排序。

短詞（< 3 字元）trigram 索引唔到 → 退回 LIKE。

長中文詞（冇空格分隔）額外處理：一個 8 字嘅中文詞，整句當短語 MATCH 通常 0 命中
（例如「心衰竭嘅診斷準則」唔會逐字連續出現）。做法係把長詞切成 4 字窗口再 OR，
每個查詢詞最多貢獻 1 分 —— 保留「命中詞數」語意，同時大幅提升召回。

⚠️ 陷阱 34：單詞命中會令**無關查詢**都「搵到嘢」。
   實測：「點樣用 Python 寫一個 web scraper」→ 五個詞之中只有 `web` 命中
   （書入面嘅網址），就當成搵到，回 3 條無關結果。
   做法：**多詞查詢要求至少命中 2 個詞**。單詞查詢（例如 `apixaban`、
   `CHA2DS2-VASc`）維持 1 個就夠 —— 嗰啲詞本身已經好有辨識度。
"""
from __future__ import annotations

import re
import sqlite3

# 切詞：空白、中英逗號、頓號、分號、斜線
TERM_SPLIT_RE = re.compile(r"[\s,，、;；/|]+")
TRIGRAM_MIN = 3          # trigram 最少 3 個字元
CJK_WINDOW = 4           # 長中文詞切窗口大細
CJK_MIN_LEN = 6          # 幾長嘅中文詞先值得切窗口
DISTINCTIVE_LEN = 6      # 幾長嘅命中詞算「夠獨特」（陷阱 34）

CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\u3040-\u30ff]")


def split_terms(query: str) -> list[str]:
    """把查詢切成詞。清走引號同空白。"""
    return [t.strip().strip('"\'') for t in TERM_SPLIT_RE.split(query or "")
            if t.strip().strip('"\'')]


def _is_cjk_heavy(text: str) -> bool:
    """係咪以中日韓文字為主（唔含空格）。"""
    if not text:
        return False
    return len(CJK_RE.findall(text)) / len(text) >= 0.6


def expand_term(term: str) -> list[str]:
    """把一個查詢詞展開成幾個 FTS 子句（長中文詞切 4 字窗口）。"""
    if len(term) >= CJK_MIN_LEN and _is_cjk_heavy(term):
        windows = [term[i:i + CJK_WINDOW]
                   for i in range(len(term) - CJK_WINDOW + 1)]
        # 去重，保留原詞一齊試
        seen: list[str] = []
        for w in windows:
            if w not in seen:
                seen.append(w)
        return seen or [term]
    return [term]


def _fts_clause(subterms: list[str]) -> str:
    return " OR ".join(f'"{t}"' for t in subterms)


def keyword_search(conn: sqlite3.Connection, query: str, k: int,
                   book_id: str | None = None,
                   book_ids: set[str] | None = None) -> list[tuple[str, float]]:
    """逐個詞查再合併，按命中詞數排序。回傳 [(chunk_id, 命中詞數)]。

    `book_id` 係單本書；`book_ids` 係多本（例如一個科目有幾本書）。
    """
    terms = split_terms(query)
    if not terms:
        return []

    allowed = book_ids if book_ids is not None else (
        {book_id} if book_id else None)
    if allowed:
        ids_in = ",".join("?" * len(allowed))
        book_clause = f" AND c.book_id IN ({ids_in})"
        book_params = list(allowed)
    else:
        book_clause = ""
        book_params = []

    scored: dict[str, int] = {}
    matched_terms: dict[str, set[str]] = {}
    for term in terms:
        subterms = [t for t in expand_term(term) if t]
        if not subterms:
            continue
        rows = []
        try:
            long_enough = [t for t in subterms if len(t) >= TRIGRAM_MIN]
            short = [t for t in subterms if len(t) < TRIGRAM_MIN]
            if long_enough:
                sql = ("SELECT f.chunk_id AS id FROM chunks_fts f "
                       "JOIN chunks c ON c.id = f.chunk_id "
                       "WHERE chunks_fts MATCH ?" + book_clause)
                params: list = [_fts_clause(long_enough)] + book_params
                sql += " LIMIT ?"
                params.append(k * 4)
                rows.extend(conn.execute(sql, params).fetchall())
            for st in short:
                sql2 = "SELECT id FROM chunks c WHERE c.text LIKE ?" + book_clause
                p2: list = [f"%{st}%"] + book_params
                sql2 += " LIMIT ?"
                p2.append(k * 4)
                rows.extend(conn.execute(sql2, p2).fetchall())
        except sqlite3.OperationalError:
            # FTS 語法問題 → 退回 LIKE，唔好拋錯
            rows = conn.execute(
                "SELECT id FROM chunks WHERE text LIKE ? LIMIT ?",
                (f"%{term}%", k * 4)).fetchall()

        # 一個查詢詞最多貢獻 1 分（唔理佢命中幾多個窗口）
        for cid in {r["id"] for r in rows}:
            scored[cid] = scored.get(cid, 0) + 1
            matched_terms.setdefault(cid, set()).add(term)

    ranked = sorted(scored.items(), key=lambda x: (-x[1], x[0]))
    # ⚠️ 陷阱 34：多詞查詢要有足夠證據（見 module docstring）
    if len(terms) >= 2:
        ranked = [(cid, n) for cid, n in ranked
                  if n >= 2 or _is_distinctive(matched_terms.get(cid, set()))]
    return [(cid, float(n)) for cid, n in ranked[:k]]


def _is_distinctive(terms_matched: set[str]) -> bool:
    """命中嘅詞入面有冇「夠獨特」嘅（長度 ≥ DISTINCTIVE_LEN）。

    `Framingham`（10 字）、`apixaban`（8 字）、`CHA2DS2-VASc`（12 字）呢類
    一個詞就夠；`web`、`the` 呢類通用短詞就唔夠。
    """
    return any(len(t) >= DISTINCTIVE_LEN for t in terms_matched)
