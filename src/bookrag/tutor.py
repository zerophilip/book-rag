"""導師層：弱項記錄 + SM-2 複習排程（§9.8 / §9.9）。

⚠️ 呢個模組**唔會生成任何文字**，只做計算同狀態記錄。
"""
from __future__ import annotations

import sqlite3
import time

EASE_MIN = 1.3
EASE_DEFAULT = 2.5
DAY = 86400

# 標記／考點關鍵詞（high_yield 用）
HIGHLIGHT_MARKERS = [
    "high-yield", "high yield", "clinical pearl", "key point", "key learning",
    "learning objective", "pitfall", "mnemonic", "important",
    "考點", "考点", "重點", "重点", "高頻", "高频", "必考", "記住", "记住",
]


def sm2(ease: float, interval_days: float, attempts: int,
        correct: bool, quality: int | None = None) -> tuple[float, float]:
    """SM-2 排程。回傳 (新 ease, 新 interval_days)。

    規格（§9.8）：correct → ease 微調、interval 乘大；錯 → interval 重設為 1 日。
    """
    if quality is None:
        quality = 4 if correct else 1
    quality = max(0, min(5, int(quality)))

    if quality < 3:
        new_ease = max(EASE_MIN, ease - 0.2)
        return new_ease, 1.0

    new_ease = max(EASE_MIN, ease + (0.1 - (5 - quality) * 0.08))
    if interval_days <= 0:
        new_interval = 1.0
    elif interval_days < 6:
        new_interval = 6.0
    else:
        new_interval = round(interval_days * new_ease, 1)
    return new_ease, new_interval


def record_progress(conn: sqlite3.Connection, topic: str, correct: bool,
                    subject: str = "", quality: int | None = None,
                    notes: str | None = None) -> dict:
    """記錄一次作答，更新 SM-2 狀態。"""
    topic = (topic or "").strip()
    if not topic:
        raise ValueError("要記錄進度就一定要有 topic（考點名）。")
    subject = subject or ""

    row = conn.execute(
        "SELECT * FROM progress WHERE topic = ? AND subject = ?",
        (topic, subject)).fetchone()
    ease = row["ease"] if row else EASE_DEFAULT
    interval = row["interval_days"] if row else 0.0
    attempts = (row["attempts"] if row else 0) + 1
    n_correct = (row["correct"] if row else 0) + (1 if correct else 0)

    new_ease, new_interval = sm2(ease, interval, attempts, correct, quality)
    now = int(time.time())
    due_at = now + int(new_interval * DAY)

    conn.execute(
        "INSERT OR REPLACE INTO progress"
        "(topic, subject, attempts, correct, ease, interval_days, due_at,"
        " last_seen, notes)"
        " VALUES (?,?,?,?,?,?,?,?,?)",
        (topic, subject, attempts, n_correct, round(new_ease, 3),
         new_interval, due_at, now, notes if notes is not None else
         (row["notes"] if row else None)))
    conn.commit()

    return {
        "topic": topic, "subject": subject, "attempts": attempts,
        "correct": n_correct,
        "accuracy": round(n_correct / attempts, 3),
        "ease": round(new_ease, 3),
        "interval_days": new_interval,
        "next_review": time.strftime("%Y-%m-%d", time.localtime(due_at)),
        "due_at": due_at,
        "last_result": "正確" if correct else "答錯",
    }


def due_review(conn: sqlite3.Connection, subject: str | None = None,
               limit: int = 10) -> dict:
    """今日要温咩（§9.9）。"""
    now = int(time.time())
    sql = ("SELECT topic, subject, attempts, correct, ease, interval_days,"
           "       due_at, last_seen, notes FROM progress "
           "WHERE due_at IS NOT NULL AND due_at <= ?")
    params: list = [now]
    if subject:
        sql += " AND subject = ?"
        params.append(subject)
    sql += " ORDER BY (CAST(correct AS REAL) / max(attempts,1)) ASC, due_at ASC LIMIT ?"
    params.append(limit)

    due = []
    for r in conn.execute(sql, params):
        d = dict(r)
        d["accuracy"] = round(d["correct"] / max(1, d["attempts"]), 3)
        d["overdue_days"] = max(0, (now - (d["due_at"] or now)) // DAY)
        due.append(d)

    if not due:
        summary = "今日冇 topic 到期。可以出新題，或者用 high_yield 睇下考點。"
    else:
        weakest = min(due, key=lambda d: d["accuracy"])
        summary = (f"今日有 {len(due)} 個 topic 到期，"
                   f"最弱係 {weakest['topic']}"
                   f"（正確率 {weakest['accuracy'] * 100:.0f}%）。")

    total = conn.execute("SELECT count(*) FROM progress").fetchone()[0]
    return {"due": due, "summary": summary,
            "tracked_topics": total, "as_of": now}


def progress_overview(conn: sqlite3.Connection, subject: str | None = None,
                      limit: int = 50) -> list[dict]:
    """全部已追蹤嘅考點（由最弱排起）。"""
    sql = ("SELECT topic, subject, attempts, correct, ease, interval_days,"
           "       due_at, last_seen, notes FROM progress")
    params: list = []
    if subject:
        sql += " WHERE subject = ?"
        params.append(subject)
    sql += " ORDER BY (CAST(correct AS REAL) / max(attempts,1)) ASC LIMIT ?"
    params.append(limit)
    out = []
    for r in conn.execute(sql, params):
        d = dict(r)
        d["accuracy"] = round(d["correct"] / max(1, d["attempts"]), 3)
        out.append(d)
    return out


def save_question(conn: sqlite3.Connection, question: str, answer: str,
                  topic: str = "", subject: str = "", qtype: str = "mcq",
                  citations: str | None = None) -> int:
    """記錄一條出過嘅題（§5.2 questions 表）。"""
    cur = conn.execute(
        "INSERT INTO questions(topic, subject, qtype, question, answer, citations,"
        " created_at) VALUES (?,?,?,?,?,?,?)",
        (topic, subject, qtype, question, answer, citations, int(time.time())))
    conn.commit()
    return int(cur.lastrowid or 0)
