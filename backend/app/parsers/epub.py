"""EPUB のパーサー（基本設計書 5.2）。

1. ZIP の安全確認（ファイル数、展開後の大きさ、パス）と DRM の検出
2. spine（読む順序）に沿って XHTML を読み、目次から章の題名を取る
3. XHTML を整えてから Markdown に変換する
   - script・style を除く／ルビは本文だけ残す／画像は [図: 代替テキスト] にし、画像そのものは保存する（5.15）
   - 脚注は本文から取り出し、章の終わりにまとめる
4. Markdown をブロックに分ける。spine の1ファイルを1つの章にする
"""
from __future__ import annotations

import posixpath
import re
import warnings
import zipfile
from pathlib import Path
from typing import Callable
from urllib.parse import unquote, urlsplit

from bs4 import BeautifulSoup, XMLParsedAsHTMLWarning
from markdownify import markdownify

from app.figures import FigureStore, image_size, image_type, take_tokens, token
from app.markdown import TopBlock
from app.models.document import Block, Document, Section
from app.parsers.base import ParseError, ParseOptions, title_from_filename
from app.parsers.markdown import heading_text, make_block, markdown_blocks

warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)

_FOOTNOTE_TYPES = {"footnote", "endnote", "rearnote", "note", "doc-footnote", "doc-endnote"}
_FONT_EXT = (".otf", ".ttf", ".woff", ".woff2")


class EpubLimits:
    def __init__(self, max_entries: int = 5000, max_uncompressed_mb: int = 500):
        self.max_entries = max_entries
        self.max_bytes = max_uncompressed_mb * 1024 * 1024


def check_zip(path: Path, limits: EpubLimits) -> None:
    try:
        zf = zipfile.ZipFile(path)
    except zipfile.BadZipFile as e:
        raise ParseError("PARSE_FAILED", "EPUB ファイルが壊れています") from e
    with zf:
        infos = zf.infolist()
        if len(infos) > limits.max_entries:
            raise ParseError("EPUB_UNSAFE", "EPUB の中身に問題があるため読み込めません（ファイル数が多すぎます）")
        if sum(i.file_size for i in infos) > limits.max_bytes:
            raise ParseError("EPUB_UNSAFE", "EPUB の中身に問題があるため読み込めません（展開後のサイズが大きすぎます）")
        for i in infos:
            name = i.filename.replace("\\", "/")
            if name.startswith("/") or ".." in name.split("/"):
                raise ParseError("EPUB_UNSAFE", "EPUB の中身に問題があるため読み込めません（不正なパス）")
        names = {i.filename for i in infos}
        if "META-INF/rights.xml" in names:
            raise ParseError("EPUB_DRM", "DRM で保護された EPUB には対応していません")
        if "META-INF/encryption.xml" in names:
            xml = zf.read("META-INF/encryption.xml").decode("utf-8", "replace")
            uris = re.findall(r'CipherReference[^>]*URI="([^"]+)"', xml)
            # フォントの難読化（Adobe・IDPF）だけなら読める。それ以外の暗号化は DRM とみなす
            if any(not unquote(u).lower().endswith(_FONT_EXT) for u in uris):
                raise ParseError("EPUB_DRM", "DRM で保護された EPUB には対応していません")


def _toc_titles(book) -> dict[str, str]:
    """目次の項目（href → 題名）。同じファイルに複数あるときは最初のもの。"""
    out: dict[str, str] = {}

    def walk(items):
        for it in items:
            if isinstance(it, tuple):  # (Section, [子])
                sec, children = it
                href = getattr(sec, "href", None)
                if href and sec.title:
                    out.setdefault(href.split("#")[0], sec.title.strip())
                walk(children)
            elif hasattr(it, "href"):
                if it.title:
                    out.setdefault(it.href.split("#")[0], it.title.strip())
            elif isinstance(it, list):
                walk(it)

    walk(book.toc)
    return out


def _is_footnote(tag) -> bool:
    types = set((tag.get("epub:type") or "").split()) | {tag.get("role") or ""}
    return bool(types & _FOOTNOTE_TYPES)


def _callout_number(img, src: str) -> str | None:
    """コードの注釈番号の画像（<a class="co"><img src="…/3.png"/></a>）なら、その番号。

    技術書の EPUB でよく使われる形。[図] にすると、コードと説明の対応が分からなくなる。
    """
    link = img.find_parent("a")
    m = re.search(r"(?:^|/)(\d{1,2})\.\w+$", src)
    return m[1] if m and link is not None and "co" in (link.get("class") or []) else None


