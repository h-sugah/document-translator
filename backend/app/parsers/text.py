"""プレーンテキストのパーサー（基本設計書 5.2）。段落に分け、固定幅の折り返しはつなげる。"""
from __future__ import annotations

import re
from pathlib import Path

from app.models.document import Block, Document, Section, default_translatable
from app.parsers.base import ParseOptions, read_text, title_from_filename

_SENTENCE_END = re.compile(r"[.!?。！？:：\"”’')\]」』）]\s*$")


def split_paragraphs(text: str) -> list[str]:
    lines = text.split("\n")
    non_empty = [ln for ln in lines if ln.strip()]
    blank_ratio = (len(lines) - len(non_empty)) / max(len(lines), 1)

    paras: list[list[str]] = [[]]
    if blank_ratio >= 0.05 or len(non_empty) < 5:
        # 空行で区切られている文書
        for ln in lines:
            if ln.strip():
                paras[-1].append(ln.strip())
            elif paras[-1]:
                paras.append([])
    else:
        # 空行がほとんどない文書：文の終わりで終わる行の後で区切る
        for ln in lines:
            if not ln.strip():
                if paras[-1]:
                    paras.append([])
                continue
            paras[-1].append(ln.strip())
            if _SENTENCE_END.search(ln):
                paras.append([])
    return [_join_lines(p) for p in paras if p]


def _join_lines(lines: list[str]) -> str:
    """折り返された行を1行につなげる。英語は空白で、日本語などはそのままつなぐ。"""
    out = lines[0]
    for ln in lines[1:]:
        if out.endswith("-") and len(out) > 1 and out[-2].isalpha() and ln[:1].islower():
            out = out[:-1] + ln  # ハイフンで分かれた単語
        elif out[-1:].isascii() or ln[:1].isascii():
            out += " " + ln
        else:
            out += ln
    return out


class TextParser:
    formats = ("txt",)

    def parse(self, path: Path, doc_id: str, filename: str, options: ParseOptions) -> Document:
        return self.parse_string(read_text(path), doc_id, filename)

    def parse_string(self, text: str, doc_id: str, filename: str) -> Document:
        sec = Section(index=0)
        for i, p in enumerate(split_paragraphs(text)):
            sec.blocks.append(
                Block(
                    id=f"s0-b{i:04d}",
                    type="paragraph",
                    source_md=p,
                    translatable=default_translatable("paragraph", p),
                )
            )
        if sec.blocks:
            sec.blocks[-1].sep_after = "\n"
        return Document(
            id=doc_id,
            title=title_from_filename(filename),
            source_format="txt",
            source_filename=filename,
            sections=[sec],
        )
