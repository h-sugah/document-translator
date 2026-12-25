"""ダウンロードするファイルを作る（形式・対訳・章ごとの ZIP をまとめて扱う）。"""
from __future__ import annotations

import io
import re
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Mapping

from app.exporters.bilingual import export_bilingual_html, export_bilingual_markdown
from app.exporters.figures import EmbeddedFigures
from app.exporters.html import export_html
from app.exporters.markdown import HasText, export_markdown
from app.exporters.text import markdown_to_text
from app.models.document import Document

Format = Literal["md", "txt", "html"]
MEDIA = {"md": "text/markdown", "txt": "text/plain", "html": "text/html", "zip": "application/zip"}
_UNSAFE = re.compile(r'[\\/:*?"<>|\x00-\x1f]+')


@dataclass
class ExportFile:
    filename: str
    media_type: str
    body: bytes


def safe_name(name: str, limit: int = 60) -> str:
    name = _UNSAFE.sub("_", name).strip(" ._")
    return name[:limit].rstrip(" ._") or "document"


def render(doc: Document, trs: Mapping[str, HasText], fmt: Format, bilingual: bool, title: str,
           newline: str = "\n", figures_dir: Path | None = None) -> str:
    if fmt == "html":
        embedded = EmbeddedFigures(figures_dir) if figures_dir else None
        if embedded:
            doc, trs = embedded.place(doc, trs)
        meta = "原文と訳文の対訳" if bilingual else ""
        body = export_bilingual_html(doc, trs, title, meta) if bilingual else export_html(title, export_markdown(doc, trs), meta)
        if embedded:
            body = embedded.embed(body)
    else:
        md = export_bilingual_markdown(doc, trs) if bilingual else export_markdown(doc, trs)
        body = md if fmt == "md" else markdown_to_text(md)
    return body.replace("\n", "\r\n") if newline == "\r\n" else body


def _section_doc(doc: Document, index: int) -> Document:
    sec = next(s for s in doc.sections if s.index == index)
    return doc.model_copy(update={"sections": [sec]})


def build_export(doc: Document, trs: Mapping[str, HasText], fmt: Format, bilingual: bool, split: bool,
                 stem: str, newline: str = "\n", figures_dir: Path | None = None) -> ExportFile:
    suffix = "_ja_bilingual" if bilingual else "_ja"
    if not split or len(doc.sections) < 2:
        body = render(doc, trs, fmt, bilingual, doc.title, newline, figures_dir)
        return ExportFile(f"{stem}{suffix}.{fmt}", f"{MEDIA[fmt]}; charset=utf-8", body.encode("utf-8"))

    # 章ごとに分けて ZIP にまとめる（ファイル名は「01_章の題名.md」）
    buf = io.BytesIO()
    width = max(2, len(str(len(doc.sections))))
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for n, sec in enumerate(doc.sections, 1):
            part = _section_doc(doc, sec.index)
            title = sec.title or f"{doc.title}（{n}）"
            body = render(part, trs, fmt, bilingual, title, newline, figures_dir)
            z.writestr(f"{n:0{width}d}_{safe_name(sec.title or 'section')}.{fmt}", body.encode("utf-8"))
    return ExportFile(f"{stem}{suffix}.zip", MEDIA["zip"], buf.getvalue())
