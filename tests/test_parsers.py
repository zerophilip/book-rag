"""解析層測試（TASKS Phase 1 驗收）。

即場砌 EPUB / PDF / TXT / ZIP 出嚟驗，唔需要外部檔案。
"""
from __future__ import annotations

import shutil
import tempfile
import zipfile
from pathlib import Path

import pytest

from bookrag.parse import ParseError, detect_format, parse_book
from bookrag.parse.pdf import pick_title

CHAPTER_1 = """<html><head><title>Ch1</title></head><body>
<h1>第 1 章 心衰竭</h1>
<p>心臟衰竭係一個症候群。LVEF 低於 40% 叫做 HFrEF。</p>
<h2>診斷準則</h2>
<p>Framingham 準則需要 2 個主要準則。</p>
<table><tr><th>項目</th><th>分數</th></tr>
<tr><td>頸靜脈壓升高</td><td>1</td></tr>
<tr><td>肺部囉音</td><td>1</td></tr></table>
</body></html>"""

CHAPTER_2 = """<html><head><title>Ch2</title></head><body>
<h1>第 2 章 肺癌分期</h1>
<p>TNM 分期：T3N1M0 屬於 IIIA 期。</p>
</body></html>"""

CONTAINER = """<?xml version="1.0"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles><rootfile full-path="OEBPS/content.opf"
    media-type="application/oebps-package+xml"/></rootfiles></container>"""

OPF = """<?xml version="1.0"?>
<package xmlns="http://www.idpf.org/2007/opf" version="2.0" unique-identifier="i">
 <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
  <dc:title>測試醫學書</dc:title><dc:creator>測試作者</dc:creator>
  <dc:language>zh</dc:language><dc:identifier id="i">test-1</dc:identifier>
 </metadata>
 <manifest>
  <item id="c1" href="ch1.xhtml" media-type="application/xhtml+xml"/>
  <item id="c2" href="ch2.xhtml" media-type="application/xhtml+xml"/>
  <item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>
 </manifest>
 <spine toc="ncx"><itemref idref="c1"/><itemref idref="c2"/></spine>
</package>"""

NCX = """<?xml version="1.0"?>
<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">
 <navMap>
  <navPoint id="n1"><navLabel><text>第 1 章 心衰竭</text></navLabel>
    <content src="ch1.xhtml"/></navPoint>
  <navPoint id="n2"><navLabel><text>第 2 章 肺癌分期</text></navLabel>
    <content src="ch2.xhtml"/></navPoint>
 </navMap></ncx>"""


@pytest.fixture()
def workdir():
    d = Path(tempfile.mkdtemp(prefix="bookrag-parse-"))
    yield d
    shutil.rmtree(d, ignore_errors=True)


def make_epub(path: Path) -> Path:
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("mimetype", "application/epub+zip")
        zf.writestr("META-INF/container.xml", CONTAINER)
        zf.writestr("OEBPS/content.opf", OPF)
        zf.writestr("OEBPS/toc.ncx", NCX)
        zf.writestr("OEBPS/ch1.xhtml", CHAPTER_1)
        zf.writestr("OEBPS/ch2.xhtml", CHAPTER_2)
    return path


def make_pdf(path: Path, title: str | None = None) -> Path:
    """砌一個有中文內容嘅 PDF。

    ⚠️ 一定要用 pymupdf 內建 CJK 字型（`china-s`），否則中文會變 `·`。
    """
    import pymupdf
    doc = pymupdf.open()
    page = doc.new_page()
    y = 60
    for line, size in [
            ("第 1 章 心衰竭的診斷準則", 18),
            ("心臟衰竭係一個症候群，左心室射血分數低於 40% 就叫做 HFrEF。"
             "心臟衰竭嘅發病率隨年齡上升，七十歲以上人口大約一成。", 11),
            ("Framingham 準則分為主要準則同次要準則，需要兩個主要準則，"
             "或者一個主要準則加兩個次要準則先可以確立診斷。", 11),
            ("主要準則包括頸靜脈壓升高、肺部囉音、急性肺水腫、第三心音、"
             "中心靜脈壓升高於十六厘米水柱。", 11),
            ("第 2 章 心房顫動的抗凝", 18),
            ("CHA2DS2-VASc 分數用嚟評估心房顫動患者嘅中風風險，"
             "男性大於等於兩分、女性大於等於三分就要考慮長期口服抗凝藥。", 11),
            ("首選 DOAC，例如 apixaban 5 mg 每日兩次，或者 "
             "rivaroxaban 20 mg 每日一次。", 11)]:
        page.insert_text((50, y), line, fontsize=size, fontname="china-s")
        y += size + 18
    if title is not None:
        doc.set_metadata({"title": title})
    doc.save(str(path))
    doc.close()
    return path


