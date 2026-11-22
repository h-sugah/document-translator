"""Markdown の構文解析を1か所にまとめる。パーサーと訳文の検証で同じ解析器を使うため。"""
from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache

from markdown_it import MarkdownIt
from mdit_py_plugins.dollarmath import dollarmath_plugin
from mdit_py_plugins.footnote import footnote_plugin
from mdit_py_plugins.front_matter import front_matter_plugin

_TOKEN_TYPE = {
    "heading_open": "heading",
    "paragraph_open": "paragraph",
    "bullet_list_open": "list",
    "ordered_list_open": "list",
    "table_open": "table",
    "blockquote_open": "quote",
    "fence": "code",
    "code_block": "code",
    "math_block": "math",
    "math_block_label": "math",
    "html_block": "html",
    "front_matter": "front_matter",
    "hr": "rule",
}

_FOOTNOTE_DEF = re.compile(r"^\[\^[^\]]+\]:")
_LINK_DEF = re.compile(r"^ {0,3}\[[^\]]+\]:\s*\S")


@lru_cache(maxsize=1)
def parser() -> MarkdownIt:
    return (
        MarkdownIt("commonmark")
        .enable("table")
        .use(front_matter_plugin)
        .use(dollarmath_plugin)
        .use(footnote_plugin)
    )


@dataclass
class TopBlock:
    type: str
    start: int  # 行番号（0 始まり）
    end: int  # 行番号（この行は含まない）
    text: str
    level: int | None = None  # 見出しのレベル


def split_top_level(src: str) -> list[TopBlock]:
    """最上位のブロックに分け、それぞれの元の文字列を行単位で切り出す。

    markdown-it がトークンにしない行（参照リンクの定義、脚注の定義など）も、
    取りこぼさずにブロックとして返す。
    """
    lines = src.splitlines(keepends=True)
    tokens = parser().parse(src)
    spans: list[tuple[int, int, str, int | None]] = []
    for t in tokens:
        if t.level != 0 or t.nesting not in (0, 1) or t.map is None:
            continue
        kind = _TOKEN_TYPE.get(t.type)
        if kind is None:
            continue
        level = int(t.tag[1]) if t.type == "heading_open" else None
        spans.append((t.map[0], t.map[1], kind, level))
    spans.sort()

    blocks: list[TopBlock] = []

    def add_uncovered(a: int, b: int) -> None:
        """a〜b 行のうち、トークンにならなかった空行以外の行をまとめる。"""
        i = a
        while i < b:
            if not lines[i].strip():
                i += 1
                continue
            j = i
            while j < b and lines[j].strip():
                j += 1
            first = lines[i]
            if _FOOTNOTE_DEF.match(first):
                kind = "footnote"
            elif _LINK_DEF.match(first):
                kind = "raw"
            else:
                kind = "raw"
            blocks.append(TopBlock(kind, i, j, "".join(lines[i:j])))
            i = j

    cursor = 0
    for start, end, kind, level in spans:
        if start < cursor:  # 入れ子（念のため）
            continue
        add_uncovered(cursor, start)
        # 末尾の空行はブロックに含めない
        e = end
        while e > start and not lines[e - 1].strip():
            e -= 1
        blocks.append(TopBlock(kind, start, e, "".join(lines[start:e]), level))
        cursor = end
    add_uncovered(cursor, len(lines))
    for b in blocks:
        b.text = b.text.rstrip("\r\n")
    return blocks


def block_types(src: str) -> list[str]:
    return [b.type for b in split_top_level(src)]
