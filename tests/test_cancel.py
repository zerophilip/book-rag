"""取消語意 + 分批解析進度（陷阱 29 / 30）嘅測試。

背景（2026-10-16 實測嘅 bug）：
  一本 2009 頁 PDF 加入書庫，解析階段要 11 分鐘，但 UI **全程顯示 0%**
  （`builder.add_book` 只報一次 `progress("parsing", 0, 1)`）。
  用戶等唔耐煩撳「取消」→ 但取消檢查只喺「每個檔案開始前」做一次，
  所以解析照跑到底、書**完整入咗庫** —— 但 job 被標 `failed` +
  「用戶取消咗。」，UI 彈「加入唔到」。用戶以為失敗，其實成功。

呢個檔案就係鎖死呢兩件事唔可以再發生：
  A. 解析要有**漸進進度**（分批，每批報一次頁數）
  B. 取消要有**真效果**（中途停 + rollback）而且**唔可以**亂標 failed
"""
from __future__ import annotations

import shutil
import tempfile
import time
from pathlib import Path

import pytest

from bookrag import config, db
from bookrag.app.jobs import JobManager, stage_label
from bookrag.cancel import Cancelled
from bookrag.index import builder
from bookrag.parse import pdf as pdf_parser

FIXTURE = Path(__file__).parent / "fixtures" / "心臟內科温習筆記.md"


# ── fixtures ──────────────────────────────────────────────────────────
@pytest.fixture()
def home():
    d = Path(tempfile.mkdtemp(prefix="bookrag-cancel-"))
    shared = Path.home() / ".bookrag" / "models"
    config.HOME = d
    config.DB_PATH = d / "bookrag.db"
    config.LIBRARY_DIR = d / "library"
    config.UPLOADS_DIR = d / "uploads"
    config.CONFIG_PATH = d / "config.json"
    config.MODELS_DIR = shared if shared.exists() else d / "models"
    config.ensure_home()
    db.init_db()
    yield d
    shutil.rmtree(d, ignore_errors=True)


@pytest.fixture()
def conn(home):
    c = db.get_conn()
    yield c
    c.close()


@pytest.fixture()
def workdir():
    d = Path(tempfile.mkdtemp(prefix="bookrag-cancel-fs-"))
    yield d
    shutil.rmtree(d, ignore_errors=True)


def make_pdf(path: Path, pages: int = 12) -> Path:
    """砌一本有齊文字嘅多頁 PDF（每頁夠字數，唔會被當掃描版）。"""
    import pymupdf
    doc = pymupdf.open()
    for i in range(pages):
        page = doc.new_page()
        page.insert_text((50, 60), f"第 {i + 1} 章 心衰竭", fontsize=18,
                         fontname="china-s")
        y = 90
        for k in range(10):
            page.insert_text(
                (50, y),
                f"第 {i + 1} 頁第 {k + 1} 行：心臟衰竭係一個症候群，"
                f"左心室射血分數低於 40% 叫做 HFrEF，要用利尿劑同 ACEI。",
                fontsize=11, fontname="china-s")
            y += 16
    doc.save(str(path))
    doc.close()
    return path


