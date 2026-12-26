"""元の文書の図の取り出し・表示・HTML への埋め込み（基本設計書 5.15）。"""
from __future__ import annotations

import random
import re
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path

import pymupdf
import pytest
from fastapi.testclient import TestClient

from app.exporters.bundle import build_export
from app.figures import FigureStore, figure_path, image_size, image_type, is_figure_only, mark_figure_text, take_tokens, token
from app.main import create_app
from app.models.document import Block, Document, Section
from app.parsers import ParseOptions, parse_file
from app.parsers.epub import xhtml_to_markdown
from app.translation.engines.fake import FakeEngine
from tests.factories import make_epub, make_pdf

BODY = "This paragraph is ordinary body text that describes the method in enough words to fill a line. "


@dataclass
class T:
    text: str
    status: str = "done"


def png(w: int = 60, h: int = 30, color=(200, 30, 30)) -> bytes:
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, w, h), 0)
    pix.set_rect(pix.irect, color)
    return pix.tobytes("png")


def figures(doc: Document) -> list[tuple[Block, dict]]:
    return [(b, f) for _, b in doc.iter_blocks() for f in b.attrs.get("figures", [])]


def parse(path: Path, out: Path) -> Document:
    return parse_file(path, "d", path.name, ParseOptions(figures_dir=out))


# --- 部品 ----------------------------------------------------------------------

def test_tokens_are_removed_and_figure_text_stays_one_paragraph():
    from app.parsers.markdown import markdown_blocks

    blocks = markdown_blocks(f"[図]{token(3)}{token(4)}\n\n{mark_figure_text('- Step 1' + chr(10) * 2 + '# Step 2')}\n")
    assert [b.top.type for b in blocks] == ["paragraph", "paragraph"]
    assert take_tokens(blocks[0].top.text) == ("[図]", [3, 4], False)
    assert take_tokens(blocks[1].top.text) == ("- Step 1\n# Step 2", [], True)


def test_image_type_uses_content_not_name():
    assert image_type(png()) == "png"
    assert image_type(b'<?xml version="1.0"?><svg xmlns="http://www.w3.org/2000/svg"/>') == "svg"
    assert image_type(b"<html><script>alert(1)</script></html>") is None
    assert image_type(b"") is None


def test_image_size():
    assert image_size(png(60, 30), "png") == (60, 30)
    jpg = pymupdf.Pixmap(png(61, 31)).tobytes("jpg")
    assert image_type(jpg) == "jpg" and image_size(jpg, "jpg") == (61, 31)
    assert image_size(jpg[:10], "jpg") is None and image_size(b"\x89PNG", "png") is None


def test_figure_only():
    assert is_figure_only("[図]") and is_figure_only("[図: A cat] [図]")
    assert not is_figure_only("See [図: A cat].")


def test_figure_path_rejects_other_names(tmp_path):
    store = FigureStore(tmp_path / "figs")
    assert store.add(b"not an image") is None
    assert store.add(png()) == 0
    (tmp_path / "secret.png").write_bytes(png())
    assert figure_path(tmp_path / "figs", "f0001.png") is not None
    for bad in ("../secret.png", "..\\secret.png", "secret.png", "f0002.png", "f0001.png/..", ""):
        assert figure_path(tmp_path / "figs", bad) is None


# --- PDF ----------------------------------------------------------------------

def make_figure_pdf(path: Path, rotate: int = 0) -> Path:
    """線で描いた図（説明文つき）、小さなアイコン（説明文なし）、小さな図（説明文つき）がある PDF。"""
    d = pymupdf.open()
    p = d.new_page()
    p.insert_textbox((72, 72, 520, 170), BODY * 4, fontsize=11)
    s = p.new_shape()
    for i in range(4):
        s.draw_rect(pymupdf.Rect(100 + i * 100, 240, 170 + i * 100, 300))
        s.finish(color=(0, 0, 1), fill=(0.8, 0.9, 1))
    for i in range(3):
        s.draw_line((170 + i * 100, 270), (200 + i * 100, 270))
        s.finish(color=(0, 0, 0))
    s.commit()
    for i in range(4):
        p.insert_text((110 + i * 100, 274), f"Step {i + 1}", fontsize=10)
    p.insert_text((72, 325), "Figure 1: Pipeline overview of the system.", fontsize=10)
    p.insert_textbox((72, 360, 520, 440), BODY * 3, fontsize=11)
    p.insert_image((80, 470, 118, 508), stream=png(40, 40))  # アイコン
    p.insert_textbox((140, 470, 500, 530), BODY * 2, fontsize=10)
    p.insert_textbox((72, 560, 520, 640), BODY * 3, fontsize=11)
    p.set_rotation(rotate)
    d.save(path)
    return path


