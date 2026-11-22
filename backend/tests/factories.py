"""テスト用の PDF と EPUB をその場で作る（著作権の心配がない自作の文章だけを使う）。"""
from __future__ import annotations

from pathlib import Path

import pymupdf

PARAS = [
    "Local language models have become practical for everyday tasks. A single consumer GPU can now run "
    "models with tens of billions of parameters at interactive speeds.",
    "Translation is a natural fit for this setup. Documents such as contracts, internal reports, and "
    "unpublished research often cannot be sent to external services.",
    "The main challenge is length. A book or a long technical manual does not fit into the context window "
    "of a model, so the text must be split into smaller pieces and translated one after another.",
]


def make_pdf(path: Path, with_toc: bool = True) -> Path:
    """3ページの論文風 PDF。各ページにヘッダーとページ番号、2ページ目にページをまたぐ段落と図、3ページ目に参考文献。"""
    doc = pymupdf.open()
    width, height = 595, 842

    def page(n: int):
        p = doc.new_page(width=width, height=height)
        p.insert_text((72, 40), "Journal of Local Computing, Vol. 3", fontsize=9)
        p.insert_text((width / 2, height - 30), str(n), fontsize=9)
        return p

    def para(p, y: float, text: str, size: float = 11) -> float:
        rect = pymupdf.Rect(72, y, width - 72, y + 200)
        rc = p.insert_textbox(rect, text, fontsize=size, fontname="helv")
        used = 200 - rc if rc >= 0 else 200
        return y + used + 10

    p1 = page(1)
    y = para(p1, 80, "1 Introduction", size=18)
    for t in PARAS:
        y = para(p1, y, t)
    y = para(p1, y + 10, "2 Method", size=18)
    # ページの最後の段落は文の途中で終わり、次のページへ続く
    y = para(p1, y, "We split each document into blocks and send several blocks together, which keeps the "
                    "structure of the original text intact and reduces the number of requests that")

    p2 = page(2)
    y = para(p2, 80, "the model has to process. Each request carries a short history of previous pairs.")
    p2.draw_rect(pymupdf.Rect(150, y + 10, 445, y + 160), color=(0, 0, 0), fill=(0.8, 0.85, 0.9))
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 40), 0)
    pix.set_rect(pix.irect, (120, 160, 200))
    p2.insert_image(pymupdf.Rect(250, y + 30, 345, y + 140), pixmap=pix)
    y = para(p2, y + 175, "Figure 1: Overview of the translation pipeline.")
    y = para(p2, y, "The pipeline runs four workers in parallel, and each worker takes the next part of "
                    "the document when it becomes free.")

    p3 = page(3)
    y = para(p3, 80, "3 Results", size=18)
    y = para(p3, y, "Parallel translation improved throughput by a factor of about 2.7 in our tests.")
    y = para(p3, y + 10, "References", size=18)
    y = para(p3, y, "[1] A. Author. Local models for translation. Journal of Testing, 2025.")
    para(p3, y, "[2] B. Writer. Splitting long documents. Proceedings of Examples, 2026.")

    if with_toc:
        doc.set_toc([[1, "1 Introduction", 1], [1, "2 Method", 1], [1, "3 Results", 3]])
    doc.save(path)
    doc.close()
    return path


def make_epub(path: Path) -> Path:
    """表紙（画像だけ）と2章の EPUB。ルビ、脚注、画像、script を含む。"""
    from ebooklib import epub

    book = epub.EpubBook()
    book.set_identifier("test-book-1")
    book.set_title("The Test Book")
    book.set_language("en")
    book.add_author("Test Author")

    cover = epub.EpubHtml(title="Cover", file_name="cover.xhtml", lang="en")
    cover.content = '<html><body><img src="cover.png" alt=""/></body></html>'
    ch1 = epub.EpubHtml(title="Chapter One", file_name="ch1.xhtml", lang="en")
    ch1.content = (
        '<html xmlns:epub="http://www.idpf.org/2007/ops"><body>'
        "<h1>Chapter One</h1>"
        "<p>The old lighthouse stood at the edge of the cliff.<a epub:type=\"noteref\" href=\"#n1\">1</a></p>"
        "<p>The sign read <ruby>灯台<rt>とうだい</rt></ruby> in old letters.</p>"
        '<p><img src="lh.png" alt="A lighthouse at night"/></p>'
        "<script>alert('x')</script>"
        '<aside epub:type="footnote" id="n1"><p>Built in 1902 by the harbor authority.</p></aside>'
        "</body></html>"
    )
    ch2 = epub.EpubHtml(title="Chapter Two", file_name="ch2.xhtml", lang="en")
    ch2.content = (
        "<html><body><h1>Chapter Two</h1>"
        "<p>She climbed the <em>stairs</em> slowly.</p>"
        "<ul><li>The first key</li><li>The second key</li></ul>"
        "</body></html>"
    )
    for c in (cover, ch1, ch2):
        book.add_item(c)
    book.toc = [epub.Link("ch1.xhtml", "Chapter One", "c1"), epub.Link("ch2.xhtml", "Chapter Two", "c2")]
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    book.spine = [cover, "nav", ch1, ch2]
    epub.write_epub(str(path), book)
    return path


def make_drm_epub(path: Path) -> Path:
    import zipfile

    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml", "<container/>")
        z.writestr(
            "META-INF/encryption.xml",
            '<encryption><EncryptedData><CipherData><CipherReference URI="OEBPS/ch1.xhtml"/>'
            "</CipherData></EncryptedData></encryption>",
        )
    return path


def make_scanned_pdf(path: Path) -> Path:
    """文字を持たない（画像だけの）PDF。"""
    doc = pymupdf.open()
    for _ in range(2):
        p = doc.new_page()
        pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 100, 100), 0)
        pix.set_rect(pix.irect, (200, 200, 200))
        p.insert_image(p.rect, pixmap=pix)
    doc.save(path)
    doc.close()
    return path
