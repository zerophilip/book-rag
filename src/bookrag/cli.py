"""命令列入口（§4 / TASKS 0.4）。

子命令：init / serve / mcp / index / convert / mcp-config / search / books /
        sections / read / stats / integrity / remove / due
"""
from __future__ import annotations

import argparse
import json
import signal
import sys
import threading
import time
from pathlib import Path

from . import config, db, mcpconfig
from .cancel import Cancelled
from .index import builder
from .parse import FORMAT_LABELS, ParseError, parse_book
from .retrieve import SearchEngine
from .utils import human_duration, human_size


# ── Ctrl-C 取消（陷阱 30） ────────────────────────────────────────────
# 第一次 Ctrl-C = 禮貌取消（等解析／索引跑完當前嘅一批／一節先停）；
# 第二次 Ctrl-C = 強制即死（回復預設 SIGINT 行為）。
_cancel_flag = threading.Event()


def _install_sigint_cancel() -> None:
    """把 Ctrl-C 變成協作式取消，而唔係即刻炸一個 KeyboardInterrupt。"""
    _cancel_flag.clear()

    def _handler(signum, frame):  # noqa: ANN001, ARG001
        _cancel_flag.set()
        sys.stderr.write("\n  ⏹  收到中斷 —— 正在取消，請稍等…"
                         "（再按一次 Ctrl-C 就即刻強制結束）\n")
        signal.signal(signal.SIGINT, signal.SIG_DFL)

    try:
        signal.signal(signal.SIGINT, _handler)
    except ValueError:
        pass   # 唔喺主執行緒（例如測試）→ 靜靜略過


# ── 進度顯示 ──────────────────────────────────────────────────────────
STAGE_TEXT = {
    "parsing": "正在讀取書本…",
    "chunking": "正在整理書本…",
    "embedding": "正在建立索引…",
    "ready": "完成",
}


def _print_progress(stage: str, done: int, total: int, extra: dict) -> None:
    label = STAGE_TEXT.get(stage, stage)
    if stage == "parsing" and total:
        # ⚠️ parsing 嘅 total 係頁數（陷阱 29），唔係節數
        sys.stderr.write(f"\r  {label}（第 {done} 頁，共 {total} 頁）      ")
    elif stage == "embedding" and total:
        sys.stderr.write(f"\r  {label}（第 {done} 節，共 {total} 節）"
                         f" 已切 {extra.get('chunks', 0)} 塊")
    elif stage == "ready":
        sys.stderr.write(f"\r  {label}，共 {extra.get('chunks', 0)} 塊，"
                         f"用咗 {human_duration(extra.get('elapsed', 0))}    \n")
    else:
        sys.stderr.write(f"  {label}\n")
    sys.stderr.flush()


# ── init ──────────────────────────────────────────────────────────────
def cmd_init(args) -> int:
    config.ensure_home()
    path = db.init_db()
    conn = db.connect(path)
    mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
    conn.close()
    print(f"✓ 資料目錄：{config.HOME}")
    print(f"✓ 資料庫：  {path}")
    print(f"✓ journal_mode = {mode}")
    if mode.lower() != "wal":
        print("⚠️ 唔係 WAL mode，可能係檔案系統唔支援（例如網絡磁碟）。")
    return 0


# ── serve（桌面窗口） ──────────────────────────────────────────────────
def cmd_serve(args) -> int:
    from .app.window import start
    return start()


# ── mcp ───────────────────────────────────────────────────────────────
def cmd_mcp(args) -> int:
    from .mcp.server import run
    run()
    return 0


# ── mcp-config ────────────────────────────────────────────────────────
def cmd_mcp_config(args) -> int:
    if getattr(args, "write", False):
        res = mcpconfig.connect()
        print(f"✓ 已寫入 {res['path']}")
        if res["backup"]:
            print(f"  備份：{res['backup']}")
        if res["preserved_servers"]:
            print(f"  保留原有 server：{', '.join(res['preserved_servers'])}")
        print(f"  {res['message']}")
        return 0 if res["ok"] else 1
    if getattr(args, "guide", False):
        print(mcpconfig.connection_guide())
        return 0
    print(mcpconfig.mcp_config_json())
    if not args.quiet:
        print("\n# 將以上內容合併入你嘅 MCP 客戶端設定（唔好覆蓋其他 server）",
              file=sys.stderr)
        print("# 完整教學文字（複製俾 AI 助手）：bookrag mcp-config --guide",
              file=sys.stderr)
    return 0


