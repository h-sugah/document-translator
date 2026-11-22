"""Markdown の出力（基本設計書 5.13）。訳文があれば訳文、なければ原文を、元の区切りでつなぐ。"""
from __future__ import annotations

from typing import Mapping, Protocol

from app.models.document import Document


class HasText(Protocol):
    text: str
    status: str


def export_markdown(doc: Document, translations: Mapping[str, HasText], newline: str = "\n") -> str:
    parts: list[str] = []
    for _, block in doc.iter_blocks():
        tr = translations.get(block.id)
        text = tr.text if tr is not None and tr.text.strip() and tr.status != "error" else block.source_md
        parts.append(text)
        parts.append(block.sep_after)
    out = "".join(parts).rstrip("\n") + "\n"
    return out.replace("\n", newline) if newline != "\n" else out
