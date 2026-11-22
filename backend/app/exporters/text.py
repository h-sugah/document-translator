"""テキストの出力（基本設計書 5.13）。Markdown の記号を取り除き、文字だけを並べる。

- 見出しの前後に空行を入れる
- 箇条書きは「・」、番号付きは「1.」で始め、入れ子は空白2つずつ字下げする
- 表は列をタブで区切る
- リンクは表示テキストだけ、画像は代替テキストを [図: …] として残す
"""
from __future__ import annotations

import re

from markdown_it.token import Token

from app.markdown import parser

_TAG = re.compile(r"<[^>]+>")


def _inline(children: list[Token] | None) -> str:
    out: list[str] = []
    for t in children or []:
        if t.type in ("text", "code_inline"):
            out.append(t.content)
        elif t.type in ("softbreak", "hardbreak"):
            out.append("\n")
        elif t.type == "image":
            alt = "".join(c.content for c in t.children or []) or t.content
            out.append(f"[図: {alt}]" if alt else "[図]")
        elif t.type == "math_inline":
            out.append(t.content)
        elif t.type == "footnote_ref":
            out.append(f"[{t.meta.get('label', t.meta.get('id', 0) + 1)}]")
        elif t.type == "html_inline":
            if t.content.lower().startswith("<br"):
                out.append("\n")
    return "".join(out)


def markdown_to_text(md: str) -> str:
    tokens = parser().parse(md)
    blocks: list[str] = []  # 空行で区切るかたまり
    lists: list[list] = []  # [種類, 番号]
    marker: str | None = None
    item_lines: list[str] = []
    row: list[str] | None = None
    table: list[str] = []
    cell = False
    footnote_label: str | None = None

    def add(text: str) -> None:
        nonlocal marker
        if lists:
            indent = "  " * (len(lists) - 1)
            lines = text.split("\n")
            if marker is not None:
                item_lines.append(indent + marker + lines[0])
                pad = indent + " " * len(marker)
                item_lines.extend(pad + ln for ln in lines[1:])
                marker = None
            else:
                pad = indent + "  "
                item_lines.extend(pad + ln for ln in lines)
        else:
            blocks.append(text)

    for t in tokens:
        ty = t.type
        if ty in ("bullet_list_open", "ordered_list_open"):
            start = int(t.attrs.get("start", 1)) if ty == "ordered_list_open" else 1
            lists.append(["bullet" if ty.startswith("bullet") else "ordered", start - 1])
        elif ty in ("bullet_list_close", "ordered_list_close"):
            lists.pop()
            if not lists and item_lines:
                blocks.append("\n".join(item_lines))
                item_lines.clear()
        elif ty == "list_item_open":
            kind = lists[-1]
            kind[1] += 1
            marker = "・" if kind[0] == "bullet" else f"{kind[1]}. "
        elif ty == "tr_open":
            row = []
        elif ty == "tr_close":
            table.append("\t".join(row or []))
            row = None
        elif ty in ("th_open", "td_open"):
            cell = True
        elif ty in ("th_close", "td_close"):
            cell = False
        elif ty == "table_close":
            add("\n".join(table))
            table = []
        elif ty == "inline":
            text = _inline(t.children)
            if cell and row is not None:
                row.append(text.replace("\n", " "))
            elif footnote_label is not None:
                add(f"[{footnote_label}] {text}")
                footnote_label = None
            else:
                add(text)
        elif ty in ("fence", "code_block", "math_block"):
            add(t.content.rstrip("\n"))
        elif ty == "html_block":
            text = _TAG.sub("", t.content).strip()
            if text:
                add(text)
        elif ty == "hr":
            add("――――――――")
        elif ty == "footnote_open":
            footnote_label = str(t.meta.get("label", t.meta.get("id", 0) + 1))
        # front_matter・見出しや引用の開始と終了などは、文字としては何も出さない

    return "\n\n".join(b for b in blocks if b.strip()) + "\n"
