"""EPUB → Markdown（按章節輸出）。

移植自 `convert_epub.py`（已實測 8 本 EPUB 全部成功）。
保留原有修正：`find_member` 逐步試檔名、`norm_text` 清漢字間空格、
雙標題去重、<ruby> 注音丟棄。

陷阱 11：MOBI 唔係純 zip，唔可以直接解 → 呢個 parser 只收 EPUB。
"""
from __future__ import annotations

import json
import re
import warnings as _warnings
import zipfile
from pathlib import Path
from urllib.parse import unquote

from bs4 import BeautifulSoup, NavigableString, Tag, XMLParsedAsHTMLWarning

from ..utils import count_markdown_tables, slugify
from . import ParseError, finalize_report

_warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)

CJK = r"\u3000-\u303f\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uff00-\uffef"
SKIP_TAGS = {"script", "style", "rt", "rp", "head", "title"}
BLOCK_TAGS = {"div", "section", "article", "body", "html", "main", "figure",
              "figcaption", "header", "footer", "nav", "aside"}


def norm_text(s: str) -> str:
    """收窄空白；移除漢字之間嘅空格（中文書排版常見）。"""
    s = s.replace("\u00a0", " ").replace("\u3000", " ")
    s = re.sub(r"\s+", " ", s)
    s = re.sub(rf"(?<=[{CJK}]) +(?=[{CJK}])", "", s)
    s = re.sub(rf"([{CJK}]) +(?=\*\*|\*|`)", r"\1", s)
    s = re.sub(rf"(\*\*|\*|`) +([{CJK}])", r"\1\2", s)
    return s.strip()


def inline_md(node: Tag) -> str:
    """行內元素 → markdown（保留文字，丟掉排版噪音）。"""
    out: list[str] = []
    for child in node.children:
        if isinstance(child, NavigableString):
            out.append(re.sub(r"\s+", " ", str(child)))
            continue
        if not isinstance(child, Tag):
            continue
        name = child.name.lower()
        if name in SKIP_TAGS:
            continue
        if name == "br":
            out.append(" ")
            continue
        if name == "img":
            alt = (child.get("alt") or "").strip()
            if alt:
                out.append(f"[圖：{alt}]")
            continue
        if name in ("strong", "b"):
            inner = inline_md(child).strip()
            if inner:
                out.append(f"**{inner}**")
            continue
        if name in ("em", "i"):
            inner = inline_md(child).strip()
            if inner:
                out.append(f"*{inner}*")
            continue
        if name == "code":
            inner = inline_md(child).strip()
            if inner:
                out.append(f"`{inner}`")
            continue
        out.append(inline_md(child))
    return "".join(out)


def block_md(node: Tag) -> list[str]:
    """區塊元素 → markdown 段落列表。"""
    blocks: list[str] = []
    for child in node.children:
        if isinstance(child, NavigableString):
            text = norm_text(str(child))
            if text:
                blocks.append(text)
            continue
        if not isinstance(child, Tag):
            continue
        name = child.name.lower()
        if name in SKIP_TAGS:
            continue

        if re.fullmatch(r"h[1-6]", name):
            level = int(name[1])
            text = norm_text(inline_md(child))
            if text:
                blocks.append("#" * level + " " + text)
        elif name == "p":
            text = norm_text(inline_md(child))
            if text:
                blocks.append(text)
        elif name == "blockquote":
            inner = block_md(child)
            if inner:
                joined = "\n\n".join(inner)
                blocks.append("\n".join("> " + line for line in joined.split("\n")))
        elif name in ("ul", "ol"):
            items = child.find_all("li", recursive=False)
            for i, li in enumerate(items, 1):
                text = norm_text(inline_md(li))
                if text:
                    blocks.append(("- " if name == "ul" else f"{i}. ") + text)
        elif name == "li":
            text = norm_text(inline_md(child))
            if text:
                blocks.append("- " + text)
        elif name == "pre":
            blocks.append("```\n" + child.get_text() + "\n```")
        elif name == "hr":
            blocks.append("---")
        elif name == "table":
            rows = []
            for tr in child.find_all("tr"):
                cells = [norm_text(inline_md(td)) for td in tr.find_all(["td", "th"])]
                if any(cells):
                    rows.append("| " + " | ".join(cells) + " |")
            if rows:
                header = rows[0]
                ncols = len(header.split("|")[1:-1])
                sep = "| " + " | ".join(["---"] * ncols) + " |"
                blocks.append("\n".join([header, sep] + rows[1:]))
        else:
            blocks.extend(block_md(child))
    return blocks


def find_member(zf: zipfile.ZipFile, href: str) -> str | None:
    """EPUB 入面啲檔名千奇百怪（有啲連 .xhtml 都冇），要逐步試。"""
    names = zf.namelist()
    href = unquote(href).lstrip("/")
    candidates = [href, href + ".xhtml", href + ".html", href + ".htm"]
    for cand in candidates:
        if cand in names:
            return cand
    lowered = {n.lower(): n for n in names}
    for cand in candidates:
        if cand.lower() in lowered:
            return lowered[cand.lower()]
    base = Path(href).name
    for n in names:
        if Path(n).name == base:
            return n
    return None


def parse_container(zf: zipfile.ZipFile) -> str | None:
    try:
        xml = zf.read("META-INF/container.xml").decode("utf-8", "ignore")
    except KeyError:
        return None
    match = re.search(r'full-path="([^"]+)"', xml)
    return unquote(match.group(1)) if match else None


