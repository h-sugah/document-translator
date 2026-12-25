"""PDF のパーサー（基本設計書 5.2）。

pymupdf4llm（レイアウト解析つき）でページごとに Markdown にし、次の後処理を行う。
- ヘッダー・フッター・ページ番号は、レイアウト解析が見分けたものを除く（設定で残すこともできる）
- 図の位置に [図] を入れ、図の説明文（Figure 1: …）は caption にする。図は画像として切り抜いて保存する（5.15）
- ページをまたぐ段落と、行末のハイフンで分かれた単語をつなげる
- 数式と判定された部分は math にする（訳さない）
- 参考文献の見出しの後は reference にする（設定で訳すこともできる）
- PDF のしおり（目次）の章で区切る。しおりがなければ、一定のページ数ごとに区切る
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import pymupdf

from app.figures import FigureStore, mark_figure_text, take_tokens, token
from app.markdown import TopBlock
from app.models.document import Document, Section
from app.parsers.base import ParseError, ParseOptions, title_from_filename
from app.parsers.markdown import heading_text, make_block, markdown_blocks
from app.parsers.pdf_figures import crop_figures

FIGURE = "[図]"
_CAPTION = re.compile(r"^(\*\*|_)?(Figure|Fig\.|Table|Tab\.|Chart|Plate|図|表)\s*[\dIVX]+", re.I)
_REFERENCES = re.compile(
    r"^(\d+(\.\d+)*\.?\s*)?(references|bibliography|works cited|literature cited|参考文献|引用文献)$", re.I
)
_SENTENCE_END = re.compile(r"[.!?:;。！？」』”\"')\]]\s*$")
_HYPHEN_BREAK = re.compile(r"([A-Za-z])-\s*\n\s*([a-z])")
_MATH_CLASSES = {"formula", "equation", "math"}
_TABLE_ROW = re.compile(r"^\s*\|.*\|\s*$")
_TABLE_RULE = re.compile(r"^\s*\|[\s:|-]+\|\s*$")
_BR = re.compile(r"<br\s*/?>", re.I)
_LIST_START = re.compile(r"^\s*(?:[•▪◦●○■□‣–\-*+]\s|\d+(?:\.\d+)*[.)]?\s|\(?[a-z0-9]\)\s)")
_CELL_END = re.compile(r"[.:;!?。！？]\**\s*$")
_WRAP_RATIO = 0.7
_WRAP_MIN = 30
# pymupdf4llm は図の中の文字（数式を含む）を、このコメントで囲んで出力する
_PICTURE_TEXT = re.compile(r"<!--\s*Start of picture text\s*-->(.*?)<!--\s*End of picture text\s*-->", re.S)
_MATHY = re.compile(r"[=∑∫√≤≥≈∈∀∃±×÷∂∇]|\b(softmax|log|exp|sin|cos|max|min)\b")
# 参考文献の項目らしい書き出し（[12] 著者…、- [12] 著者…）
_REF_ITEM = re.compile(r"^(?:[-*+]\s+)?\[\d{1,3}\]\s+\S")
_SECTION_NUMBER = re.compile(r"^\s*(?:\d+(?:\.\d+)*|[IVX]+|[A-Z])\.?\s+")


@dataclass
class PageBlock:
    page: int
    top: TopBlock
    kind: str  # 種類（TopBlock.type を上書きする場合がある）
    figures: list[int] = field(default_factory=list)  # 図の番号（FigureStore.items）
    in_figure: bool = False  # 画像として保存した図の中の文字


def _check_text(doc: pymupdf.Document) -> None:
    pages = len(doc)
    with_text = sum(1 for p in doc if len(p.get_text("text").strip()) > 20)
    if pages == 0 or with_text == 0 or with_text / pages < 0.2:
        raise ParseError("PDF_NO_TEXT", "この PDF からは文字を取り出せません（画像だけの PDF の可能性があります）")


def _squash(s: str) -> str:
    """比べるために、空白・改行・HTML のタグやコメントを除く。"""
    s = re.sub(r"<!--.*?-->|<[^>]+>", "", s, flags=re.S)
    return re.sub(r"\s+", "", s)


def _join_cell(cell: str) -> str:
    """表のセルの中の <br> のうち、セルの幅で折り返しただけのものを空白に戻す。

    pymupdf4llm は、セルの中の改行をすべて <br> にする。多くはセルの幅による折り返しで、訳すときに
    目印が増え、モデルが落としやすい（mask_lost）。次の場合だけ <br> を残す：次の行が箇条書きや番号で
    始まる、前の行が文の終わりで終わる、前の行が短い（見出しと説明の区切りなど）。
    """
    if not _BR.search(cell):
        return cell
    segs = [x.strip() for x in _BR.split(cell)]
    segs = [x for x in segs if x]
    if not segs:
        return ""
    width = max(len(x) for x in segs)
    out = segs[0]
    for prev, nxt in zip(segs, segs[1:]):
        keep = bool(_LIST_START.match(nxt)) or bool(_CELL_END.search(prev))
        if not keep:
            soft = nxt[:1].islower() or nxt[:1] == "(" or (width >= _WRAP_MIN and len(prev) >= width * _WRAP_RATIO)
            keep = not soft
        if keep:
            out += "<br>" + nxt
        elif prev.endswith("-") and prev[-2:-1].isalpha():
            out += nxt
        else:
            out += " " + nxt
    return out


def _join_table_wraps(text: str) -> str:
    lines = text.split("\n")
    for i, ln in enumerate(lines):
        if _TABLE_ROW.match(ln) and not _TABLE_RULE.match(ln) and _BR.search(ln):
            cells = re.split(r"(?<!\\)\|", ln)
            lines[i] = "|".join(cells[:1] + [_join_cell(c) for c in cells[1:-1]] + cells[-1:])
    return "\n".join(lines)


def _page_markdown(chunk: dict, saved: dict[int, int] | None = None) -> tuple[str, dict[str, str]]:
    """図の位置に [図] を入れたページの Markdown と、訳さない文字列（squash 済み → math / figure）を返す。

    saved は画像として保存した図（page_boxes の中の順番 → 図の番号）。[図] の後ろに番号の目印を付け、
    図の中の文字にも目印を付ける（ブロックに分けたあとで take_tokens() で取り除く）。
    """
    saved = saved or {}
    text: str = chunk.get("text", "")
    keep: dict[str, str] = {}
    inserts: dict[int, str] = {}  # 位置 → 図の番号の目印（同じ位置の図は1つの [図] にまとめる）
    ends: dict[int, int] = {}  # 画像として保存した図の範囲（始まり → 終わり）
    for i, box in enumerate(chunk.get("page_boxes") or []):
        cls = box.get("class", "")
        a, b = box.get("pos", (0, 0))
        if cls == "picture":
            inserts[a] = inserts.get(a, "") + (token(saved[i]) if i in saved else "")
            if i in saved:
                ends[a] = max(ends.get(a, a), b)
        elif cls in _MATH_CLASSES and b > a and (s := _squash(text[a:b])):
            keep[s] = "math"

    def saved_text(m: re.Match) -> str:
        return f"\n\n{mark_figure_text(m.group(1).replace('<br>', chr(10)))}\n\n"

    limit = len(text)
    for pos in sorted(inserts, reverse=True):
        end = min(ends.get(pos, pos), limit)  # 次の図の位置は越えない
        limit = pos
        inside = _PICTURE_TEXT.sub(saved_text, text[pos:end])
        text = text[:pos] + f"\n\n{FIGURE}{inserts[pos]}\n\n" + inside + text[end:]

    # 図の中の文字：数式らしければ math、それ以外（図のラベルなど）は figure として、訳さずに残す
    def picture_text(m: re.Match) -> str:
        inner = m.group(1).replace("<br>", "\n").strip()
        if inner and (s := _squash(inner)):
            keep[s] = "math" if _MATHY.search(inner) else "figure"
        return f"\n\n{inner}\n\n" if inner else "\n\n"

    text = _PICTURE_TEXT.sub(picture_text, text)
    # pymupdf4llm は行末に空白を付けるので取り除く
    text = "\n".join(ln.rstrip() for ln in text.split("\n"))
    return _join_table_wraps(text), keep


def _classify(top: TopBlock, keep: dict[str, str]) -> str:
    t = top.text.strip()
    if t == FIGURE:
        return "figure"
    if top.type in ("paragraph", "heading"):
        s = _squash(t)
        if s and s in keep:
            return keep[s]
        for k, kind in keep.items():  # ブロックの大部分が数式・図の文字なら
            if len(k) > 8 and k in s and len(k) > len(s) * 0.6:
                return kind
    if top.type == "paragraph" and _CAPTION.match(t):
        return "caption"
    return top.type


def _join_hyphens(text: str) -> str:
    return _HYPHEN_BREAK.sub(r"\1\2", text)


def _merge_across_pages(blocks: list[PageBlock]) -> list[PageBlock]:
    """ページの最後の段落が文の途中で終わり、次のページの最初の段落が小文字で始まるときはつなげる。"""
    out: list[PageBlock] = []
    for pb in blocks:
        prev = out[-1] if out else None
        if (
            prev is not None
            and prev.page != pb.page
            and prev.kind == "paragraph"
            and pb.kind == "paragraph"
            and not _SENTENCE_END.search(prev.top.text)
            and (pb.top.text[:1].islower() or prev.top.text.rstrip().endswith("-"))
        ):
            left = prev.top.text.rstrip()
            joined = left[:-1] + pb.top.text.lstrip() if left.endswith("-") else left + " " + pb.top.text.lstrip()
            prev.top = TopBlock("paragraph", prev.top.start, prev.top.end, joined)
            prev.figures += pb.figures
            continue
        out.append(pb)
    return out


def _is_ref_item(pb: PageBlock) -> bool:
    if pb.kind not in ("paragraph", "list"):
        return False
    lines = [ln for ln in pb.top.text.split("\n") if ln.strip() and not ln.startswith(" ")]
    hits = sum(1 for ln in lines if _REF_ITEM.match(ln))
    return bool(lines) and hits >= max(1, len(lines) * 0.6)


def _mark_references(blocks: list[PageBlock]) -> None:
    """参考文献の見出しの後の項目と、[12] のような番号で始まる項目の並びを reference にする。"""
    level: int | None = None
    for pb in blocks:
        name = heading_text(pb.top.text) if pb.kind in ("heading", "paragraph") else ""
        if _REFERENCES.match(name.strip()):  # 「**References**」だけの段落も見出しとみなす
            level = pb.top.level or 1
            continue
        if pb.kind == "heading":
            if level is not None and (pb.top.level or 1) <= level:
                level = None
        elif level is not None and pb.kind in ("paragraph", "list"):
            pb.kind = "reference"
    # 見出しが取れなかった参考文献：番号で始まる項目が2つ以上続く部分
    i = 0
    while i < len(blocks):
        j = i
        while j < len(blocks) and _is_ref_item(blocks[j]):
            j += 1
        items = sum(len([ln for ln in b.top.text.split("\n") if _REF_ITEM.match(ln)]) for b in blocks[i:j])
        if items >= 2:
            for b in blocks[i:j]:
                b.kind = "reference"
        i = max(j, i + 1)


def _page_no(chunk: dict, i: int) -> int:
    return int((chunk.get("metadata") or {}).get("page_number") or (i + 1))


def _norm(s: str) -> str:
    """見出しとしおりを比べるための形（章番号・記号・大文字小文字を無視する）。"""
    s = _SECTION_NUMBER.sub("", s.strip("*_ "))
    return re.sub(r"[^0-9a-z぀-鿿]+", "", s.lower())


class PdfParser:
    formats = ("pdf",)

    def parse(self, path: Path, doc_id: str, filename: str, options: ParseOptions) -> Document:
        try:
            doc = pymupdf.open(path)
        except Exception as e:
            raise ParseError("PARSE_FAILED", f"PDF を開けませんでした：{e}") from e
        try:
            if doc.needs_pass:
                raise ParseError("PARSE_FAILED", "パスワードで保護された PDF には対応していません")
            _check_text(doc)
            import pymupdf4llm  # 読み込みに時間がかかるため、使うときに読み込む

            keep = not options.remove_header_footer
            chunks = pymupdf4llm.to_markdown(
                doc, page_chunks=True, header=keep, footer=keep, use_ocr=False,
                write_images=False, embed_images=False, show_progress=False,
            )
            toc = [(lvl, t, p) for lvl, t, p, *_ in doc.get_toc(simple=True) if lvl == 1 and t.strip()]
            meta = doc.metadata or {}
            page_count = len(doc)
            store = FigureStore(options.figures_dir) if options.figures_dir else None
            saved = [crop_figures(doc[_page_no(ch, i) - 1], ch, store) if store else {} for i, ch in enumerate(chunks)]
        finally:
            doc.close()

        blocks: list[PageBlock] = []
        for i, ch in enumerate(chunks):
            page_no = _page_no(ch, i)
            md, keep = _page_markdown(ch, saved[i])
            for mb in markdown_blocks(_join_hyphens(md)):
                mb.top.text, figures, in_figure = take_tokens(mb.top.text)
                if in_figure:
                    kind = "math" if _MATHY.search(mb.top.text) else "figure"
                else:
                    kind = _classify(mb.top, keep)
                blocks.append(PageBlock(page_no, mb.top, kind, figures, in_figure))
        blocks = _merge_across_pages(blocks)
        _mark_references(blocks)

        sections = self._sections(blocks, toc, options, store)
        title = (meta.get("title") or "").strip()
        if not title:
            first = next((pb for pb in blocks if pb.kind == "heading"), None)
            title = heading_text(first.top.text) if first else title_from_filename(filename)
        return Document(
            id=doc_id, title=title, source_format="pdf", source_filename=filename,
            meta={"page_count": page_count, "author": meta.get("author") or None},
            sections=sections,
        )

    def _sections(self, blocks: list[PageBlock], toc: list[tuple], options: ParseOptions,
                  store: FigureStore | None = None) -> list[Section]:
        sections: list[Section] = [Section(index=0)]
        pending = list(toc)
        start_page = blocks[0].page if blocks else 1

        def new_section(title: str | None, page: int) -> None:
            nonlocal start_page
            if sections[-1].blocks:
                sections.append(Section(index=len(sections)))
            sections[-1].title = title
            start_page = page

        for pb in blocks:
            if pending:
                is_match = pb.kind == "heading" and _norm(heading_text(pb.top.text)) == _norm(pending[0][1])
                if is_match:
                    new_section(pending.pop(0)[1], pb.page)
                elif pb.page > pending[0][2]:
                    # 見出しが見つからないまま、しおりのページを過ぎた：過ぎた項目をまとめて1つの章にする
                    title = None
                    while pending and pending[0][2] < pb.page:
                        title = pending.pop(0)[1]
                    new_section(title, pb.page)
            elif not toc and pb.page - start_page >= options.section_pages:
                new_section(None, pb.page)
            sec = sections[-1]
            b = make_block(sec, pb.top, "\n\n", page=pb.page)
            b.type = pb.kind  # type: ignore[assignment]
            if store:
                store.attach(b.attrs, pb.figures)
            if pb.in_figure:
                b.attrs["in_figure"] = True
            if pb.kind in ("figure", "math"):
                b.translatable = False
            elif pb.kind == "reference":
                b.translatable = options.translate_references
        if sections[-1].blocks:
            sections[-1].blocks[-1].sep_after = "\n"
        # しおりがない区切りの題名：最初の見出し、なければページの範囲
        for s in sections:
            if s.title is None and s.blocks:
                h = next((b for b in s.blocks if b.type == "heading"), None)
                pages = [b.attrs["page"] for b in s.blocks]
                s.title = heading_text(h.source_md) if h else f"p.{min(pages)}〜{max(pages)}"
        return [s for s in sections if s.blocks] or [Section(index=0)]
