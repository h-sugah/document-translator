"""対訳の出力（基本設計書 5.13）。

- 対訳 Markdown：ブロックごとに「原文（引用）→ 訳文」の順。訳さないブロック（コードなど）は1回だけ出す
- 対訳 HTML：ブロックごとに、左に原文・右に訳文を並べる（画面が狭いときは上下）
"""
from __future__ import annotations

from typing import Mapping

from app.exporters.html import Headings, page, render_markdown, toc_html
from app.exporters.markdown import HasText
from app.models.document import Document


def _translation(block, trs: Mapping[str, HasText]) -> str | None:
    tr = trs.get(block.id)
    if tr is None or tr.status == "error" or not tr.text.strip():
        return None
    return tr.text


def _quote(md: str) -> str:
    return "\n".join(f"> {ln}" if ln.strip() else ">" for ln in md.split("\n"))


def export_bilingual_markdown(doc: Document, trs: Mapping[str, HasText]) -> str:
    parts: list[str] = []
    for _, b in doc.iter_blocks():
        text = _translation(b, trs) if b.translatable else None
        if text is None:
            parts.append(b.source_md)
        else:
            parts.append(_quote(b.source_md))
            parts.append(text)
    return "\n\n".join(parts).rstrip("\n") + "\n"


def export_bilingual_html(doc: Document, trs: Mapping[str, HasText], title: str, meta: str = "") -> str:
    heads = Headings()
    rows: list[str] = ['<div class="cols"><span>原文</span><span>訳文</span></div>']
    for _, b in doc.iter_blocks():
        text = _translation(b, trs) if b.translatable else None
        if text is None:
            # 訳さないブロック（コード・数式・図など）と、訳文がないブロックは、横いっぱいに1回だけ出す
            rows.append(f'<div class="pair single"><div>{render_markdown(b.source_md, heads)}</div></div>')
        else:
            src = render_markdown(b.source_md)  # 目次には訳文の見出しを使う
            tgt = render_markdown(text, heads)
            rows.append(f'<div class="pair"><div class="src">{src}</div><div class="tgt">{tgt}</div></div>')
    return page(title, "\n".join(rows), toc_html(heads), wide=True, meta=meta)
