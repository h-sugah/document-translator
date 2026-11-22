"""PDF・EPUB のパーサー（実装の順番6）。テスト用の文書はその場で作る。"""
from __future__ import annotations

import zipfile

import pytest

from app.exporters.markdown import export_markdown
from app.parsers import ParseError, ParseOptions, parse_file
from app.parsers.epub import EpubLimits, check_zip, xhtml_to_markdown
from tests.factories import make_drm_epub, make_epub, make_pdf, make_scanned_pdf


@pytest.fixture(scope="module")
def pdf_doc(tmp_path_factory):
    p = make_pdf(tmp_path_factory.mktemp("pdf") / "paper.pdf")
    return parse_file(p, "d", "paper.pdf")


def blocks(doc):
    return [b for _, b in doc.iter_blocks()]


# --- PDF ----------------------------------------------------------------------

def test_pdf_sections_follow_bookmarks(pdf_doc):
    assert [s.title for s in pdf_doc.sections] == ["1 Introduction", "2 Method", "3 Results"]
    assert pdf_doc.title == "1 Introduction"  # PDF に題名がなければ最初の見出し
    assert pdf_doc.meta["page_count"] == 3


def test_pdf_removes_header_footer_and_page_numbers(pdf_doc):
    texts = [b.source_md for b in blocks(pdf_doc)]
    assert not any("Journal of Local Computing" in t for t in texts)
    assert not any(t.strip() in {"1", "2", "3"} for t in texts)


def test_pdf_joins_paragraph_across_pages(pdf_doc):
    joined = [b for b in blocks(pdf_doc) if "number of requests that the model has to process" in b.source_md]
    assert len(joined) == 1
    assert joined[0].attrs["page"] == 1


def test_pdf_figure_caption_and_references(pdf_doc):
    bs = blocks(pdf_doc)
    fig = [b for b in bs if b.type == "figure"]
    assert len(fig) == 1 and fig[0].source_md == "[図]" and not fig[0].translatable
    cap = [b for b in bs if b.type == "caption"]
    assert cap and cap[0].source_md.startswith("Figure 1:") and cap[0].translatable
    refs = [b for b in bs if b.type == "reference"]
    assert len(refs) == 2 and not any(b.translatable for b in refs)
    heading = next(b for b in bs if b.source_md.endswith("References"))
    assert heading.translatable  # 見出しそのものは訳す
    assert all("page" in b.attrs for b in bs)


def test_pdf_translate_references_option(tmp_path):
    p = make_pdf(tmp_path / "paper.pdf")
    doc = parse_file(p, "d", "paper.pdf", ParseOptions(translate_references=True))
    assert all(b.translatable for b in blocks(doc) if b.type == "reference")


def test_pdf_without_bookmarks_splits_by_pages(tmp_path):
    p = make_pdf(tmp_path / "paper.pdf", with_toc=False)
    doc = parse_file(p, "d", "paper.pdf", ParseOptions(section_pages=2))
    assert len(doc.sections) == 2
    assert doc.sections[0].title == "1 Introduction"
    assert doc.sections[1].title == "3 Results"


def test_pdf_keep_header_footer_option(tmp_path):
    p = make_pdf(tmp_path / "paper.pdf")
    doc = parse_file(p, "d", "paper.pdf", ParseOptions(remove_header_footer=False))
    assert any("Journal of Local Computing" in b.source_md for b in blocks(doc))


def test_scanned_pdf_is_rejected(tmp_path):
    with pytest.raises(ParseError) as e:
        parse_file(make_scanned_pdf(tmp_path / "scan.pdf"), "d", "scan.pdf")
    assert e.value.code == "PDF_NO_TEXT"


def test_pdf_roundtrip_export(pdf_doc):
    out = export_markdown(pdf_doc, {})
    assert out.startswith("# 1 Introduction")
    assert "[図]" in out and "Figure 1:" in out


# --- EPUB ---------------------------------------------------------------------

@pytest.fixture(scope="module")
def epub_doc(tmp_path_factory):
    p = make_epub(tmp_path_factory.mktemp("epub") / "book.epub")
    return parse_file(p, "d", "book.epub")


def test_epub_metadata_and_chapters(epub_doc):
    assert epub_doc.title == "The Test Book"
    assert epub_doc.meta["author"] == "Test Author"
    titles = [s.title for s in epub_doc.sections]
    assert "Chapter One" in titles and "Chapter Two" in titles
    assert titles.index("Chapter One") < titles.index("Chapter Two")