# ── 1.7 PDF title 驗證（陷阱 4） ──────────────────────────────────────
@pytest.mark.parametrize("bad", [" .pdf", ".pdf", "", "ab", "book.pdf", "x.docx"])
def test_pick_title_rejects_garbage(bad):
    assert pick_title({"title": bad}, Path("/tmp/Harrison 21e.pdf")) == "Harrison 21e"


def test_pick_title_accepts_real_title():
    assert pick_title({"title": "Harrison's Principles 21e"},
                      Path("/tmp/x.pdf")) == "Harrison's Principles 21e"


# ── 1.2 PDF ──────────────────────────────────────────────────────────
def test_pdf_parse(workdir):
    pdf = make_pdf(workdir / "哈里遜內科學.pdf")
    report = parse_book(pdf, workdir / "lib")
    assert report["source_format"] == "pdf"
    assert report["book"] == "哈里遜內科學"          # 用檔名（冇內嵌 title）
    assert report["sections"], "抽唔到任何節"
    assert report["total_chars"] > 200, report["total_chars"]

    # 內容要保真
    joined = "".join(s["title"] for s in report["sections"]) + \
        "".join(Path(report["out_dir"], s["file"]).read_text(encoding="utf-8")
                for s in report["sections"])
    for needle in ("心衰竭", "Framingham", "CHA2DS2-VASc", "apixaban"):
        assert needle in joined, f"PDF 內容唔見咗「{needle}」"

    # 標題層級要有被偵測到（唔可以全部當做普通文字）
    assert any(s["level"] for s in report["sections"])
    assert any("# " in Path(report["out_dir"], s["file"]).read_text(encoding="utf-8")
               for s in report["sections"])

    # 頁碼
    assert all(s["page_start"] for s in report["sections"]), "要有頁碼"

    out = Path(report["out_dir"])
    assert (out / "00-目錄.md").exists()
    assert (out / "_全書.md").exists()
    assert (out / "meta.json").exists()
    assert len(list(out.glob("[0-9][0-9][0-9]-*.md"))) == len(report["sections"])
    # 目錄要有頁碼
    assert "p.1" in (out / "00-目錄.md").read_text(encoding="utf-8")


def test_pdf_garbage_title_falls_back_to_filename(workdir):
    pdf = make_pdf(workdir / "真實書名.pdf", title=" .pdf")
    report = parse_book(pdf, workdir / "lib")
    assert report["book"] == "真實書名"


def test_pdf_pages_clamped(workdir):
    """陷阱 7：pages 超出 PDF 頁數唔可以拋錯。"""
    from bookrag.parse.pdf import convert
    pdf = make_pdf(workdir / "書.pdf")
    report = convert(pdf, workdir / "lib", pages=[0, 1, 999])
    assert report["sections"]


def test_pdf_marks_scanned(workdir):
    """冇文字嘅 PDF → 要報白話錯誤（提示 OCR），唔可以靜靜地索引一本空書。"""
    import pymupdf
    pdf = workdir / "影印本.pdf"
    doc = pymupdf.open()
    for _ in range(3):
        doc.new_page()          # 空白頁 = 冇文字
    doc.save(str(pdf))
    doc.close()
    with pytest.raises(ParseError) as exc:
        parse_book(pdf, workdir / "lib")
    msg = str(exc.value)
    assert "影印本" in msg or "掃描" in msg
    assert "OCR" in msg, "要話俾用戶知點解決"


# ── 1.1 EPUB ─────────────────────────────────────────────────────────
def test_epub_parse(workdir):
    epub = make_epub(workdir / "測試書.epub")
    report = parse_book(epub, workdir / "lib")
    assert report["source_format"] == "epub"
    assert report["book"] == "測試醫學書"
    assert report["meta"]["creator"] == "測試作者"
    titles = [s["title"] for s in report["sections"]]
    # ⚠️ norm_text 會清走漢字之間嘅空格（原轉換器已實測嘅修正）
    assert any("心衰竭" in t for t in titles), titles
    assert any("肺癌分期" in t for t in titles), titles

    out = Path(report["out_dir"])
    ch1 = next(p for p in sorted(out.glob("*.md")) if "心衰竭" in p.name)
    body = ch1.read_text(encoding="utf-8")
    assert "Framingham" in body
    # 表格要變成 markdown pipe table
    assert "| 項目 | 分數 |" in body, body
    assert "| 頸靜脈壓升高 | 1 |" in body