def test_pdf_figures_are_cropped_and_text_is_kept(tmp_path):
    p = make_figure_pdf(tmp_path / "a.pdf")
    doc = parse(p, tmp_path / "figs")
    got = figures(doc)
    assert len(got) == 1  # アイコンは保存しない
    block, fig = got[0]
    assert block.source_md == "[図]" and block.type == "figure" and not block.translatable
    assert abs(fig["width"] - 370 * 96 / 72) < 25 and abs(fig["height"] - 60 * 96 / 72) < 25
    pix = pymupdf.Pixmap((tmp_path / "figs" / fig["name"]).read_bytes())
    assert pix.width > 900  # 200dpi で切り抜く
    # 図の中の文字は、取り出した文字として残す（Markdown・テキストの出力は今までどおり）
    inner = [b for _, b in doc.iter_blocks() if b.attrs.get("in_figure")]
    assert len(inner) == 1 and "Step 1" in inner[0].source_md and not inner[0].translatable
    plain = parse_file(p, "d", "a.pdf")
    assert not figures(plain)
    assert re.sub(r"\s+", "", build_export(doc, {}, "md", False, False, "a").body.decode()) == \
        re.sub(r"\s+", "", build_export(plain, {}, "md", False, False, "a").body.decode())


def test_pdf_small_figure_with_caption_is_kept(tmp_path):
    d = pymupdf.open()
    p = d.new_page()
    p.insert_textbox((72, 72, 520, 170), BODY * 4, fontsize=11)
    p.insert_image((250, 200, 310, 240), stream=png())
    p.insert_text((200, 256), "Figure 1-4. Actor symbol for drawings", fontsize=10)
    p.insert_textbox((72, 290, 520, 400), BODY * 4, fontsize=11)
    d.save(tmp_path / "s.pdf")
    assert len(figures(parse(tmp_path / "s.pdf", tmp_path / "figs"))) == 1


def test_icon_below_another_figures_caption_is_not_a_figure(tmp_path):
    from app.parsers.pdf_figures import _has_caption

    figure, caption, icon = pymupdf.Rect(155, 90, 349, 258), pymupdf.Rect(72, 265, 300, 280), pymupdf.Rect(85, 290, 127, 347)
    assert _has_caption(figure, [caption], [figure, icon])
    assert not _has_caption(icon, [caption], [figure, icon])
    assert _has_caption(icon, [caption], [icon])  # 説明文が上にある図
    # 中央の図と、左寄せの短い説明文（横の範囲が重ならない）
    assert _has_caption(pymupdf.Rect(228, 166, 276, 191), [pymupdf.Rect(72, 200, 228, 212)], [])


@pytest.mark.parametrize("text, expected", [
    ("Figure 1-15. Interface element symbol", True), ("**Figure 1 Methodology overview**", True),
    ("_Figure A-1. Top-level diagram_", True), ("Fig. 3: results", True), ("Figure 2.", True), ("図1 全体の流れ", True),
    ("Figure 1-6 shows a basic line", False), ("Figures 1-6, 1-7, and 1-8 are standard shapes", False),
    ("Diagrams are useful", False),
])
def test_figure_caption_or_body_text(text, expected):
    from app.parsers.pdf_figures import _FIGURE_CAPTION

    assert bool(_FIGURE_CAPTION.match(text)) is expected


