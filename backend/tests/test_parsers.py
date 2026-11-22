from pathlib import Path

import pytest

from app.exporters.markdown import export_markdown
from app.parsers import ParseError, detect_format, parse_file, parse_text
from app.parsers.markdown import MarkdownParser
from app.parsers.text import TextParser, split_paragraphs

FIXTURES = Path(__file__).parent / "fixtures"


def md_doc():
    return parse_file(FIXTURES / "sample.md", "d1", "sample.md")


def test_markdown_blocks_and_types():
    doc = md_doc()
    types = [b.type for _, b in doc.iter_blocks()]
    assert types == [
        "front_matter", "heading", "paragraph", "heading", "list", "paragraph", "table", "code",
        "quote", "raw", "heading", "paragraph", "rule", "footnote",
    ]
    assert doc.title == "Getting Started"


def test_markdown_translatable_flags():
    doc = md_doc()
    flags = [(b.type, b.translatable) for _, b in doc.iter_blocks()]
    assert flags == [
        ("front_matter", False), ("heading", True), ("paragraph", True), ("heading", True),
        ("list", True), ("paragraph", True), ("table", True), ("code", False), ("quote", True),
        ("raw", False), ("heading", True),
        ("paragraph", False),  # すでに日本語
        ("rule", False), ("footnote", True),
    ]


def test_markdown_sections_split_at_h1():
    doc = md_doc()
    assert [s.title for s in doc.sections] == ["Getting Started", "Configuration"]
    assert doc.sections[0].blocks[0].type == "front_matter"


def test_markdown_roundtrip_without_translation_is_identical():
    src = (FIXTURES / "sample.md").read_text(encoding="utf-8")
    assert export_markdown(md_doc(), {}) == src


def test_markdown_keeps_extra_blank_lines():
    src = "# A\n\n\n\nPara one.\nline two.\n\n- a\n- b\n"
    doc = MarkdownParser().parse_string(src, "d", "x.md")
    assert export_markdown(doc, {}) == src


def test_heading_level_attr():
    doc = MarkdownParser().parse_string("## Sub\n\ntext\n", "d", "x.md")
    b = doc.sections[0].blocks[0]
    assert b.attrs == {"level": 2}
    assert doc.title == "x"  # H1 がなければファイル名


def test_text_paragraphs_with_blank_lines():
    text = "First line of para\nwraps here.\n\nSecond para.\n\n\nThird para."
    assert split_paragraphs(text) == ["First line of para wraps here.", "Second para.", "Third para."]


def test_text_without_blank_lines_splits_at_sentence_end():
    text = "\n".join([
        "This is a long line that is wrapped at a fixed",
        "width and continues here.",
        "Another paragraph starts and it is also",
        "wrapped across lines.",
        "A third one.",
        "And a fourth para-",
        "graph with a hyphen.",
    ])
    assert split_paragraphs(text) == [
        "This is a long line that is wrapped at a fixed width and continues here.",
        "Another paragraph starts and it is also wrapped across lines.",
        "A third one.",
        "And a fourth paragraph with a hyphen.",
    ]


def test_text_parser_document(tmp_path):
    p = tmp_path / "a.txt"
    p.write_bytes("Hello world.\n\nこんにちは、世界。\n".encode("shift_jis"))
    doc = parse_file(p, "d", "a.txt")
    blocks = [b for _, b in doc.iter_blocks()]
    assert [b.source_md for b in blocks] == ["Hello world.", "こんにちは、世界。"]
    assert [b.translatable for b in blocks] == [True, False]


def test_detect_format():
    assert detect_format("a.MD", b"# x") == "md"
    assert detect_format("a.pdf", b"%PDF-1.7") == "pdf"
    with pytest.raises(ParseError) as e:
        detect_format("a.docx", b"PK")
    assert e.value.code == "UNSUPPORTED_FORMAT"
    with pytest.raises(ParseError):
        detect_format("a.pdf", b"not a pdf")


def test_parse_text_pasted():
    doc = parse_text("# Title\n\nBody text.", "d")
    assert [b.type for _, b in doc.iter_blocks()] == ["heading", "paragraph"]
    assert TextParser  # 読み込みの確認