def test_epub_not_a_zip(workdir):
    bad = workdir / "假.epub"
    bad.write_text("not a zip", encoding="utf-8")
    with pytest.raises(ParseError) as exc:
        parse_book(bad, workdir / "lib")
    assert "EPUB" in str(exc.value)


# ── 1.4 TXT / MD ─────────────────────────────────────────────────────
def test_md_first_h1_becomes_book_title(workdir):
    md = workdir / "心臟筆記.md"
    md.write_text("# 心臟筆記\n\n## 診斷準則\n\nFramingham 準則。\n\n"
                  "## 治療\n\nenalapril 2.5 mg。\n", encoding="utf-8")
    report = parse_book(md, workdir / "lib")
    assert report["book"] == "心臟筆記"
    titles = [s["title"] for s in report["sections"]]
    assert titles == ["診斷準則", "治療"], titles


def test_txt_chapter_split(workdir):
    txt = workdir / "內科.txt"
    txt.write_text("前言內容。\n\n第一章 心衰竭\n心臟衰竭係症候群。\n\n"
                   "第二章 肺癌\nTNM 分期。\n", encoding="utf-8")
    report = parse_book(txt, workdir / "lib")
    titles = [s["title"] for s in report["sections"]]
    assert any("第一章" in t for t in titles), titles
    assert any("第二章" in t for t in titles), titles
    assert any("前言" in t for t in titles), titles


def test_txt_without_chapters_warns(workdir):
    txt = workdir / "無章節.txt"
    txt.write_text("呢段文字冇任何章節標記。\n\n" * 50, encoding="utf-8")
    report = parse_book(txt, workdir / "lib")
    assert report["warnings"], "冇章節標記要出警告"
    assert report["sections"]


def test_txt_gbk_encoding(workdir):
    txt = workdir / "gbk.txt"
    txt.write_bytes("第一章 心衰竭\n內容。".encode("gb18030"))
    report = parse_book(txt, workdir / "lib")
    assert "第一章" in report["sections"][0]["title"]


# ── 1.5 ZIP ──────────────────────────────────────────────────────────
def test_zip_of_markdown(workdir):
    z = workdir / "筆記合集.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("a.md", "# 第一節\n\n內容甲。\n")
        zf.writestr("b.md", "# 第二節\n\n內容乙。\n")
        zf.writestr("__MACOSX/._a.md", "junk")
        zf.writestr("note.bin", "unsupported")
    report = parse_book(z, workdir / "lib")
    assert report["source_format"] == "zip"
    titles = [s["title"] for s in report["sections"]]
    assert "第一節" in titles and "第二節" in titles, titles
    assert report["warnings"], "唔支援嘅檔案要記錄"


def test_zip_with_single_epub(workdir):
    epub = make_epub(workdir / "inner.epub")
    z = workdir / "包住.epub.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.write(epub, "inner.epub")
    report = parse_book(z, workdir / "lib")
    assert report["book"] == "測試醫學書"


def test_zip_with_nothing_supported(workdir):
    z = workdir / "空.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("a.bin", "x")
    with pytest.raises(ParseError) as exc:
        parse_book(z, workdir / "lib")
    assert "支援" in str(exc.value)


# ── 1.3 MOBI（冇 Calibre 要友善錯誤） ────────────────────────────────
def test_mobi_without_calibre_is_friendly(workdir, monkeypatch):
    from bookrag.parse import mobi
    monkeypatch.setattr(mobi, "find_calibre", lambda: None)
    f = workdir / "書.mobi"
    f.write_bytes(b"fake mobi")
    with pytest.raises(ParseError) as exc:
        mobi.convert(f, workdir / "lib")
    msg = str(exc.value)
    assert "Calibre" in msg and "calibre-ebook.com" in msg
    assert "Traceback" not in msg


# ── 1.6 分派 ─────────────────────────────────────────────────────────
def test_detect_format():
    assert detect_format(Path("a.PDF")) == "pdf"
    assert detect_format(Path("a.markdown")) == "md"
    assert detect_format(Path("a.epub")) == "epub"


def test_unsupported_format_message(workdir):
    f = workdir / "x.docx"
    f.write_bytes(b"x")
    with pytest.raises(ParseError) as exc:
        parse_book(f, workdir / "lib")
    assert "唔支援" in str(exc.value)


def test_missing_file_message(workdir):
    with pytest.raises(ParseError) as exc:
        parse_book(workdir / "唔存在.pdf", workdir / "lib")
    assert "搵唔到" in str(exc.value)
