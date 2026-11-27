"""js_api：暴露俾前端嘅方法（§10.8）。

⚠️ 呢層係**薄層** —— 只負責呼叫 index/ 同 retrieve/，唔應該有業務邏輯。
⚠️ 前端唔可以直接讀檔系統 —— 所有操作都要經呢度。
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from .. import config, db, mcpconfig
from ..cancel import Cancelled
from ..index import builder
from ..parse import ParseError
from ..retrieve import SearchEngine
from ..retrieve.fuse import reciprocal_rank_fusion
from ..retrieve.keyword import keyword_search
from ..utils import human_size
from .jobs import JobManager

# 原生檔案選擇器嘅 filter（pywebview 用）
FILE_TYPES = ("書本檔案 (*.pdf;*.epub;*.mobi;*.azw3;*.txt;*.md;*.zip)", "所有檔案 (*.*)")

# 白話錯誤提示（§10.0「錯誤要講解決方法」）
ERROR_HINTS = {
    "calibre": "呢個係 MOBI 檔案，要裝 Calibre 先轉換得到。",
    "scanned": "呢個 PDF 係影印本，系統讀唔到文字。要先用 OCR 軟件轉換。",
    "password": "呢個 PDF 有密碼保護，請先解除密碼。",
}


def friendly_error(exc: Exception) -> str:
    """把例外轉成白話中文 + 解決方法（唔准出 traceback）。"""
    msg = str(exc)
    if isinstance(exc, ParseError):
        return msg
    low = msg.lower()
    if "calibre" in low or "ebook-convert" in low:
        return ERROR_HINTS["calibre"]
    if "password" in low or "encrypted" in low:
        return ERROR_HINTS["password"]
    if isinstance(exc, MemoryError):
        return "部機記憶體唔夠。請先關閉其他程式，再試一次。"
    if isinstance(exc, FileNotFoundError):
        return f"搵唔到呢個檔案：{msg}"
    return f"處理失敗：{msg}\n可以試下重新開一次程式，或者換另一個檔案。"


class Api:
    """前端呼叫嘅入口。所有方法都會回傳 JSON-safe 嘅 dict。"""

    def __init__(self, db_path: Path | None = None):
        config.ensure_home()
        db.init_db(db_path)
        self.db_path = db_path
        self.conn = db.get_conn(db_path)
        self.engine = SearchEngine(conn=self.conn)
        self.window = None
        self.jobs = JobManager(self.conn, on_progress=self._on_job_progress)

    # ── 內部 ──────────────────────────────────────────────────────────
    def set_window(self, window) -> None:
        self.window = window

    def _push(self, fn_name: str, payload: dict) -> None:
        """主動推去前端（唔需要 poll）。"""
        if self.window is None:
            return
        try:
            data = json.dumps(payload, ensure_ascii=False, default=str)
            self.window.evaluate_js(f"window.{fn_name} && window.{fn_name}({data})")
        except Exception:  # noqa: BLE001 — 推送失敗唔應該影響索引
            pass

    def _on_job_progress(self, job: dict) -> None:
        self._push("onProgress", job)

    def _ok(self, **kw) -> dict:
        return {"ok": True, **kw}

    def _err(self, exc: Exception, **kw) -> dict:
        return {"ok": False, "error": friendly_error(exc), **kw}

    # ── 統計 ──────────────────────────────────────────────────────────
    def get_stats(self) -> dict:
        st = self.engine.stats()
        # ⚠️ 前端唔准出現技術詞（TASKS 5.17）→ 對外改名做「內容段落」
        st["passages"] = st.pop("chunks")
        st["home"] = str(config.HOME)
        st["db_size"] = human_size(st["db_bytes"])
        return st

    # ── 加入書本 ──────────────────────────────────────────────────────
    def pick_and_add_books(self) -> dict:
        """開原生檔案選擇器 → 開始加入書本 → 回 job_id。

        ⚠️ 用戶取消要安全返回（唔好拋錯）。
        """
        import webview
        if self.window is None:
            return {"ok": False, "error": "窗口未準備好。"}
        try:
            paths = self.window.create_file_dialog(
                webview.FileDialog.OPEN, allow_multiple=True,
                file_types=FILE_TYPES)
        except Exception as exc:  # noqa: BLE001
            return self._err(exc)
        if not paths:
            return self._ok(cancelled=True, job_id=None)

        files = [Path(p) for p in paths]

        def work(jid: str) -> dict:
            results, warnings, failures = [], [], []
            try:
                for idx, src in enumerate(files, 1):
                    # ⚠️ 取消語意（陷阱 30）：
                    #   已經做完至少一本 → 保住成果，唔好連累（break）
                    #   一本都未做完     → 真係取消，拋 Cancelled 上去
                    #   （以前呢度係無條件 break，然後 runner 一律標 failed，
                    #     令「書明明入咗庫」都被報成失敗。）
                    if self.jobs.is_cancelled(jid):
                        if not results:
                            raise Cancelled()
                        break

                    self.jobs.update(jid, extra={"file": src.name,
                                                 "file_index": idx,
                                                 "file_count": len(files)})

                    def cb(stage: str, done: int, total: int, extra: dict,
                           _idx=idx, _src=src) -> None:
                        self.jobs.update(jid, stage=stage, done=done,
                                         total=total or None,
                                         extra=_meta_extra(_src, _idx, len(files), extra))

                    try:
                        stats = builder.add_book(
                            src, conn=self.conn, progress=cb,
                            should_cancel=lambda: self.jobs.is_cancelled(jid))
                        results.append(stats)
                        warnings.extend(stats.get("warnings", []))
                    except Cancelled:
                        raise   # 唔係「檔案加入唔到」，係用戶自己取消 → 原樣傳上去
                    except Exception as exc:  # noqa: BLE001
                        failures.append({"file": src.name,
                                         "error": friendly_error(exc)})
            finally:
                # 就算中途取消，之前成功嘅書都要即刻見得到
                self.engine.reload()

            return {"books": results, "warnings": warnings,
                    "failures": failures, "job_id": jid}

        job_id = self.jobs.run("add", work)
        return self._ok(job_id=job_id, files=[str(f) for f in files])

    # ── 工作進度 ──────────────────────────────────────────────────────
    def get_job(self, job_id: str) -> dict:
        job = self.jobs.get(job_id)
        if not job:
            return {"ok": False, "error": "搵唔到呢個工作。"}
        return {"ok": True, "job": job}

    def list_jobs(self, limit: int = 20) -> dict:
        return {"ok": True, "jobs": self.jobs.recent(limit)}

    def cancel_job(self, job_id: str) -> dict:
        self.jobs.cancel(job_id)
        return self._ok()

    # ── 書庫 ──────────────────────────────────────────────────────────
    def list_books(self, subject: str | None = None) -> dict:
        books = self.engine.list_books(subject)
        for b in books:
            b["status_label"] = _status_label(b.get("status"))
            b["added_label"] = _date_label(b.get("indexed_at"))
        return {"ok": True, "books": books}

    def get_book(self, book_id: str) -> dict:
        book = self.engine.get_book(book_id)
        if not book:
            return {"ok": False, "error": "搵唔到呢本書。"}
        res = self.engine.list_sections(book_id) or {}
        book["status_label"] = _status_label(book.get("status"))
        book["added_label"] = _date_label(book.get("indexed_at"))
        return {"ok": True, "book": book, "sections": res.get("sections", [])}

    def get_section(self, book_id: str, section_id: str, part: int = 1) -> dict:
        sec = self.engine.read_section(section_id, part)
        if not sec:
            return {"ok": False, "error": "搵唔到呢一節。"}
        return {"ok": True, "section": sec}

    def list_passages(self, book_id: str, limit: int = 500) -> dict:
        """維護者用：睇一本書嘅切塊清單（檢查切塊質素）。

        ⚠️ 前端唔准出現技術詞 → 對外叫「段落」（passage），唔叫 chunk。
        """
        rows = self.conn.execute(
            "SELECT id, section_id, ordinal, chars, has_table, "
            "       substr(text, 1, 160) AS preview "
            "FROM chunks WHERE book_id = ? ORDER BY section_id, ordinal LIMIT ?",
            (book_id, limit))
        passages = []
        for r in rows:
            d = dict(r)
            d["passage_id"] = d.pop("id")
            d["has_table"] = bool(d["has_table"])
            passages.append(d)
        return {"ok": True, "passages": passages, "count": len(passages)}

    def reindex_book(self, book_id: str) -> dict:
        job_id = self.jobs.run(
            "reindex",
            lambda jid: builder.reindex_book(
                book_id, conn=self.conn, progress=self.jobs.progress_cb(jid)),
            book_id=book_id)
        return self._ok(job_id=job_id)

    def remove_book(self, book_id: str) -> dict:
        """移除一本書 —— 三處都要清（markdown + DB + FTS）。"""
        try:
            res = builder.delete_book(book_id, conn=self.conn)
        except Exception as exc:  # noqa: BLE001
            return self._err(exc)
        self.engine.reload()
        return self._ok(**res)

    # ── 檢索測試（進階） ──────────────────────────────────────────────
    def search(self, query: str, book_id: str | None = None, k: int = 8) -> dict:
        """回兩路命中 + RRF 融合排序（§10.6）。"""
        try:
            res = self.engine.search(query, k=k, book_id=book_id)
        except Exception as exc:  # noqa: BLE001
            return self._err(exc)

        # 另外跑一次，攞兩路各自嘅原始排名（俾 QA 睇）
        from ..utils import normalize_query
        q = normalize_query(query)
        vec = self.engine.vector.search(q, 40, book_id) if q else []
        kw = keyword_search(self.conn, q, 40, book_id) if q else []
        fused, detail = reciprocal_rank_fusion({"vec": vec, "kw": kw})
        return self._ok(
            result=res,
            vector_route=[{"passage_id": c, "score": round(s, 4), "rank": i}
                          for i, (c, s) in enumerate(vec, 1)],
            keyword_route=[{"passage_id": c, "hits": int(n), "rank": i}
                           for i, (c, n) in enumerate(kw, 1)],
            fused=[{"passage_id": c, "score": round(s, 5), "rank": i}
                   for i, (c, s) in enumerate(fused[:20], 1)],
        )

    # ── 連接 AI 助手（MCP） ────────────────────────────────────────────
    def get_mcp_guide(self) -> dict:
        """回傳「教任何 AI 助手點接」嘅文字 + JSON 設定。

        ⚠️ 呢個方法**唔會寫入任何檔案** —— 唔綁死任何一個 AI 客戶端。
           用戶自己複製段文字，貼去邊個助手都得。
        """
        try:
            return self._ok(
                app_name=mcpconfig.APP_NAME,
                server_key=mcpconfig.SERVER_KEY,
                command=mcpconfig.mcp_command(),
                json=mcpconfig.mcp_config_json(),
                guide=mcpconfig.connection_guide(),
            )
        except Exception as exc:  # noqa: BLE001
            return self._err(exc)

    def copy_to_clipboard(self, text: str) -> dict:
        """複製文字去系統剪貼板（前端 navigator.clipboard 喺 webview 唔可靠）。"""
        try:
            _copy_to_clipboard(text or "")
        except Exception as exc:  # noqa: BLE001
            return self._err(exc)
        return self._ok()

    # ── 雜項 ──────────────────────────────────────────────────────────
    def open_folder(self, path: str | None = None) -> dict:
        target = Path(path) if path else config.HOME
        try:
            if sys.platform == "darwin":
                subprocess.Popen(["open", str(target)])
            elif sys.platform.startswith("win"):
                subprocess.Popen(["explorer", str(target)])
            else:
                subprocess.Popen(["xdg-open", str(target)])
        except Exception as exc:  # noqa: BLE001
            return self._err(exc)
        return self._ok(path=str(target))

    def get_info(self) -> dict:
        from .. import __version__
        return self._ok(version=__version__, home=str(config.HOME),
                        model=config.model_name(),
                        db_path=str(self.db_path or config.DB_PATH))


# ── 小工具 ────────────────────────────────────────────────────────────
def _copy_to_clipboard(text: str) -> None:
    """用系統原生工具複製（pywebview 入面 navigator.clipboard 唔可靠）。"""
    if sys.platform == "darwin":
        subprocess.run(["pbcopy"], input=text.encode("utf-8"), check=True)
        return
    if sys.platform.startswith("win"):
        # clip.exe 要 UTF-16LE
        subprocess.run(["clip"], input=text.encode("utf-16le"),
                       check=True, shell=False)
        return
    for cmd in (["wl-copy"], ["xclip", "-selection", "clipboard"],
                ["xsel", "--clipboard", "--input"]):
        try:
            subprocess.run(cmd, input=text.encode("utf-8"), check=True)
            return
        except (OSError, subprocess.CalledProcessError):
            continue
    raise RuntimeError("搵唔到複製工具（可以裝 xclip 或者 xsel）。")


def _meta_extra(src: Path, idx: int, total: int, extra: dict) -> dict:
    return {
        "file": src.name, "file_index": idx, "file_count": total,
        "chunks": extra.get("chunks", 0),
        "elapsed": extra.get("elapsed", 0),
    }


def _status_label(status: str | None) -> str:
    return {"ready": "✓ 可用", "pending": "⏳ 等待中", "parsing": "⏳ 讀取中",
            "chunking": "⏳ 整理中", "embedding": "⏳ 建立中",
            "failed": "✗ 失敗"}.get(status or "", "⏳ 處理中")


def _date_label(ts: int | None) -> str:
    if not ts:
        return ""
    import time
    return time.strftime("%Y-%m-%d", time.localtime(ts))
