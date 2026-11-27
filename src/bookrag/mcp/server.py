"""MCP server（stdio）—— 11 個工具（§9 / §17）。

⚠️ 設計核心：**冇一個工具會生成文字**。全部只做「檢索 + 記錄狀態」，
   生成（答問、出題、批改、總結、翻譯）由接上嘅 AI 助手做。

啟動：`bookrag mcp`（或者 `python -m bookrag mcp`）。
任何支援 MCP 嘅客戶端都用得（WorkBuddy、Claude Desktop、Cursor……）。
"""
from __future__ import annotations

from pathlib import Path

from .. import config, db
from ..retrieve import SearchEngine
from . import tools
from .compat import create_server, tool_names

SERVER_NAME = "smart-library"

# 每個工具嘅 description 都必須包含呢段（§11 / §17）
ANTI_HALLUCINATION = (
    "只可以根據回傳內容作答。回傳 found=false 就同用戶講「書入面搵唔到」，"
    "唔准用自己嘅知識補。藥名、劑量、數字、分期必須逐字引用原文。"
    "每個事實都要附 citation。"
)

INSTRUCTIONS = (
    "呢個係一個本機書庫檢索伺服器（書本原文全部留喺用戶自己部電腦）。"
    "你（AI 助手）扮演温習導師：問答、總結、出題、批改、追蹤弱項。\n\n"
    "規矩：\n"
    "1. 所有事實都要由工具回傳嘅原文得出，並且附上 citation。\n"
    "2. 搵唔到就照直講「書入面搵唔到」，唔准用自己嘅知識補。\n"
    "3. 藥名、劑量、數字、分期必須逐字引用原文，唔准改寫。\n"
    "4. 出題用 question_sources（佢唔會出題，只回原文素材）；"
    "批改用 answer_key（佢唔會判斷對錯，只回原文）。\n"
    "5. 出完題／批改完，記得呼叫 record_progress 記錄弱項。\n"
)

# 每個工具嘅 description（照 §17 抄，再加防幻覺規則）
DESCRIPTIONS = {
    "list_books":
        "列出書庫入面所有書（書名、科目、節數、chunk 數、狀態）。"
        "用嚟知道有咩書可以查。",
    "search_book":
        "喺書庫入面做混合檢索（語意 + 關鍵字）。"
        + ANTI_HALLUCINATION,
    "list_sections":
        "列出某一本書嘅目錄（節標題、頁碼、表格數、內容類型）。"
        "用嚟睇書嘅結構，或者搵唔到嘢嘅時候改用 section_id 直接讀。"
        "⚠️ 大書會回過千節，想睇大局請先用 list_chapters。",
    "list_chapters":
        "列出某一本書嘅**章節清單**（章號、章名、頁碼範圍）。"
        "呢個係權威結構（由 PDF 書籤 + 每章重點節推導），"
        "用嚟答「本書有幾章」「每章講咩」、做逐章總結、或者定位某一章。"
        "include_toc=true 會連原始書籤一齊回。",
    "chapter_sections":
        "列出某一章之內嘅所有節（配合 list_chapters 用），"
        "用嚟深入睇單一章節嘅結構。",
    "read_section":
        "讀取某一節嘅完整原文。用嚟做總結、精簡、翻譯。"
        "呢個工具唔經檢索，直接讀原文，所以最可靠。"
        "唔可以改寫原文嘅數字同藥名。",
    "high_yield":
        "推算高頻考點。⚠️ 冇 past papers，呢個係教科書內部信號嘅推算，"
        "唔係真實考試分佈 —— 回傳嘅 caveat 一定要照講俾用戶知。",
    "question_sources":
        "攞出題素材。呢個工具唔會出題 —— 佢回傳原文 + 提示，"
        "由你（AI 助手）根據原文出題。每題必須附 citations，"
        "冇引用嘅題目要丟棄。出完題應該呼叫 record_progress。",
    "answer_key":
        "攞批改依據。回傳相關原文，由你對照原文評分同指出遺漏點。"
        "唔准用自己嘅知識判斷對錯。",
    "record_progress":
        "記錄一次作答結果，用 SM-2 更新複習排程。"
        "correct=true 代表答對，false 代表答錯。",
    "due_review":
        "睇今日要温咩（到期嘅 topic + 最弱項摘要）。",
}


