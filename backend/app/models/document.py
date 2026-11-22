"""内部形式（基本設計書 4.1）。すべての入力形式を Markdown のブロックの並びに変換して持つ。"""
from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field

BlockType = Literal[
    "heading", "paragraph", "list", "table", "quote", "code", "math", "html",
    "front_matter", "figure", "caption", "footnote", "reference", "rule", "raw",
]

# 初期状態で翻訳しない種類
NON_TRANSLATABLE: frozenset[str] = frozenset(
    {"code", "math", "html", "front_matter", "reference", "rule", "raw"}
)

SourceFormat = Literal["md", "txt", "pdf", "epub"]


class Block(BaseModel):
    id: str
    type: BlockType
    source_md: str
    translatable: bool
    sep_after: str = "\n\n"
    attrs: dict = Field(default_factory=dict)


class Section(BaseModel):
    index: int
    title: str | None = None
    blocks: list[Block] = Field(default_factory=list)


class Document(BaseModel):
    id: str
    title: str
    source_format: SourceFormat
    source_filename: str
    meta: dict = Field(default_factory=dict)
    sections: list[Section] = Field(default_factory=list)

    def iter_blocks(self):
        for s in self.sections:
            for b in s.blocks:
                yield s, b

    @property
    def block_count(self) -> int:
        return sum(len(s.blocks) for s in self.sections)


_KANA = re.compile(r"[぀-ゟ゠-ヿ]")
_LETTER = re.compile(r"[^\W\d_]", re.UNICODE)


def is_japanese(text: str) -> bool:
    """ひらがな・カタカナが一定の割合を超えれば、すでに日本語の文とみなす。"""
    letters = len(_LETTER.findall(text))
    kana = len(_KANA.findall(text))
    return kana >= 3 and kana >= 0.15 * max(letters, 1)


def has_letters(text: str) -> bool:
    return bool(_LETTER.search(text))


def default_translatable(block_type: str, text: str) -> bool:
    if block_type in NON_TRANSLATABLE:
        return False
    if not has_letters(text):
        return False
    # URL・数式・HTML タグなど、訳さない部分を除くと文字が残らないブロック（URL だけのリストなど）は送らない
    from app.translation.masking import mask

    if not has_letters(re.sub(r"§\d+§|\[\[\d+\]\]", "", mask(text).text)):
        return False
    return not is_japanese(text)