def parse_opf(zf: zipfile.ZipFile, opf_path: str) -> tuple[dict, list[str]]:
    soup = BeautifulSoup(zf.read(opf_path).decode("utf-8", "ignore"), "xml")
    meta = {
        "title": norm_text(soup.find("dc:title").get_text()) if soup.find("dc:title") else "",
        "creator": norm_text(soup.find("dc:creator").get_text()) if soup.find("dc:creator") else "",
        "language": norm_text(soup.find("dc:language").get_text()) if soup.find("dc:language") else "",
        "identifier": norm_text(soup.find("dc:identifier").get_text()) if soup.find("dc:identifier") else "",
    }
    manifest: dict[str, str] = {}
    for item in soup.find_all("item"):
        iid, href = item.get("id"), item.get("href")
        if iid and href:
            manifest[iid] = unquote(href)
    order: list[str] = []
    for ref in soup.find_all("itemref"):
        iid = ref.get("idref")
        if iid and iid in manifest:
            order.append(manifest[iid])
    return meta, order


def parse_ncx(zf: zipfile.ZipFile) -> dict[str, str]:
    """由 toc.ncx 拎章節標題 → {檔名: 標題}。"""
    ncx = next((n for n in zf.namelist() if n.lower().endswith(".ncx")), None)
    if not ncx:
        return {}
    soup = BeautifulSoup(zf.read(ncx).decode("utf-8", "ignore"), "xml")
    mapping: dict[str, str] = {}
    for nav in soup.find_all("navPoint"):
        label, content = nav.find("navLabel"), nav.find("content")
        if not label or not content:
            continue
        title = norm_text(label.get_text())
        src = unquote((content.get("src") or "").split("#")[0]).lstrip("/")
        if title and src:
            mapping.setdefault(src, title)
            mapping.setdefault(Path(src).name, title)
    return mapping


def convert(epub_path: Path, out_root: Path) -> dict:
    if not zipfile.is_zipfile(epub_path):
        raise ParseError("呢個檔案唔係有效嘅 EPUB（唔似壓縮檔）。如果係 MOBI，請改用 .mobi 上傳。")

    with zipfile.ZipFile(epub_path) as zf:
        opf_path = parse_container(zf)
        if not opf_path:
            raise ParseError("呢個 EPUB 檔案結構唔完整（搵唔到 container.xml）。請試下重新下載。")
        meta, order = parse_opf(zf, opf_path)
        toc = parse_ncx(zf)

        book_title = meta["title"] or epub_path.stem
        out_dir = out_root / slugify(book_title, 50)
        out_dir.mkdir(parents=True, exist_ok=True)

        sections: list[dict] = []
        seen_titles: dict[str, int] = {}
        idx = 0
        for href in order:
            member = find_member(zf, href)
            if not member or not member.lower().endswith((".xhtml", ".html", ".htm")):
                continue
            soup = BeautifulSoup(zf.read(member).decode("utf-8", "ignore"), "lxml")
            blocks = block_md(soup.body or soup)
            body = re.sub(r"\n{3,}", "\n\n", "\n\n".join(blocks)).strip()
            if not body:
                continue

            idx += 1
            title = toc.get(href) or toc.get(Path(href).name)
            level = 2
            if not title:
                first_heading = next((b for b in blocks if b.startswith("#")), None)
                if first_heading:
                    level = len(first_heading) - len(first_heading.lstrip("#"))
                    title = first_heading.lstrip("# ").strip()
                else:
                    title = f"第 {idx} 節"
            title = slugify(title, 50)

            # 正文開頭標題若同章節標題重複（原書常見雙標題），去掉佢
            lines = body.split("\n")
            if lines and lines[0].startswith("#"):
                head_key = re.sub(r"^[\d\s.\-、]+", "", lines[0].lstrip("# ")).strip()
                title_key = re.sub(r"^[\d\s.\-、]+", "", title).strip()
                if head_key and title_key and (
                    head_key == title_key
                    or ((head_key in title_key or title_key in head_key)
                        and abs(len(head_key) - len(title_key)) <= 4)
                ):
                    body = "\n".join(lines[1:]).lstrip()

            count = seen_titles.get(title, 0) + 1
            seen_titles[title] = count
            filename = f"{idx:03d}-{title}{'' if count == 1 else f'-{count}'}.md"
            (out_dir / filename).write_text(f"# {title}\n\n{body}\n", encoding="utf-8")
            sections.append({
                "title": title, "level": level, "page_start": None, "page_end": None,
                "file": filename, "chars": len(body),
                "tables": count_markdown_tables(body),
            })

        if not sections:
            raise ParseError("呢本 EPUB 抽唔到任何文字內容，可能係純圖片書。")

        toc_lines = [f"# {book_title} — 目錄", ""]
        if meta["creator"]:
            toc_lines.append(f"作者：{meta['creator']}")
        toc_lines.append(f"共 {len(sections)} 節，{sum(c['chars'] for c in sections):,} 字")
        toc_lines.append("")
        toc_lines += [f"{i:>4}. [{c['title']}]({c['file']}) — {c['chars']:,} 字"
                      for i, c in enumerate(sections, 1)]
        (out_dir / "00-目錄.md").write_text("\n".join(toc_lines) + "\n", encoding="utf-8")

        whole = [f"# {book_title}\n"]
        if meta["creator"]:
            whole.append(f"作者：{meta['creator']}\n")
        for c in sections:
            whole.append(f"\n\n<!-- {c['file']} -->\n")
            whole.append((out_dir / c["file"]).read_text(encoding="utf-8"))
        (out_dir / "_全書.md").write_text("\n".join(whole), encoding="utf-8")

        report = finalize_report(sections, book_title, meta, out_dir, "epub", pages=None)
        (out_dir / "meta.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        return report