def wait_job(jm: JobManager, job_id: str, timeout: float = 30.0) -> dict:
    """等背景執行緒收工（唔用 sleep 死等，每 10ms 睇一次）。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = jm.get(job_id)
        if job and job["status"] != "running":
            return job
        time.sleep(0.01)
    raise AssertionError(f"job {job_id} 冇喺 {timeout}s 內完成")


# ══════════════════════════════════════════════════════════════════════
# A. 分批解析 —— 漸進進度（陷阱 29）
# ══════════════════════════════════════════════════════════════════════
def test_parsing_reports_progress_every_batch(workdir, monkeypatch):
    """每批都要報一次進度，而且係 (已讀頁, 總頁) —— 唔可以得一次 0/1。"""
    monkeypatch.setattr(config, "PARSE_BATCH_PAGES", 5)
    pdf = make_pdf(workdir / "書.pdf", pages=12)

    seen: list[tuple[int, int]] = []
    pdf_parser.convert(pdf, workdir / "lib", progress=lambda d, t: seen.append((d, t)))

    assert seen[0] == (0, 12), "要先報 (0, 總頁)，等 UI 即刻知道有幾多頁"
    assert seen[-1] == (12, 12), "最後要報到 100%"
    assert len(seen) >= 3, f"12 頁 / 每批 5 頁 應該至少 3 次進度，實際 {seen}"

    # 進度必須單調遞增，而且總頁數一路都係 12
    dones = [d for d, _ in seen]
    assert dones == sorted(dones), f"進度唔可以倒退：{seen}"
    assert all(t == 12 for _, t in seen), f"總頁數要一致：{seen}"


def test_batching_does_not_change_result(workdir, monkeypatch):
    """⚠️ 分批只影響「幾時報進度」，唔可以改變解析結果（尤其頁碼）。"""
    pdf = make_pdf(workdir / "書.pdf", pages=12)

    monkeypatch.setattr(config, "PARSE_BATCH_PAGES", 1000)
    one_shot = pdf_parser.convert(pdf, workdir / "lib1")

    monkeypatch.setattr(config, "PARSE_BATCH_PAGES", 4)
    batched = pdf_parser.convert(pdf, workdir / "lib2")

    assert len(one_shot["sections"]) == len(batched["sections"])
    assert one_shot["total_chars"] == batched["total_chars"]
    assert ([s["page_start"] for s in one_shot["sections"]] ==
            [s["page_start"] for s in batched["sections"]]), \
        "分批解析之後頁碼唔可以走樣"
    assert ([s["title"] for s in one_shot["sections"]] ==
            [s["title"] for s in batched["sections"]])


def test_parsing_cancel_raises_cancelled(workdir, monkeypatch):
    """批次之間要檢查取消，而且要拋 Cancelled（唔係 ParseError）。"""
    monkeypatch.setattr(config, "PARSE_BATCH_PAGES", 3)
    pdf = make_pdf(workdir / "書.pdf", pages=12)

    calls = {"n": 0}

    def should_cancel() -> bool:
        calls["n"] += 1
        return calls["n"] > 1        # 第一批之後就取消

    with pytest.raises(Cancelled):
        pdf_parser.convert(pdf, workdir / "lib", should_cancel=should_cancel)
    assert calls["n"] == 2, "應該喺第 2 個批次開始前就停"


def test_parsing_cancel_before_any_work(workdir):
    """一開波就取消 → 唔應該寫任何 markdown 出嚟（唔留半本書）。"""
    pdf = make_pdf(workdir / "書.pdf", pages=12)
    out = workdir / "lib"

    with pytest.raises(Cancelled):
        pdf_parser.convert(pdf, out, should_cancel=lambda: True)

    if out.exists():
        assert not list(out.rglob("*.md")), "取消咗但係已經寫咗 markdown 出嚟"


# ══════════════════════════════════════════════════════════════════════
# B1. 索引層 —— 取消要 rollback（陷阱 30）
# ══════════════════════════════════════════════════════════════════════
def test_index_cancel_rolls_back_everything(home, conn):
    """取消之後唔可以留低「有節冇塊」嘅爛書 —— 三處都要清乾淨。"""
    calls = {"n": 0}

    def should_cancel() -> bool:
        calls["n"] += 1
        return calls["n"] > 2        # 做到第 2 節之後取消

    with pytest.raises(Cancelled):
        builder.add_book(FIXTURE, conn=conn, should_cancel=should_cancel)

    for table in ("books", "sections", "chunks", "chunks_fts"):
        n = conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
        assert n == 0, f"取消之後 {table} 仲有 {n} 條（rollback 唔乾淨）"

    assert builder.integrity_check(conn)["consistent"]


def test_index_without_cancel_still_works(home, conn):
    """對照組：唔取消就要正常入庫（確保新參數冇改壞正常路徑）。"""
    stats = builder.add_book(FIXTURE, conn=conn)
    assert stats["sections"] > 0 and stats["chunks"] > 0
    assert conn.execute("SELECT count(*) FROM books").fetchone()[0] == 1


def test_should_cancel_defaults_to_none(home, conn):
    """新參數係可選嘅 —— 唔傳都要跑得（向後兼容）。"""
    stats = builder.add_book(FIXTURE, conn=conn, should_cancel=None)
    assert stats["chunks"] > 0


# ══════════════════════════════════════════════════════════════════════
# B2. Job 狀態語意（陷阱 30 嘅核心）
# ══════════════════════════════════════════════════════════════════════
def test_job_done_even_if_cancel_was_requested(home, conn):
    """⚠️ 最關鍵嘅一個：work 做到底 = 成功。

    舊行為：用戶撳過取消 → runner 見到 flag 就標 failed，
           但書其實已經完整入庫 → UI 彈「加入唔到」（講大話）。
    新行為：work 正常回傳 → 標 done。
    """
    jm = JobManager(conn)

    def work(jid: str) -> dict:
        jm.cancel(jid)                    # 用戶中途撳咗取消
        return {"book_id": "some-book"}   # 但工作其實做完了

    job = wait_job(jm, jm.run("add", work))
    assert job["status"] == "done", "做到底就係成功，唔可以標 failed"
    assert job["error"] == ""
    assert job["book_id"] == "some-book"


def test_job_cancelled_is_not_failed(home, conn):
    """真取消 → status = cancelled，而且唔應該有錯誤訊息（唔係錯誤）。"""
    jm = JobManager(conn)

    def work(jid: str) -> dict:
        raise Cancelled()

    job = wait_job(jm, jm.run("add", work))
    assert job["status"] == "cancelled"
    assert job["error"] == "", "取消唔係錯誤，唔應該有 error 文字"


def test_job_real_failure_still_fails(home, conn):
    """對照組：真失敗要照樣標 failed + 帶錯誤訊息。"""
    jm = JobManager(conn)

    def work(jid: str) -> dict:
        raise RuntimeError("模擬爆硬碟")

    job = wait_job(jm, jm.run("add", work))
    assert job["status"] == "failed"
    assert "爆硬碟" in job["error"]


def test_job_cancelled_keeps_last_percent(home, conn):
    """取消之後百分比要保留（等用戶睇到停喺邊），唔可以彈返 0。"""
    jm = JobManager(conn)

    def work(jid: str) -> dict:
        jm.update(jid, stage="embedding", done=2360, total=2360)
        raise Cancelled()

    job = wait_job(jm, jm.run("add", work))
    assert job["status"] == "cancelled"
    assert job["percent"] == 100


# ══════════════════════════════════════════════════════════════════════
# B3. 顯示文字
# ══════════════════════════════════════════════════════════════════════
def test_stage_label_shows_pages_while_parsing():
    """解析階段要顯示頁數 —— 唔可以再係死板「正在讀取書本…」。"""
    label = stage_label("parsing", 300, 2009)
    assert "300" in label and "2009" in label and "頁" in label


def test_stage_label_shows_sections_while_embedding():
    label = stage_label("embedding", 12, 46)
    assert "12" in label and "46" in label and "節" in label


def test_stage_label_parsing_without_total_is_plain():
    """未知道總頁數之前（total=0）唔應該顯示「共 0 頁」。"""
    assert stage_label("parsing", 0, 0) == "正在讀取書本…"


def test_stage_label_no_technical_jargon():
    """⚠️ TASKS 5.17：唔准出現 chunk / embedding 等技術詞。"""
    for stage in ("parsing", "chunking", "embedding"):
        text = stage_label(stage, 1, 10)
        for bad in ("chunk", "embed", "vector", "embedding"):
            assert bad not in text.lower(), f"{stage} 出現咗技術詞「{bad}」"