# ── index ─────────────────────────────────────────────────────────────
def cmd_index(args) -> int:
    if args.list_models:
        from .index.embedder import list_models
        rows = list_models()
        print(f"{'模型':<58}{'維度':>6}{'大細':>9}  說明")
        print("-" * 96)
        for m in rows:
            print(f"{m['model']:<58}{m['dim']:>6}{m['size_mb']:>7} MB  {m['note']}")
        print(f"\n共 {len(rows)} 個模型。用 --model <名> 揀（換咗要 --rebuild）。")
        return 0

    config.ensure_home()
    db.init_db()
    conn = db.get_conn()
    model_name = args.model or config.model_name()

    # ⚠️ 換咗模型 → 舊向量維度唔對，一定要重新索引（§7.2）
    prev_model = db.get_meta(conn, "model")
    if prev_model and prev_model != model_name and not args.rebuild:
        print(f"⚠️ 索引係用「{prev_model}」建嘅，而家用「{model_name}」。")
        print("   維度唔同，舊向量用唔到 → 請加 --rebuild 重新索引。")
        conn.close()
        return 1

    targets: list[Path] = []
    if args.paths:
        targets = [Path(p).expanduser() for p in args.paths]
    else:
        if not config.LIBRARY_DIR.exists():
            print("書庫係空嘅。用 `bookrag index <檔案>` 加入書本。")
            return 1
        targets = [p for p in sorted(config.LIBRARY_DIR.iterdir()) if p.is_dir()]

    done = {r["id"] for r in conn.execute("SELECT id FROM books WHERE status='ready'")}
    t_all = time.time()
    n_ok = n_skip = n_fail = 0
    total_chunks = total_chars = 0
    _install_sigint_cancel()

    for target in targets:
        try:
            if target.is_dir():
                # ⚠️ 一定要用同 index_book_dir 一樣嘅 slugify，否則 skip 判斷會唔一致
                from .utils import slugify as _slug
                book_id = _slug(target.name, 50)
                if book_id in done and not args.rebuild:
                    print(f"⏭  {book_id}（已索引，用 --rebuild 重做）")
                    n_skip += 1
                    continue
                stats = builder.index_book_dir(target, conn, model_name,
                                               progress=_print_progress,
                                               should_cancel=_cancel_flag.is_set)
            else:
                stats = builder.add_book(target, conn=conn, model_name=model_name,
                                         subject=args.subject,
                                         progress=_print_progress,
                                         should_cancel=_cancel_flag.is_set)
            total_chunks += stats["chunks"]
            total_chars += stats["chars"]
            print(f"✓ {stats['title'][:40]:<42} {stats['sections']:>5} 節 "
                  f"{stats['chunks']:>6} 塊 {stats['chars']:>10,} 字 "
                  f"{stats['elapsed']:>6.1f}s ({stats['speed']:.0f}/s)")
            for w in stats.get("warnings", []):
                print(f"  ⚠️ {w}")
            n_ok += 1
        except Cancelled:
            # 用戶自己撳 Ctrl-C → 中性訊息，唔算「失敗」
            print(f"⏹  {target.name}：已取消（未加入書庫）")
            break
        except ParseError as exc:
            print(f"✗ {target.name}：{exc}")
            n_fail += 1
        except Exception as exc:  # noqa: BLE001
            print(f"✗ {target.name}：{exc}")
            n_fail += 1

    chk = builder.integrity_check(conn)
    size = config.DB_PATH.stat().st_size if config.DB_PATH.exists() else 0
    print("=" * 72)
    print(f"成功 {n_ok} · 跳過 {n_skip} · 失敗 {n_fail} · "
          f"共 {total_chunks:,} 塊 / {total_chars:,} 字 · DB {human_size(size)} · "
          f"耗時 {human_duration(time.time() - t_all)}")
    print(f"一致性：chunks={chk['chunks']} fts={chk['fts']} "
          f"vectors={chk['vectors']} orphans={chk['orphans']} "
          f"→ {'✓ 一致' if chk['consistent'] else '✗ 唔一致'}")
    conn.close()
    return 0 if n_fail == 0 else 1


