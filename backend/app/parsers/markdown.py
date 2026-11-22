"""Markdown のパーサー（基本設計書 5.2）。最上位のブロックごとに、元の文字列をそのまま切り出す。

PDF・EPUB のパーサーも、いったん Markdown にしてから markdown_blocks() でブロックに分ける。
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from app.markdown import TopBlock, split_top_level
from app.models.document import Block, Document, Section, default_translatable
from app.parsers.base import ParseOptions, read_text, title_from_filename

_HEADING_TEXT = re.compile(r"^#{1,6}\s+|\s+#+\s*$")


_WRAPPED_EMPHASIS = re.compile(r"^(\*\*|__|\*|_)(.+)\1$")


def heading_text(md: str) -> str:
    """見出しの文字だけ（# と、見出し全体を囲む太字・斜体の記号を除く）。"""
    text = _HEADING_TEXT.sub("", md.splitlines()[0]).strip()
    while (m := _WRAPPED_EMPHASIS.match(text)) is not None:
        text = m.group(2).strip()
    return text


@dataclass
class MdBlock:
    top: TopBlock
    sep_after: str


def markdown_blocks(text: str) -> list[MdBlock]:
    """Markdown を最上位のブロックに分け、次のブロックとの間の改行（元の空行の数）も返す。"""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    tops = split_top_level(text)
    lines = text.splitlines(keepends=True)
    out: list[MdBlock] = []
    for i, tb in enumerate(tops):
        if i + 1 < len(tops):
            gap = tops[i + 1].start - tb.end
            blank = sum(1 for ln in lines[tb.end : tops[i + 1].start] if not ln.strip())
            sep = "\n" * (1 + blank) if gap > 0 else "\n"
        else:
            sep = "\n"
        out.append(MdBlock(tb, sep))
    return out


def make_block(sec: Section, top: TopBlock, sep: str = "\n\n", **attrs) -> Block:
    if top.level:
        attrs["level"] = top.level
    block = Block(
        id=f"s{sec.index}-b{len(sec.blocks):04d}",
        type=top.type,  # type: ignore[arg-type]
        source_md=top.text,
        translatable=default_translatable(top.type, top.text),
        sep_after=sep,
        attrs=attrs,
    )
    sec.blocks.append(block)
    return block


class MarkdownParser:
    formats = ("md",)

    def parse(self, path: Path, doc_id: str, filename: str, options: ParseOptions) -> Document:
        return self.parse_string(read_text(path), doc_id, filename, "md")

    def parse_string(self, text: str, doc_id: str, filename: str, fmt: str = "md") -> Document:
        sections: list[Section] = [Section(index=0)]
        title: str | None = None
        for mb in markdown_blocks(text):
            tb = mb.top
            if tb.type == "heading" and tb.level == 1:
                heading = heading_text(tb.text)
                title = title or heading
                # H1 ごとに章を区切る（Front Matter など訳さないものだけの前置きは、最初の章に含める）
                if any(b.translatable or b.type == "heading" for b in sections[-1].blocks):
                    sections.append(Section(index=len(sections)))
                sections[-1].title = heading
            make_block(sections[-1], tb, mb.sep_after)
        return Document(
            id=doc_id,
            title=title or title_from_filename(filename),
            source_format=fmt,  # type: ignore[arg-type]
            source_filename=filename,
            sections=[s for s in sections if s.blocks] or [Section(index=0)],
        )