def xhtml_to_markdown(html: bytes | str, figure: Callable[[str], int | None] | None = None) -> tuple[str, list[str]]:
    """XHTML を Markdown にする。戻り値は（本文の Markdown, 脚注の Markdown のリスト）。

    figure は画像の参照先（src）を保存して図の番号を返す関数。番号は目印として [図] の後ろに付ける。
    """
    soup = BeautifulSoup(html, "lxml")
    body = soup.body or soup
    for t in body.find_all(["script", "style", "noscript"]):
        t.decompose()
    for t in body.find_all(["rt", "rp"]):
        t.decompose()
    for img in body.find_all(["img", "image"]):
        alt = (img.get("alt") or img.get("title") or "").strip()
        src = img.get("src") or img.get("xlink:href") or img.get("href") or ""
        if not alt and (number := _callout_number(img, src)):
            img.replace_with(soup.new_string(f"({number})"))
            continue
        n = figure(src) if figure and src else None
        mark = token(n) if n is not None else ""
        img.replace_with(soup.new_string((f"[図: {alt}]" if alt else "[図]") + mark))
    for svg in body.find_all("svg"):
        if not svg.get_text(strip=True):
            svg.replace_with(soup.new_string("[図]"))

    notes: list[str] = []
    for tag in body.find_all(_is_footnote):
        text = markdownify(str(tag), heading_style="ATX", bullets="-", strip=["a"]).strip()
        if text:
            notes.append(text)
        tag.decompose()

    md = markdownify(str(body), heading_style="ATX", bullets="-", strip=["a"])
    md = re.sub(r"\n{3,}", "\n\n", md).strip()
    return md, notes


ICON_SIZE = 32  # 縦も横もこのピクセル数以下の画像は、飾りのアイコンとみなして図にしない


def _figure_saver(book, store: FigureStore) -> Callable[[str, str], int | None]:
    """EPUB の中の画像を保存する関数を作る。同じ画像は1回だけ保存する。"""
    images = {posixpath.normpath(it.get_name()): it for it in book.get_items()}
    saved: dict[str, int | None] = {}

    def save(base: str, src: str) -> int | None:
        parts = urlsplit(src)
        if parts.scheme or parts.netloc or not parts.path:  # 外部の画像は読みに行かない
            return None
        name = posixpath.normpath(posixpath.join(posixpath.dirname(base), unquote(parts.path)))
        if name not in saved:
            item = images.get(name)
            data = item.get_content() if item is not None else b""
            size = image_size(data, image_type(data) or "")
            small = size is not None and max(size) <= ICON_SIZE
            saved[name] = store.add(data) if data and not small else None
        return saved[name]

    return save


class EpubParser:
    formats = ("epub",)

    def __init__(self, limits: EpubLimits | None = None):
        self.limits = limits or EpubLimits()

    def parse(self, path: Path, doc_id: str, filename: str, options: ParseOptions) -> Document:
        check_zip(path, self.limits)
        from ebooklib import ITEM_DOCUMENT, epub

        try:
            book = epub.read_epub(str(path), {"ignore_ncx": False})
        except Exception as e:
            raise ParseError("PARSE_FAILED", f"EPUB を読み込めませんでした：{e}") from e

        titles = _toc_titles(book)
        store = FigureStore(options.figures_dir) if options.figures_dir else None
        save = _figure_saver(book, store) if store else None
        sections: list[Section] = []

        def add_block(sec: Section, top: TopBlock, sep: str, file: str) -> Block:
            top.text, figures, _ = take_tokens(top.text)
            b = make_block(sec, top, sep, file=file)
            if store:
                store.attach(b.attrs, figures)
            return b

        for idref, *_ in book.spine:
            item = book.get_item_with_id(idref)
            if item is None or item.get_type() != ITEM_DOCUMENT:
                continue
            base = item.get_name()
            md, notes = xhtml_to_markdown(
                item.get_content(), (lambda src, base=base: save(base, src)) if save else None)
            if not md and not notes:
                continue
            sec = Section(index=len(sections))
            href = posixpath.normpath(item.get_name())
            sec.title = titles.get(item.get_name()) or titles.get(href)
            blocks = markdown_blocks(md) if md else []
            for mb in blocks:
                add_block(sec, mb.top, mb.sep_after, item.get_name())
            for n in notes:
                for mb in markdown_blocks(n):
                    b = add_block(sec, mb.top, "\n\n", item.get_name())
                    if b.type in ("paragraph", "list"):
                        b.type = "footnote"
            for b in sec.blocks:
                if b.source_md.strip() in ("[図]",) or b.source_md.startswith("[図") and b.source_md.endswith("]") and len(b.source_md) < 200:
                    b.type = "figure"
                    b.translatable = b.source_md.strip() != "[図]"
            if not sec.blocks:
                continue
            if sec.title is None:
                h = next((b for b in sec.blocks if b.type == "heading"), None)
                sec.title = heading_text(h.source_md) if h else None
            sec.blocks[-1].sep_after = "\n\n"
            sections.append(sec)

        if not sections:
            raise ParseError("PARSE_FAILED", "EPUB から本文を取り出せませんでした")
        sections[-1].blocks[-1].sep_after = "\n"

        meta_title = book.get_metadata("DC", "title")
        author = book.get_metadata("DC", "creator")
        title = (meta_title[0][0] if meta_title else "") or title_from_filename(filename)
        return Document(
            id=doc_id, title=title.strip(), source_format="epub", source_filename=filename,
            meta={"author": author[0][0] if author else None, "chapters": len(sections)},
            sections=sections,
        )