def describe(name: str) -> str:
    """工具嘅完整 description = 基礎說明 + 防幻覺規則（§9 / §11 / §17）。

    ⚠️ **每個**工具都要帶防幻覺規則，唔可以只係 search_book 有。
    """
    base = DESCRIPTIONS.get(name, "")
    if name in ("list_books", "list_sections", "list_chapters",
                "chapter_sections", "due_review"):
        # 呢幾個唔會回傳醫學內容，唔需要加
        return base
    return f"{base} {ANTI_HALLUCINATION}"


def build_server(db_path: Path | None = None):
    """建立並註冊好 11 個工具嘅 MCP server。"""
    config.ensure_home()
    if db_path is None:
        db.init_db()
    engine = SearchEngine(db_path=db_path)

    server = create_server(SERVER_NAME, instructions=INSTRUCTIONS)

    def register(fn):
        name = fn.__name__
        server.tool(name=name, description=describe(name))(fn)
        return fn

    @register
    def list_books(subject: str | None = None) -> dict:
        return tools.list_books(engine, subject=subject)

    @register
    def search_book(query: str, book_id: str | None = None,
                    subject: str | None = None, k: int = 8) -> dict:
        return tools.search_book(engine, query, book_id=book_id,
                                 subject=subject, k=k)

    @register
    def list_sections(book_id: str) -> dict:
        return tools.list_sections(engine, book_id)

    @register
    def list_chapters(book_id: str, include_toc: bool = False) -> dict:
        return tools.list_chapters(engine, book_id, include_toc=include_toc)

    @register
    def chapter_sections(book_id: str, chapter_idx: int) -> dict:
        return tools.chapter_sections(engine, book_id, chapter_idx)

    @register
    def read_section(book_id: str, section_id: str | None = None,
                     match: str | None = None, part: int = 1) -> dict:
        return tools.read_section(engine, book_id, section_id=section_id,
                                  match=match, part=part)

    @register
    def high_yield(subject: str | None = None, book_id: str | None = None,
                   top_n: int = 20) -> dict:
        return tools.high_yield(engine, subject=subject, book_id=book_id,
                                top_n=top_n)

    @register
    def question_sources(topic: str, qtype: str = "mcq", n: int = 5,
                         subject: str | None = None,
                         book_id: str | None = None) -> dict:
        return tools.question_sources(engine, topic, qtype=qtype, n=n,
                                      subject=subject, book_id=book_id)

    @register
    def answer_key(topic: str, question: str, user_answer: str | None = None,
                   subject: str | None = None) -> dict:
        return tools.answer_key(engine, topic, question,
                                user_answer=user_answer, subject=subject)

    @register
    def record_progress(topic: str, correct: bool, subject: str = "",
                        quality: int | None = None,
                        notes: str | None = None) -> dict:
        return tools.record_progress(engine, topic, correct, subject=subject,
                                     quality=quality, notes=notes)

    @register
    def due_review(subject: str | None = None, limit: int = 10) -> dict:
        return tools.due_review(engine, subject=subject, limit=limit)

    server._bookrag_engine = engine   # 方便測試
    return server


def run(db_path: Path | None = None) -> None:
    """以 stdio 啟動（AI 助手會用呢個模式拉起）。"""
    build_server(db_path).run(transport="stdio")


__all__ = ["build_server", "run", "SERVER_NAME", "DESCRIPTIONS",
           "ANTI_HALLUCINATION", "describe", "tool_names"]
