"""元の文書の図（画像）の保存と読み出し（基本設計書 5.15）。

- 図は、データの置き場所の figures/<文書の ID>/ に画像ファイルとして保存する
- ブロックの本文は今までどおり「[図]」「[図: 代替テキスト]」のままにし、attrs["figures"] に画像の名前と大きさを持つ。
  画像がなくても、Markdown・テキストの出力や翻訳の動きは変わらない
- 図の中から取り出した文字のブロックには attrs["in_figure"] を付ける。画像を出すところ（画面・HTML）では重複するため省く
"""
from __future__ import annotations

import re
import shutil
import struct
from pathlib import Path

# パーサーが Markdown の中に置く目印。文書には現れない文字（Unicode の非文字）を使い、ブロックに分けたあとで取り除く
_OPEN, _CLOSE, _LINE = "\ufdd0", "\ufdd1", "\ufdd2"
_TOKEN = re.compile(f"{_OPEN}(\\d+){_CLOSE}")
_NAME = re.compile(r"^f\d{4,}\.(png|jpg|gif|webp|svg)$")
_ONLY_FIGURES = re.compile(r"^\s*(\[図(?:[:：][^\[\]]*)?\]\s*)+$")
MEDIA_TYPES = {"png": "image/png", "jpg": "image/jpeg", "gif": "image/gif", "webp": "image/webp",
               "svg": "image/svg+xml"}
MAX_TOTAL_BYTES = 500 * 1024 * 1024  # 1つの文書の図の合計。超えた分は「[図]」の印だけにする


def token(n: int) -> str:
    return f"{_OPEN}{n}{_CLOSE}"


def mark_figure_text(text: str) -> str:
    """図の中の文字に目印を付ける。行頭に置くので、箇条書きや見出しにならず、1つの段落にまとまる。"""
    return "\n".join(_LINE + ln.strip() for ln in text.split("\n") if ln.strip())


def take_tokens(text: str) -> tuple[str, list[int], bool]:
    """目印を取り除き、（本文, 図の番号, 図の中の文字か）を返す。"""
    found = [int(m.group(1)) for m in _TOKEN.finditer(text)]
    return _TOKEN.sub("", text).replace(_LINE, ""), found, _LINE in text


def is_figure_only(text: str) -> bool:
    return bool(_ONLY_FIGURES.match(text))


def image_type(data: bytes) -> str | None:
    """先頭のバイトで画像の形式を決める（拡張子や EPUB の申告は信用しない）。"""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    if re.match(rb"\s*(<\?xml|<!--|<!DOCTYPE svg|<svg)", data[:200].removeprefix(b"\xef\xbb\xbf")) and b"<svg" in data[:4096]:
        return "svg"
    return None


def image_size(data: bytes, ext: str) -> tuple[int, int] | None:
    """画像の幅と高さを先頭の情報から読む（画像を展開しない）。分からなければ None。"""
    try:
        if ext == "png":
            return struct.unpack(">II", data[16:24])
        if ext == "gif":
            return struct.unpack("<HH", data[6:10])
        if ext == "jpg":
            i = 2
            while data[i] == 0xFF:
                marker = data[i + 1]
                if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):  # SOF
                    h, w = struct.unpack(">HH", data[i + 5 : i + 9])
                    return w, h
                i += 1 if marker == 0xFF else 2 + struct.unpack(">H", data[i + 2 : i + 4])[0]
    except (struct.error, IndexError):
        pass
    return None


class FigureStore:
    """1つの文書の図を保存する。items の番号を目印（token）に使う。"""

    def __init__(self, directory: Path):
        self.dir = directory
        self.items: list[dict] = []
        self._total = 0

    def add(self, data: bytes, width: int | None = None, height: int | None = None) -> int | None:
        """画像を保存して番号を返す。画像でないものと、合計の上限を超えるものは保存しない。"""
        ext = image_type(data)
        if ext is None or self._total + len(data) > MAX_TOTAL_BYTES:
            return None
        if width is None:
            width, height = image_size(data, ext) or (None, None)
        self.dir.mkdir(parents=True, exist_ok=True)
        n = len(self.items)
        name = f"f{n + 1:04d}.{ext}"
        (self.dir / name).write_bytes(data)
        self._total += len(data)
        item: dict = {"name": name}
        if width and height:
            item |= {"width": width, "height": height}
        self.items.append(item)
        return n

    def attach(self, attrs: dict, numbers: list[int]) -> None:
        if numbers:
            attrs["figures"] = [self.items[n] for n in numbers]


def figures_dir(data_dir: Path, doc_id: str) -> Path:
    return data_dir / "figures" / doc_id


def figure_path(directory: Path, name: str) -> Path | None:
    """保存した図のファイル。名前の形が違うもの（ほかのフォルダーを指すものなど）は受け付けない。"""
    if not _NAME.match(name):
        return None
    path = directory / name
    return path if path.is_file() else None


def media_type(name: str) -> str:
    return MEDIA_TYPES[name.rsplit(".", 1)[1]]


def delete_figures(data_dir: Path, doc_id: str) -> None:
    shutil.rmtree(figures_dir(data_dir, doc_id), ignore_errors=True)