# ── convert（只解析，唔索引） ──────────────────────────────────────────
def cmd_convert(args) -> int:
    config.ensure_home()
    rc = 0
    for p in args.paths:
        src = Path(p).expanduser()
        try:
            report = parse_book(src, config.LIBRARY_DIR)
        except ParseError as exc:
            print(f"✗ {src.name}：{exc}")
            rc = 1
            continue
        print(f"✓ {report['book']}  →  {report['out_dir']}")
        print(f"  {len(report['sections'])} 節 · {report['total_chars']:,} 字 · "
              f"{report['total_tables']} 個表格"
              + (f" · {report['pages']} 頁" if report.get("pages") else "")
              + f"  [{FORMAT_LABELS.get(report['source_format'], report['source_format'])}]")
        for w in report.get("warnings", []):
            print(f"  ⚠️ {w}")
    return rc


# ── search ────────────────────────────────────────────────────────────
def cmd_search(args) -> int:
    engine = SearchEngine()
    res = engine.search(args.query, k=args.k, book_id=args.book,
                        subject=args.subject, expand=not args.no_expand)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res["found"] else 1
    if not res["found"]:
        print(res.get("note") or "書庫入面搵唔到相關內容。")
        return 1
    for i, h in enumerate(res["hits"], 1):
        flags = []
        if h.get("vec_rank"):
            flags.append(f"向量#{h['vec_rank']}")
        if h.get("kw_rank"):
            flags.append(f"關鍵字#{h['kw_rank']}")
        if h["both_routes"]:
            flags.append("兩路都中")
        if h["has_table"]:
            flags.append("含表格")
        print(f"\n[{i}] RRF {h['score']}  ({' · '.join(flags)})")
        print(f"    {h['citation']}")
        print(f"    {h['text'][:220].replace(chr(10), ' ')}…")
    if res["sections"]:
        print(f"\n{'=' * 70}\nparent 展開（{len(res['sections'])} 節完整原文）")
        for s in res["sections"]:
            print(f"  · {s['title']} — {s['chars']:,} 字 · {s['tables']} 個表格")
    return 0


# ── books / sections / read ───────────────────────────────────────────
def cmd_books(args) -> int:
    engine = SearchEngine()
    books = engine.list_books(args.subject)
    if args.json:
        print(json.dumps(books, ensure_ascii=False, indent=2))
        return 0
    if not books:
        print("書庫係空嘅。")
        return 1
    print(f"{'book_id':<44}{'節':>6}{'塊':>8}{'字':>12}  狀態   書名")
    for b in books:
        print(f"{b['book_id'][:42]:<44}{b['section_count']:>6}"
              f"{b['chunk_count']:>8}{b['chars']:>12,}  {b['status']:<6} {b['title'][:30]}")
    return 0


def cmd_sections(args) -> int:
    engine = SearchEngine()
    res = engine.list_sections(args.book_id)
    if not res:
        print(f"搵唔到書：{args.book_id}")
        return 1
    print(f"《{res['title']}》 — {len(res['sections'])} 節")
    for s in res["sections"]:
        ctype = f" · {s['content_type']}" if s["content_type"] else ""
        print(f"{s['ordinal']:>4}. {s['title'][:60]:<62} "
              f"p.{s['page_start'] or '-'} · {s['chars']:,} 字"
              + (f" · {s['tables']} 表" if s["tables"] else "") + ctype)
    return 0


def cmd_chapters(args) -> int:
    """列出章節清單（陷阱 31）—— 唔使讀 PDF 就知本書有幾章。"""
    engine = SearchEngine()
    res = engine.list_chapters(args.book_id, include_toc=args.toc)
    if not res:
        print(f"搵唔到書：{args.book_id}")
        return 1
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    print(f"《{res['title']}》 — {res['count']} 章")
    if res.get("note"):
        print(f"⚠️ {res['note']}")
    for c in res["chapters"]:
        kp = " ·" if c["has_key_points"] else "  "
        print(f"{c['idx']:>4}. {c['label'][:58]:<60}{kp} "
              f"p.{c['page_start']}-{c['page_end']}")
    if args.toc:
        print(f"\n（原始書籤 {len(res.get('toc') or [])} 條，已含喺 --json 輸出）")
    return 0


