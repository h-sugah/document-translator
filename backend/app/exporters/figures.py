"""HTML に図を埋め込む（基本設計書 5.15）。

Markdown のうちは図の場所に目印の段落だけを置き、HTML にして無害化したあとで、目印を <img>（data: URI）に置き換える。
文書の中の <img> は今までどおり無害化で消えるので、出てくる画像は、このツールが保存したものだけになる。
"""
from __future__ import annotations

import base64
import html as htmllib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

from app.exporters.markdown import HasText
from app.figures import figure_path, is_figure_only, media_type, token
from app.models.document import Document

_PLACE = re.compile(r"(?:<p>)?\s*((?:" + token(0).replace("0", r"\d+") + r"\s*)+)(?:</p>)?")
_NUMBER = re.compile(r"\d+")
_ALT = re.compile(r"\[図[:：]\s*([^\[\]]*)\]")


@dataclass
class _Text:
    text: str
    status: str = "done"


class EmbeddedFigures:
    def __init__(self, directory: Path):
        self.dir = directory
        self._figures: list[tuple[Path, dict, str]] = []

    def _marks(self, figures: list[dict], alt: str) -> str:
        """読み出せる図の目印。ファイルがないものは含めない。"""
        out = ""
        for f in figures:
            if (path := figure_path(self.dir, str(f.get("name", "")))) is not None:
                out += token(len(self._figures))
                self._figures.append((path, f, alt))
        return out

    def place(self, doc: Document, trs: Mapping[str, HasText]) -> tuple[Document, dict[str, HasText]]:
        """図のあるブロックに目印を入れた文書と訳文を返す（元の文書と訳文は変えない）。"""
        trs = dict(trs)
        sections = []
        for s in doc.sections:
            blocks = []
            shown = False  # 直前の図を画像で出すか（図の中の文字は、その図のすぐ後ろに続く）
            for b in s.blocks:
                if b.attrs.get("in_figure"):
                    if not shown:
                        blocks.append(b)
                    continue
                figures = b.attrs.get("figures") or []
                tr = trs.get(b.id)
                text = tr.text if tr is not None and tr.text.strip() and tr.status != "error" else None
                alt = " ".join(_ALT.findall(text or b.source_md)).strip() if figures else ""
                marks = self._marks(figures, alt)
                shown = bool(marks)
                if not marks:
                    blocks.append(b)
                elif is_figure_only(b.source_md):  # 図だけのブロック：対訳でも画像を1回だけ出す
                    blocks.append(b.model_copy(update={"source_md": marks, "translatable": False}))
                    trs.pop(b.id, None)
                elif text is not None and b.translatable:  # 文の中の図：文の後ろに出す（対訳では訳文の側だけ）
                    trs[b.id] = _Text(f"{text}\n\n{marks}", tr.status)
                    blocks.append(b)
                else:
                    blocks.append(b.model_copy(update={"source_md": f"{b.source_md}\n\n{marks}"}))
            sections.append(s.model_copy(update={"blocks": blocks}))
        return doc.model_copy(update={"sections": sections}), trs

    def _img(self, n: int) -> str:
        path, f, alt = self._figures[n]
        try:
            data = base64.b64encode(path.read_bytes()).decode("ascii")
        except OSError:
            return "[図]"
        size = "".join(f' {k}="{int(f[k])}"' for k in ("width", "height") if f.get(k))
        a = htmllib.escape(alt, quote=True)
        return f'<img src="data:{media_type(path.name)};base64,{data}" alt="{a or "図"}"{size}>'

    def embed(self, html: str) -> str:
        def repl(m: re.Match) -> str:
            return '<div class="figures">' + "".join(self._img(int(n)) for n in _NUMBER.findall(m.group(1))) + "</div>"

        return _PLACE.sub(repl, html) if self._figures else html