def test_pdf_rotated_page(tmp_path):
    """回転したページでも、図の場所を正しく切り抜く。"""
    d = pymupdf.open()
    p = d.new_page()
    p.insert_textbox((72, 72, 520, 300), BODY * 8, fontsize=11)
    p.insert_image((120, 380, 420, 530), stream=png(300, 150))
    p.set_rotation(90)
    d.save(tmp_path / "r.pdf")
    (_, fig), = figures(parse(tmp_path / "r.pdf", tmp_path / "figs"))
    pix = pymupdf.Pixmap((tmp_path / "figs" / fig["name"]).read_bytes())
    r, g, b = pix.pixel(pix.width // 2, pix.height // 2)[:3]
    assert r > 180 and g < 60 and b < 60 and fig["height"] > fig["width"]


def test_pdf_two_columns(tmp_path):
    """2段組み：それぞれの段の図を、その段の幅で切り抜く。"""
    d = pymupdf.open()
    p = d.new_page()
    for x, color in ((60, (200, 30, 30)), (310, (30, 30, 200))):
        p.insert_textbox((x, 72, x + 225, 300), BODY * 5, fontsize=10)
        p.insert_image((x + 10, 320, x + 215, 440), stream=png(205, 120, color))
        p.insert_textbox((x, 446, x + 225, 480), f"Figure {1 if x == 60 else 2}: A picture in this column.", fontsize=9)
        p.insert_textbox((x, 490, x + 225, 700), BODY * 5, fontsize=10)
    d.save(tmp_path / "c.pdf")
    got = figures(parse(tmp_path / "c.pdf", tmp_path / "figs"))
    assert len(got) == 2
    reds = [pymupdf.Pixmap((tmp_path / "figs" / f["name"]).read_bytes()).pixel(50, 50)[0] for _, f in got]
    assert reds[0] > 180 and reds[1] < 60  # 左の段の図が先
    assert all(f["width"] < 300 for _, f in got)


def test_photo_is_saved_as_jpeg(tmp_path):
    # 写真のような画像：なめらかな色の変化に、弱いノイズを重ねる
    rnd = random.Random(1)
    w, h = 400, 300
    data = bytes(min(255, (x + y) // 3 + 20 * c + rnd.randrange(6)) for y in range(h) for x in range(w) for c in range(3))
    pix = pymupdf.Pixmap(pymupdf.csRGB, w, h, data, False)
    d = pymupdf.open()
    p = d.new_page()
    p.insert_textbox((72, 72, 520, 170), BODY * 4, fontsize=11)
    p.insert_image((100, 200, 500, 500), pixmap=pix)
    d.save(tmp_path / "p.pdf")
    (_, fig), = figures(parse(tmp_path / "p.pdf", tmp_path / "figs"))
    assert fig["name"].endswith(".jpg")


# --- EPUB ---------------------------------------------------------------------

def make_figure_epub(path: Path) -> Path:
    """make_epub の EPUB に画像を足す（OEBPS/EPUB のどちらのフォルダーでもよいように、書き直して作る）。"""
    make_epub(path)
    with zipfile.ZipFile(path) as z:
        files = {i.filename: z.read(i) for i in z.infolist()}
    opf = next(n for n in files if n.endswith(".opf"))
    base = opf.rsplit("/", 1)[0] + "/"
    manifest = b"".join(
        f'<item id="i{i}" href="{n}" media-type="{m}"/>'.encode()
        for i, (n, m) in enumerate([("cover.png", "image/png"), ("lh.png", "image/png")]))
    files[opf] = files[opf].replace(b"</manifest>", manifest + b"</manifest>")
    files[base + "cover.png"], files[base + "lh.png"] = png(300, 400), png(80, 50)
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", files.pop("mimetype"), compress_type=zipfile.ZIP_STORED)
        for n, b in files.items():
            z.writestr(n, b)
    return path


def test_epub_images_are_saved(tmp_path):
    doc = parse(make_figure_epub(tmp_path / "b.epub"), tmp_path / "figs")
    got = figures(doc)
    assert [b.source_md for b, _ in got] == ["[図]", "[図: A lighthouse at night]"]
    assert [(f["width"], f["height"]) for _, f in got] == [(300, 400), (80, 50)]
    assert got[1][0].type == "figure" and got[1][0].translatable


def test_epub_missing_images_keep_the_mark(tmp_path):
    doc = parse(make_epub(tmp_path / "b.epub"), tmp_path / "figs")
    assert not figures(doc)
    assert any(b.source_md == "[図: A lighthouse at night]" for _, b in doc.iter_blocks())


def test_epub_external_and_svg_wrapped_images(tmp_path):
    from app.parsers.epub import _figure_saver

    class Item:
        def get_name(self): return "OEBPS/images/a b.png"
        def get_content(self): return png()

    class Book:
        def get_items(self): return [Item()]

    save = _figure_saver(Book(), FigureStore(tmp_path / "figs"))
    assert save("OEBPS/text/c.xhtml", "../images/a%20b.png") == 0
    assert save("OEBPS/d.xhtml", "images/a%20b.png#x") == 0  # 同じ画像は1回だけ保存する
    for bad in ("https://example.com/x.png", "//example.com/x.png", "../../../../etc/passwd", "file:///etc/passwd"):
        assert save("OEBPS/text/c.xhtml", bad) is None
    seen = []
    md, _ = xhtml_to_markdown('<body><svg><image xlink:href="cover.jpg"/></svg></body>', lambda s: seen.append(s) or 7)
    assert seen == ["cover.jpg"] and take_tokens(md)[:2] == ("[図]", [7])


def test_epub_small_icons_are_not_figures(tmp_path):
    from app.parsers.epub import _figure_saver

    class Item:
        def __init__(self, name, data): self.name, self.data = name, data
        def get_name(self): return self.name
        def get_content(self): return self.data

    class Book:
        def get_items(self): return [Item("a/icon.png", png(12, 12)), Item("a/rule.png", png(400, 20))]

    save = _figure_saver(Book(), FigureStore(tmp_path / "figs"))
    assert save("a/c.xhtml", "icon.png") is None
    assert save("a/c.xhtml", "rule.png") == 0  # 細長い図は残す


def test_epub_code_callouts_become_numbers():
    co = '<a class="co" href="#x"><img src="assets/{}.png"/></a>'
    md, _ = xhtml_to_markdown(f"<body><pre>run() {co.format(12)}</pre><p>{co.format(12)} Runs it.</p>"
                              '<p><a href="#y"><img src="assets/3.png"/></a></p></body>')
    assert "run() (12)" in md and "(12) Runs it." in md and md.endswith("[図]")


# --- HTML への埋め込み -----------------------------------------------------------

def figure_doc(tmp_path: Path) -> Document:
    store = FigureStore(tmp_path / "figs")
    for color in ((255, 0, 0), (0, 255, 0), (0, 0, 255)):
        store.add(png(color=color))
    f = store.items
    blocks = [
        Block(id="a", type="heading", source_md="# Title", translatable=True),
        Block(id="b", type="figure", source_md="[図]", translatable=False, attrs={"figures": [f[0]]}),
        Block(id="c", type="figure", source_md="Step 1", translatable=False, attrs={"in_figure": True}),
        Block(id="d", type="figure", source_md="[図: A cat]", translatable=True, attrs={"figures": [f[1]]}),
        Block(id="e", type="paragraph", source_md="Press [図: OK] now.", translatable=True, attrs={"figures": [f[2]]}),
    ]
    return Document(id="d", title="T", source_format="pdf", source_filename="t.pdf",
                    sections=[Section(index=0, blocks=blocks)])


TRS = {"a": T("# 題名"), "d": T('[図: 猫"><script>alert(1)</script>]'), "e": T("今すぐ[図: OK]を押す。")}


@pytest.mark.parametrize("bilingual", [False, True])
def test_html_embeds_figures(tmp_path, bilingual):
    doc = figure_doc(tmp_path)
    out = build_export(doc, TRS, "html", bilingual, False, "t", figures_dir=tmp_path / "figs").body.decode()
    assert out.count("<img ") == 3 == out.count('src="data:image/png;base64,')
    assert "Step 1" not in out  # 画像と重なる文字は出さない
    assert "今すぐ[図: OK]を押す。" in out
    assert "<script>alert" not in out and 'alt="猫&quot;&gt;' in out  # 代替テキストは文字として扱う
    assert not re.search("[\ufdd0-\ufdd2]", out)
    assert doc.sections[0].blocks[1].source_md == "[図]"  # 元の文書は変えない


def test_html_without_files_keeps_marks_and_text(tmp_path):
    doc = figure_doc(tmp_path)
    out = build_export(doc, TRS, "html", False, False, "t", figures_dir=tmp_path / "nothing").body.decode()
    assert "<img" not in out and "[図]" in out and "Step 1" in out


def test_markdown_and_text_are_unchanged(tmp_path):
    doc = figure_doc(tmp_path)
    for fmt in ("md", "txt"):
        assert build_export(doc, TRS, fmt, False, False, "t", figures_dir=tmp_path / "figs").body == \
            build_export(doc, TRS, fmt, False, False, "t").body


# --- API ----------------------------------------------------------------------

def test_api_serves_and_deletes_figures(tmp_path):
    app = create_app(data_dir=tmp_path / "data", config_path=tmp_path / "settings.toml", log_dir=tmp_path / "logs",
                     engine_factory=lambda _s: FakeEngine(), poll_engine=False)
    with TestClient(app, base_url="http://localhost") as client:
        pdf = make_pdf(tmp_path / "paper.pdf").read_bytes()
        ids = []
        for _ in range(2):
            doc_id = client.post("/api/documents", files={"file": ("paper.pdf", pdf)}).json()["id"]
            for _ in range(200):
                if client.get(f"/api/documents/{doc_id}").json()["status"] != "parsing":
                    break
                time.sleep(0.1)
            ids.append(doc_id)
        doc_id, other = ids
        blocks = client.get(f"/api/documents/{doc_id}/blocks").json()["blocks"]
        fig, = [f for b in blocks for f in b["attrs"].get("figures", [])]
        r = client.get(f"/api/documents/{doc_id}/figures/{fig['name']}")
        assert r.status_code == 200 and r.headers["content-type"] == "image/png" and image_type(r.content) == "png"
        assert "sandbox" in r.headers["content-security-policy"]
        for bad in (f"{doc_id}/figures/f9999.png", f"{doc_id}/figures/..%2F..%2Fapp.db", f"d_none/figures/{fig['name']}"):
            assert client.get(f"/api/documents/{bad}").status_code == 404
        assert client.delete(f"/api/documents/{doc_id}").status_code == 204
        assert not (tmp_path / "data" / "figures" / doc_id).exists()
        assert (tmp_path / "data" / "figures" / other / fig["name"]).exists()
