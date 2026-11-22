from app.models.document import Block
from app.parsers.markdown import MarkdownParser
from app.translation.chunker import (
    build_chunks,
    join_pieces,
    make_parts,
    max_source_tokens,
    split_block_text,
    split_list_items,
    split_sentences,
)
from app.translation.tokens import TokenEstimator


def test_max_source_tokens():
    assert max_source_tokens(8192, 1200) == 1200
    assert max_source_tokens(4096, 1200) < 1200
    assert max_source_tokens(1000, 1200) == 100


def test_split_sentences_respects_abbreviations():
    text = "Dr. Smith arrived. He saw Fig. 3 and e.g. tables. J. Doe left! Then? Yes."
    assert split_sentences(text) == [
        "Dr. Smith arrived.", "He saw Fig. 3 and e.g. tables.", "J. Doe left!", "Then?", "Yes.",
    ]


def test_long_paragraph_is_split_and_rejoined():
    est = TokenEstimator()
    sent = "This sentence has about fifteen tokens in it for the test. "
    block = Block(id="b", type="paragraph", source_md=(sent * 40).strip(), translatable=True)
    pieces = split_block_text(block, 100, est)
    assert len(pieces) > 1
    assert all(est.estimate(p) <= 100 for p in pieces)
    assert join_pieces("paragraph", pieces) == block.source_md
    assert join_pieces("paragraph", ["日本語の文。", "次の文。"]) == "日本語の文。次の文。"


def test_long_table_repeats_header_and_rejoins():
    est = TokenEstimator()
    rows = "\n".join(f"| row {i} | value number {i} here |" for i in range(60))
    table = "| A | B |\n|---|---|\n" + rows
    pieces = split_block_text(Block(id="t", type="table", source_md=table, translatable=True), 120, est)
    assert len(pieces) > 1
    assert all(p.startswith("| A | B |\n|---|---|\n") for p in pieces)
    assert join_pieces("table", pieces) == table


def test_split_list_items_keeps_nested_lines():
    text = "- a\n  - a1\n- b\n\n  more b\n- c"
    assert split_list_items(text) == ["- a\n  - a1", "- b\n\n  more b", "- c"]


def test_build_chunks_breaks_at_sections_and_limit():
    src = "# One\n\n" + "\n\n".join(f"Paragraph {i} " + "word " * 30 for i in range(6)) + "\n\n# Two\n\nLast one.\n"
    doc = MarkdownParser().parse_string(src, "d", "x.md")
    chunks = build_chunks(doc, max_src=100, est=TokenEstimator())
    assert all(c.tokens <= 100 or len(c.pieces) == 1 for c in chunks)
    assert chunks[-1].section_index == 1 and chunks[-1].pieces[-1].source_text == "Last one."
    assert {c.section_index for c in chunks[:-1]} == {0}
    # すべての翻訳対象ブロックが、ちょうど1回ずつ入る
    ids = [p.block_id for c in chunks for p in c.pieces]
    assert ids == [b.id for _, b in doc.iter_blocks() if b.translatable]


def test_first_chunk_can_be_smaller():
    src = "\n\n".join(f"Paragraph {i} " + "word " * 30 for i in range(12))
    doc = MarkdownParser().parse_string(src, "d", "x.md")
    est = TokenEstimator()
    normal = build_chunks(doc, 400, est)
    small = build_chunks(doc, 400, est, first_max=100)
    assert small[0].tokens <= 100 < normal[0].tokens
    assert all(c.tokens <= 400 for c in small[1:])
    assert [p.block_id for c in small for p in c.pieces] == [p.block_id for c in normal for p in c.pieces]


def test_build_chunks_respects_block_filter_and_masks():
    doc = MarkdownParser().parse_string("A $x$.\n\nB.\n\nC.\n", "d", "x.md")
    chunks = build_chunks(doc, 1200, block_ids={"s0-b0000", "s0-b0002"})
    assert [p.text for c in chunks for p in c.pieces] == ["A §1§.", "C."]
    assert chunks[0].pieces[0].source_text == "A $x$."


def _chunks(sizes, sections=None):
    from app.translation.chunker import Chunk, Piece
    from app.translation.masking import Masked

    out = []
    for i, s in enumerate(sizes):
        c = Chunk(sections[i] if sections else 0)
        c.pieces.append(Piece(f"b{i}", "paragraph", 0, 1, Masked("x"), s))
        out.append(c)
    return out


def test_make_parts_small_documents():
    assert make_parts([], 4) == []
    assert [len(p) for p in make_parts(_chunks([10, 10, 10]), 4)] == [1, 1, 1]


def test_make_parts_prefers_section_boundaries():
    sizes = [100] * 40
    sections = [i // 5 for i in range(40)]  # 5 チャンクごとに章
    parts = make_parts(_chunks(sizes, sections), 2)
    assert 3 <= len(parts) <= 6
    flat = [c for p in parts for c in p]
    assert len(flat) == 40  # 順番どおり、欠けずに入る
    for p in parts[:-1]:
        assert p[-1].section_index != flat[flat.index(p[-1]) + 1].section_index or sum(c.tokens for c in p) >= 600