def cmd_chapter(args) -> int:
    """列出一章之內嘅所有節。"""
    engine = SearchEngine()
    res = engine.chapter_sections(args.book_id, args.chapter_idx)
    if not res:
        print(f"搵唔到呢一章（book_id={args.book_id}, chapter_idx={args.chapter_idx}）")
        return 1
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    ch = res["chapter"]
    print(f"《{res['title']}》 {ch['label']}  "
          f"(p.{ch['page_start']}-{ch['page_end']}) — {len(res['sections'])} 節")
    for s in res["sections"]:
        print(f"{s['ordinal']:>4}. {s['title'][:60]:<62} "
              f"p.{s['page_start'] or '-'} · {s['chars']:,} 字"
              + (f" · {s['tables']} 表" if s["tables"] else ""))
    return 0


def cmd_read(args) -> int:
    engine = SearchEngine()
    if args.match:
        found = engine.find_section(args.book_id, args.match)
        if not found:
            print("搵唔到呢一節。")
            return 1
        sec = engine.read_section(found["section_id"], args.part)
    else:
        sec = engine.read_section(args.section_id, args.part)
    if not sec:
        print("搵唔到呢一節。")
        return 1
    if args.json:
        print(json.dumps(sec, ensure_ascii=False, indent=2))
        return 0
    print(f"{sec['citation']}")
    print(f"{sec['chars']:,} 字 · {sec['tables']} 個表格"
          + (f" · 第 {sec['part']}/{sec['parts']} 段" if sec["truncated"] else ""))
    print("-" * 70)
    print(sec["text"])
    return 0


# ── stats / integrity / remove / due ──────────────────────────────────
def cmd_stats(args) -> int:
    engine = SearchEngine()
    st = engine.stats()
    if args.json:
        print(json.dumps(st, ensure_ascii=False, indent=2))
        return 0
    print(f"書本：{st['books']}（可用 {st['books_ready']}）")
    print(f"節：  {st['sections']:,}")
    print(f"塊：  {st['chunks']:,}")
    print(f"字數：{st['chars']:,}")
    print(f"資料庫：{st['db_size']}")
    print(f"嵌入模型：{st['model']}")
    print(f"到期複習：{st['due_reviews']}")
    return 0


def cmd_integrity(args) -> int:
    conn = db.get_conn()
    chk = builder.integrity_check(conn)
    conn.close()
    print(json.dumps(chk, ensure_ascii=False, indent=2))
    return 0 if chk["consistent"] else 1


def cmd_remove(args) -> int:
    conn = db.get_conn()
    res = builder.delete_book(args.book_id, conn)
    conn.close()
    print(f"✓ 已移除 {args.book_id}（清走 {res['chunks']} 塊、"
          f"{res['sections']} 節、{res['fts']} 條索引"
          + ("、內容檔案" if res["removed_dir"] else "") + "）")
    return 0


def cmd_due(args) -> int:
    from .tutor import due_review
    conn = db.get_conn()
    res = due_review(conn, subject=args.subject, limit=args.limit)
    conn.close()
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    print(res["summary"])
    for d in res["due"]:
        print(f"  · {d['topic']}（正確率 {d['accuracy'] * 100:.0f}% · "
              f"隔 {d['overdue_days']} 日）")
    return 0


