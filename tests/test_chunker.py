"""切塊測試（§15）—— 最影響準確度嘅一層。

重點：**表格唔可以被切開**（分期表／準則表切斷就廢）。
"""
from __future__ import annotations

from bookrag import config
from bookrag.index.chunker import chunk_section, chunk_text, split_blocks

TABLE = """| 分期 | TNM | 五年存活率 |
| --- | --- | --- |
| IA1 | T1aN0M0 | 92% |
| IA2 | T1bN0M0 | 83% |
| IB | T2aN0M0 | 73% |
| IIA | T2bN0M0 | 65% |
| IIB | T3N0M0 / T1-2N1M0 | 56% |
| IIIA | T3N1M0 / T1-3N2M0 | 41% |
| IIIB | T4N2M0 | 24% |
| IV | 任何 T 任何 N M1 | 6% |"""


def _paragraph(n_chars: int, tag: str = "x") -> str:
    return f"{tag}" * n_chars


def test_split_blocks_marks_tables():
    text = f"前言文字\n\n{TABLE}\n\n後記文字"
    blocks = split_blocks(text)
    kinds = [k for k, _ in blocks]
    assert "table" in kinds, kinds
    table_body = next(b for k, b in blocks if k == "table")
    assert table_body.count("|") == TABLE.count("|")
    assert table_body.strip() == TABLE.strip()


def test_table_is_never_split():
    """表格必須完整落喺同一個 chunk。"""
    body = "\n\n".join([_paragraph(400, "前")] * 3 + [TABLE]
                       + [_paragraph(400, "後")] * 3)
    chunks = chunk_text(body)
    holders = [c for c in chunks if TABLE.strip() in c["text"]]
    assert len(holders) == 1, "表格被切開或者重複出現"
    assert holders[0]["has_table"] is True
    # 表格冇被截斷：每一行都在
    for line in TABLE.split("\n"):
        assert line in holders[0]["text"], line


def test_table_chunk_not_merged_into_oversized_neighbour():
    body = _paragraph(900, "字") + "\n\n" + TABLE
    chunks = chunk_text(body)
    holder = next(c for c in chunks if TABLE.strip() in c["text"])
    assert len(holder["text"]) < config.TARGET_CHARS * 3


def test_overlap_between_adjacent_chunks():
    body = "\n\n".join(_paragraph(300, chr(0x4E00 + i)) for i in range(8))
    chunks = chunk_text(body, target=700, overlap=120)
    assert len(chunks) >= 2
    for prev, nxt in zip(chunks, chunks[1:]):
        assert nxt["text"][:40] in prev["text"] or prev["text"][-120:] in nxt["text"], \
            "相鄰 chunk 冇重疊"


def test_prefix_added_to_every_chunk():
    chunks = chunk_section(_paragraph(2000), "哈里遜內科學", "心衰竭的診斷準則")
    assert chunks, "冇切出任何 chunk"
    for ch in chunks:
        assert ch["text"].startswith("[哈里遜內科學 > 心衰竭的診斷準則] "), ch["text"][:40]


def test_chunk_text_keeps_all_content():
    body = "\n\n".join(_paragraph(200, chr(0x4E00 + i)) for i in range(10))
    chunks = chunk_text(body)
    joined = "".join(c["text"] for c in chunks)
    for i in range(10):
        assert chr(0x4E00 + i) in joined


def test_empty_text_gives_no_chunks():
    assert chunk_text("") == []
    assert chunk_text("   \n\n  ") == []
