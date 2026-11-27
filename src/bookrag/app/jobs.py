"""背景工作：執行緒 + 進度寫入 `jobs` 表 + 推送去前端（§10.2 / 5A）。

⚠️ 加入大檔期間 UI 唔可以凍結 → 所有索引工作都喺背景執行緒跑。
⚠️ 進度用 `window.evaluate_js("onProgress({...})")` 主動推去前端，前端唔需要 poll。

⚠️ 陷阱 30：`status` 有三種**結局**，唔可以混淆：
     done      = 做到底，成功
     cancelled = 用戶自己撳「取消」，中途停低（**唔係錯誤**，唔應該出紅色）
     failed    = 真失敗（檔案壞、權限、記憶體不足…）→ 要出白話解決方法
   2026-10-16 實測嘅 bug：一本 2009 頁 PDF 明明**完整入咗庫**，
   但因為用戶中途撳過「取消」，job 被標 `failed` + 「用戶取消咗。」，
   UI 彈「加入唔到」—— 書其實成功，用戶以為失敗。
"""
from __future__ import annotations

import sqlite3
import threading
import time
import uuid
from typing import Callable

from ..cancel import Cancelled

# 內部 stage → 顯示文字（§10.2）
STAGE_TEXT = {
    "parsing": "正在讀取書本…",
    "chunking": "正在整理書本…",
    "embedding": "正在建立索引…",
    "ready": "完成",
    "deleting": "正在移除…",
}

# 5M 字實測約 110 秒 → 用「每節平均秒數」估剩餘時間
SECONDS_PER_SECTION_ESTIMATE = 2.0


def stage_label(stage: str, done: int = 0, total: int = 0) -> str:
    """白話階段文字。⚠️ 唔准出現「chunk」「embedding」等技術詞。

    ⚠️ parsing 嘅 total 係**總頁數**（由 `parse/pdf.py` 分批回報，陷阱 29），
       embedding 嘅 total 係**總節數**。兩個單位唔同，唔可以混。
    """
    base = STAGE_TEXT.get(stage, stage)
    if stage == "embedding" and total:
        return f"{base}（第 {done} 節，共 {total} 節）"
    if stage == "parsing" and total:
        return f"{base}（第 {done} 頁，共 {total} 頁）"
    return base


def _eta_label(seconds: int) -> str:
    if seconds < 60:
        return f"{seconds} 秒"
    return f"{max(1, round(seconds / 60))} 分鐘"