# ── parser ────────────────────────────────────────────────────────────
def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="bookrag",
        description="BookRAG — 全本地書庫檢索系統（檢索 + MCP，唔生成答案）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "例子：\n"
            "  bookrag init                       # 建立資料目錄同資料庫\n"
            "  bookrag index book.pdf             # 加入一本書（自動解析 + 索引）\n"
            "  bookrag index                      # 索引書庫入面未索引嘅書\n"
            "  bookrag search \"心衰竭嘅診斷準則\"    # 檢索測試\n"
            "  bookrag mcp-config                 # 印出接駁任何 AI 助手嘅設定\n"
            "  bookrag mcp-config --guide         # 印出完整教學文字（複製俾 AI）\n"
            "  bookrag serve                      # 開桌面窗口\n"
            "  bookrag mcp                        # 以 stdio 跑 MCP server\n"))
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("init", help="建立資料目錄同資料庫（WAL）")
    p.set_defaults(func=cmd_init)

    p = sub.add_parser("serve", help="開桌面窗口（pywebview）")
    p.set_defaults(func=cmd_serve)

    p = sub.add_parser("mcp", help="以 stdio 跑 MCP server（俾 AI 助手接入）")
    p.set_defaults(func=cmd_mcp)

    p = sub.add_parser("mcp-config",
                       help="印出接駁任何 AI 助手（MCP）嘅設定／教學文字")
    p.add_argument("--guide", action="store_true",
                   help="印出完整教學文字（直接複製俾 AI 助手）")
    p.add_argument("--write", action="store_true",
                   help="[可選] 直接寫入 WorkBuddy 嘅 ~/.workbuddy-ai/mcp.json（會先備份）")
    p.add_argument("--quiet", action="store_true", help="唔印提示")
    p.set_defaults(func=cmd_mcp_config)

    p = sub.add_parser("index", help="解析 + 索引（唔畀路徑就索引整個書庫）")
    p.add_argument("paths", nargs="*", help="書本檔案（PDF/EPUB/MOBI/TXT/MD/ZIP）")
    p.add_argument("--rebuild", action="store_true", help="砍掉重練")
    p.add_argument("--model", help="嵌入模型名（換咗要 --rebuild）")
    p.add_argument("--subject", help="科目（見 §12）")
    p.add_argument("--list-models", action="store_true", help="列出可用嵌入模型")
    p.set_defaults(func=cmd_index)

    p = sub.add_parser("convert", help="只解析成 markdown，唔索引")
    p.add_argument("paths", nargs="+")
    p.set_defaults(func=cmd_convert)

    p = sub.add_parser("search", help="混合檢索（向量 + 關鍵字 + RRF）")
    p.add_argument("query")
    p.add_argument("--k", type=int, default=config.DEFAULT_TOP_K)
    p.add_argument("--book", help="只喺呢本書搵（book_id）")
    p.add_argument("--subject", help="只喺呢個科目搵")
    p.add_argument("--no-expand", action="store_true", help="唔展開 parent 原文")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_search)

    p = sub.add_parser("books", help="列出書庫")
    p.add_argument("--subject")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_books)

    p = sub.add_parser("sections", help="列出一本書嘅目錄")
    p.add_argument("book_id")
    p.set_defaults(func=cmd_sections)

    p = sub.add_parser("chapters", help="列出一本書嘅章節清單（唔使讀 PDF）")
    p.add_argument("book_id")
    p.add_argument("--toc", action="store_true", help="連原始書籤一齊回")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_chapters)

    p = sub.add_parser("chapter", help="列出一章之內嘅所有節")
    p.add_argument("book_id")
    p.add_argument("chapter_idx", type=int, help="章序號（由 chapters 指令睇）")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_chapter)

    p = sub.add_parser("read", help="讀一節完整原文")
    p.add_argument("--book-id", dest="book_id", required=True)
    p.add_argument("--section-id", dest="section_id")
    p.add_argument("--match", help="用關鍵字搵節")
    p.add_argument("--part", type=int, default=1)
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_read)

    p = sub.add_parser("stats", help="統計")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_stats)

    p = sub.add_parser("integrity", help="驗收：chunk 數 == FTS 數 == 向量數")
    p.set_defaults(func=cmd_integrity)

    p = sub.add_parser("remove", help="移除一本書（清 markdown + DB + FTS）")
    p.add_argument("book_id")
    p.set_defaults(func=cmd_remove)

    p = sub.add_parser("due", help="今日要温咩")
    p.add_argument("--subject")
    p.add_argument("--limit", type=int, default=10)
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_due)

    return ap


def main(argv: list[str] | None = None) -> int:
    ap = build_parser()
    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
