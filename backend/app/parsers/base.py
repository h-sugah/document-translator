from __future__ import annotations

from pathlib import Path

from charset_normalizer import from_bytes
from pydantic import BaseModel


class ParseOptions(BaseModel):
    remove_header_footer: bool = True  # PDF
    translate_references: bool = False  # PDF の参考文献
    section_pages: int = 10  # PDF
    epub_max_entries: int = 5000
    epub_max_uncompressed_mb: int = 500
    # 図（画像）を保存するフォルダー。None なら図は取り出さず、「[図]」の印だけにする（CLI など）
    figures_dir: Path | None = None


class ParseError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def read_text(path: Path) -> str:
    """文字コードを判定して文字列にする。UTF-8（BOM 付きを含む）を優先する。"""
    raw = path.read_bytes()
    for enc in ("utf-8-sig",):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            text = None
    if text is None:
        best = from_bytes(raw).best()
        if best is None:
            raise ParseError("PARSE_FAILED", "文字コードを判定できませんでした")
        text = str(best)
    return text.replace("\r\n", "\n").replace("\r", "\n")


def title_from_filename(filename: str) -> str:
    return Path(filename).stem