class JobManager:
    """管理背景工作。所有工作都寫入 `jobs` 表（GUI 同其他 process 都睇得到）。"""

    def __init__(self, conn: sqlite3.Connection,
                 on_progress: Callable[[dict], None] | None = None):
        self.conn = conn
        self.on_progress = on_progress
        self._lock = threading.Lock()
        self._threads: dict[str, threading.Thread] = {}
        self._results: dict[str, dict] = {}
        self._extra: dict[str, dict] = {}
        self._cancel: set[str] = set()

    # ── 取消 ──────────────────────────────────────────────────────────
    def cancel(self, job_id: str) -> None:
        self._cancel.add(job_id)

    def is_cancelled(self, job_id: str) -> bool:
        return job_id in self._cancel

    # ── DB ────────────────────────────────────────────────────────────
    def create(self, kind: str, book_id: str | None = None,
               total: int = 0) -> str:
        job_id = uuid.uuid4().hex[:12]
        now = int(time.time())
        with self._lock:
            self.conn.execute(
                "INSERT INTO jobs(id, kind, book_id, stage, total, done, status,"
                " error, created_at, updated_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?)",
                (job_id, kind, book_id, "parsing", total, 0, "running", None,
                 now, now))
            self.conn.commit()
        return job_id

    def update(self, job_id: str, *, stage: str | None = None,
               done: int | None = None, total: int | None = None,
               status: str | None = None, error: str | None = None,
               book_id: str | None = None, extra: dict | None = None) -> dict:
        fields, params = [], []
        for col, val in (("stage", stage), ("done", done), ("total", total),
                         ("status", status), ("error", error),
                         ("book_id", book_id)):
            if val is not None:
                fields.append(f"{col} = ?")
                params.append(val)
        fields.append("updated_at = ?")
        params.append(int(time.time()))
        params.append(job_id)
        if extra:
            self._extra.setdefault(job_id, {}).update(extra)
        with self._lock:
            self.conn.execute(f"UPDATE jobs SET {', '.join(fields)} WHERE id = ?",
                              params)
            self.conn.commit()
        job = self.get(job_id)
        self._emit(job)
        return job

    def get(self, job_id: str) -> dict | None:
        # ⚠️ 一定要拎鎖：`check_same_thread=False` 之下，測試／GUI 嘅輪詢執行緒
        #    同 runner 執行緒會同時用同一個連線。冇鎖嘅話兩邊嘅隱式 cursor 會交錯，
        #    實測會間歇讀到錯嘅 row（例如 status 讀成空字串）。
        #    ⚠️ `update()` 係喺 `with` 區塊**外面**呼叫 `get()` 嘅，所以唔會死鎖。
        with self._lock:
            row = self.conn.execute("SELECT * FROM jobs WHERE id = ?",
                                    (job_id,)).fetchone()
        if not row:
            return None
        return self._decorate(dict(row))

    def recent(self, limit: int = 20) -> list[dict]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT * FROM jobs ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [self._decorate(dict(r)) for r in rows]

    def _decorate(self, job: dict) -> dict:
        job["label"] = stage_label(job.get("stage") or "",
                                   job.get("done") or 0, job.get("total") or 0)
        total, done = job.get("total") or 0, job.get("done") or 0
        # ⚠️ cancelled 保留最後嘅百分比（唔好彈返 0），等用戶睇到「停喺邊度」
        job["percent"] = round(done / total * 100) if total else (
            100 if job.get("status") == "done" else 0)
        job["eta_seconds"] = max(0, int((total - done) * SECONDS_PER_SECTION_ESTIMATE)) \
            if total and job.get("status") == "running" else 0
        job["eta_text"] = ("預計還要 " + _eta_label(job["eta_seconds"])
                           if job["eta_seconds"] > 3 else "")
        job.update(self._extra.get(job.get("id"), {}))
        job["result"] = self._results.get(job.get("id"), {})
        return job

    def _emit(self, job: dict | None) -> None:
        if job and self.on_progress:
            try:
                self.on_progress(job)
            except Exception:  # noqa: BLE001 — 推送失敗唔應該影響索引
                pass

    # ── 執行 ──────────────────────────────────────────────────────────
    def progress_cb(self, job_id: str):
        """回傳一個符合 builder 要求嘅 progress(stage, done, total, extra)。"""
        def cb(stage: str, done: int, total: int, extra: dict) -> None:
            self.update(job_id, stage=stage, done=done, total=total or None)
        return cb

    def run(self, kind: str, work: Callable[[str], dict],
            book_id: str | None = None) -> str:
        """喺背景執行緒跑 `work(job_id)`。回傳 job_id。"""
        job_id = self.create(kind, book_id=book_id)

        def runner() -> None:
            try:
                result = work(job_id) or {}
                self._results[job_id] = result
                # ✅ work 正常回傳 = 真係做到底 = 成功。
                #    ⚠️ 唔可以喺呢度檢查 cancel flag 就標 failed ——
                #    如果做到底咗，成果係真嘅（書已經入庫），標 failed 就係講大話。
                #    真正嘅取消由 work 內部拋 Cancelled 表達（見下面 except）。
                #
                # ⚠️ status / stage / book_id 一定要**一次過**寫（同一個 update）。
                #    以前分兩次 update，中間有個窗口期：輪詢嘅人可能讀到
                #    「status=done 但 book_id 仲係空」——測試實測撞到過。
                self.update(job_id, status="done", stage="ready", error="",
                            book_id=result.get("book_id") or None)
            except Cancelled:
                # 用戶自己撳「取消」→ 中性狀態，唔係錯誤，唔應該出紅色
                self.update(job_id, status="cancelled", error="")
            except Exception as exc:  # noqa: BLE001
                self.update(job_id, status="failed", error=str(exc))
            finally:
                self._threads.pop(job_id, None)

        t = threading.Thread(target=runner, name=f"bookrag-{kind}-{job_id}",
                             daemon=True)
        self._threads[job_id] = t
        t.start()
        return job_id

    def result(self, job_id: str) -> dict:
        return self._results.get(job_id, {})

    def busy(self) -> bool:
        return any(t.is_alive() for t in self._threads.values())
