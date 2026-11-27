"""一次性遷移：為已入庫嘅書 backfill 章節結構（§7.4 / 陷阱 31）。

**為何需要**

`outline.py` 係新加嘅。喺佢之前入庫嘅書，`sections.chapter` 由 markdown 標題層級
推導（唔可靠），`book_chapters` / `book_toc` 兩張表係空嘅。
呢個 script 由原檔（PDF）重新推導，寫返 DB —— **唔會重新解析、唔會重新嵌入**，
所以好快（一本 2,000 頁嘅書約 5 秒）。

用法：
    .venv/bin/python scripts/migrate_outline.py --dry-run
    .venv/bin/python scripts/migrate_outline.py
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from bookrag import config, db, outline                      # noqa: E402
from bookrag.index import builder                             # noqa: E402


def migrate(dry_run: bool = False) -> int:
    conn = db.get_conn()
    rows = [dict(r) for r in conn.execute(
        "SELECT id, title, source_format, source_file FROM books ORDER BY title")]
    if not rows:
        print("書庫係空嘅。")
        return 0

    changed = 0
    for r in rows:
        book_id, title = r["id"], r["title"] or r["id"]
        fmt = (r["source_format"] or "").lower()
        if fmt != "pdf":
            print(f"⏭  {title[:44]:<46}（{fmt or '?'}：暫時只支援 PDF，"
                  f"呢本書保留原狀）")
            continue

        pdf = config.UPLOADS_DIR / (r["source_file"] or "")
        if not pdf.exists():
            print(f"✗  {title[:44]:<46}搵唔到原檔：{pdf.name}")
            continue

        try:
            import pymupdf
        except ImportError:
            print("✗  需要 pymupdf。請喺 .venv 入面跑。")
            return 1

        doc = pymupdf.open(pdf)
        try:
            toc = doc.get_toc() or []
            sections = [dict(s) for s in conn.execute(
                "SELECT ordinal, title, page_start FROM sections"
                " WHERE book_id = ? ORDER BY ordinal", (book_id,))]
            chapters = outline.build_chapters(
                toc, sections,
                page_text=lambda p: doc[p - 1].get_text() if 1 <= p <= doc.page_count else "",
                total_pages=doc.page_count)
            if not chapters:
                print(f"✗  {title[:44]:<46}推導唔到章節（書籤 + 重點節都冇）")
                continue
            outline.assign_outline(sections, chapters)

            n_num = sum(1 for c in chapters if c["number"])
            if dry_run:
                print(f"[dry-run] {title[:40]:<42}{len(chapters)} 章"
                      f"（{n_num} 個有章號）")
                continue

            for s in sections:
                conn.execute(
                    "UPDATE sections SET chapter = ?, level = ? WHERE id = ?",
                    (s.get("chapter"), s.get("level"),
                     f"{book_id}#{s['ordinal']:03d}"))
            builder._store_outline(conn, book_id, {
                "chapters": chapters,
                "toc": [[int(l), str(t), int(p)] for l, t, p in toc],
            })
            conn.commit()
            changed += 1
            print(f"✓  {title[:44]:<46}{len(chapters)} 章（{n_num} 個有章號）"
                  f" · {len(toc)} 個書籤")
        finally:
            doc.close()

    conn.close()
    if not dry_run:
        print(f"\n完成：更新咗 {changed} 本書。")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Backfill 章節結構")
    ap.add_argument("--dry-run", action="store_true", help="只顯示，唔寫 DB")
    args = ap.parse_args()
    return migrate(dry_run=args.dry_run)


if __name__ == "__main__":
    raise SystemExit(main())
