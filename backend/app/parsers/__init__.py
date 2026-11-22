"""入力形式ごとのパーサー（基本設計書 5.2）。"""
from __future__ import annotations

from pathlib import Path

from app.models.document import Document, SourceFormat
from app.parsers.base import ParseError, ParseOptions
from app.parsers.epub import EpubLimits, EpubParser
from app.parsers.markdown import MarkdownParser
from app.parsers.pdf import PdfParser
from app.parsers.text import TextParser

_PARSERS = {"md": MarkdownParser(), "txt": TextParser(), "pdf": PdfParser(), "epub": EpubParser()}

_EXT = {".md": "md", ".markdown": "md", ".txt": "txt", ".pdf": "pdf", ".epub": "epub"}


def detect_format(filename: str, head: bytes) -> SourceFormat:
    """拡張子とファイルの先頭のバイトで形式を決める。"""
    fmt = _EXT.get(Path(filename).suffix.lower())
    if fmt is None:
        raise ParseError("UNSUPPORTED_FORMAT", "この形式のファイルには対応していません（PDF／Markdown／EPUB／TXT）")
    if fmt == "pdf" and not head.startswith(b"%PDF"):
        raise ParseError("PARSE_FAILED", "PDF ファイルではないようです")
    if fmt == "epub" and not (head.startswith(b"PK") and b"application/epub+zip" in head[:100]):
        raise ParseError("PARSE_FAILED", "EPUB ファイルではないようです")
    return fmt  # type: ignore[return-value]


def parse_file(
    path: Path, doc_id: str, filename: str, options: ParseOptions | None = None
) -> Document:
    head = path.open("rb").read(128)
    fmt = detect_format(filename, head)
    options = options or ParseOptions()
    parser = _PARSERS[fmt]
    if fmt == "epub":
        parser = EpubParser(EpubLimits(options.epub_max_entries, options.epub_max_uncompressed_mb))
    return parser.parse(path, doc_id, filename, options)


def parse_text(text: str, doc_id: str, title: str = "貼り付けたテキスト") -> Document:
    """画面に貼り付けたテキスト。Markdown として解析する（普通の文章もそのまま扱える）。"""
    doc = MarkdownParser().parse_string(text, doc_id, "pasted.txt", "txt")
    if doc.title == "pasted":  # H1 がなければ、渡された題名を使う
        doc.title = title
    doc.source_filename = "貼り付けたテキスト"
    return doc


__all__ = ["ParseError", "ParseOptions", "detect_format", "parse_file", "parse_text"]