def test_epub_cover_is_figure_only(epub_doc):
    cover = epub_doc.sections[0]
    assert [b.type for b in cover.blocks] == ["figure"]
    assert not cover.blocks[0].translatable


def test_epub_cleaning_ruby_images_script_footnotes(epub_doc):
    ch1 = next(s for s in epub_doc.sections if s.title == "Chapter One")
    text = "\n".join(b.source_md for b in ch1.blocks)
    assert "とうだい" not in text and "灯台" in text  # ルビの読みは除く
    assert "alert" not in text  # script は除く
    fig = next(b for b in ch1.blocks if b.type == "figure")
    assert fig.source_md == "[図: A lighthouse at night]" and fig.translatable  # 代替テキストは訳す
    assert ch1.blocks[-1].type == "footnote"
    assert "Built in 1902" in ch1.blocks[-1].source_md  # 脚注は章の終わりへ
    assert text.index("Built in 1902") > text.index("old letters")


def test_epub_lists_and_emphasis(epub_doc):
    ch2 = next(s for s in epub_doc.sections if s.title == "Chapter Two")
    assert [b.type for b in ch2.blocks] == ["heading", "paragraph", "list"]
    assert "*stairs*" in ch2.blocks[1].source_md or "_stairs_" in ch2.blocks[1].source_md
    assert ch2.blocks[2].source_md == "- The first key\n- The second key"


def test_epub_drm_is_rejected(tmp_path):
    with pytest.raises(ParseError) as e:
        parse_file(make_drm_epub(tmp_path / "drm.epub"), "d", "drm.epub")
    assert e.value.code == "EPUB_DRM"


def test_epub_font_obfuscation_is_allowed(tmp_path):
    p = tmp_path / "font.epub"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("mimetype", "application/epub+zip")
        z.writestr("META-INF/encryption.xml", '<e><CipherReference URI="OEBPS/fonts/a.otf"/></e>')
    check_zip(p, EpubLimits())  # 例外にならない


def test_epub_zip_limits(tmp_path):
    p = tmp_path / "bomb.epub"
    with zipfile.ZipFile(p, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr("mimetype", "application/epub+zip")
        z.writestr("big.txt", "0" * (3 * 1024 * 1024))
        z.writestr("../evil.txt", "x")
    with pytest.raises(ParseError) as e:
        check_zip(p, EpubLimits(max_uncompressed_mb=1))
    assert e.value.code == "EPUB_UNSAFE"
    with pytest.raises(ParseError):
        check_zip(p, EpubLimits())  # 不正なパス


def test_xhtml_to_markdown_headings_and_tables():
    md, notes = xhtml_to_markdown(
        "<html><body><h2>Sub</h2><table><tr><th>A</th><th>B</th></tr><tr><td>1</td><td>2</td></tr></table>"
        '<div role="doc-endnote"><p>End note.</p></div></body></html>'
    )
    assert md.startswith("## Sub")
    assert "| A | B |" in md
    assert notes == ["End note."]


def test_pdf_table_cell_wraps_are_joined():
    # セルの幅による折り返しは空白に戻し、箇条書き・文の終わり・短い行のあとの改行は残す（2026-11-21）
    from app.parsers.pdf import _join_table_wraps

    row = ("|v8|9.5Implement DMARC<br>To lower the chance of spoofed or modified emails from valid domains,<br>"
           "implement DMARC policy and verification, starting with implementing the Sender<br>"
           "Policy Framework (SPF).|●|")
    assert _join_table_wraps(row) == (
        "|v8|9.5Implement DMARC<br>To lower the chance of spoofed or modified emails from valid domains, "
        "implement DMARC policy and verification, starting with implementing the Sender Policy Framework (SPF).|●|")
    toc = "|1.1.2 Ensure two emergency access accounts ...... 24<br>1.1.3 Ensure that between two and four|<br>x|"
    assert _join_table_wraps(toc) == "|1.1.2 Ensure two emergency access accounts ...... 24<br>1.1.3 Ensure that between two and four|x|"
    assert _join_table_wraps("|Done.<br>Next step here|multi-<br>factor|") == "|Done.<br>Next step here|multi-factor|"
    assert _join_table_wraps("|---|---|") == "|---|---|"
