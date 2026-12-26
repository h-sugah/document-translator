"""PDF の図を、ページから画像として切り抜く（基本設計書 5.15）。

位置は、レイアウト解析の結果（page_boxes の class: picture）を使う。図形で描いた図も、写真も同じように扱える。
"""
from __future__ import annotations

import logging
import re

import pymupdf

from app.figures import FigureStore

log = logging.getLogger("app.figures")

DPI = 200
MAX_SIDE = 2400  # 長い辺の上限（ピクセル）
SMALL_AREA = 0.01  # ページのこの割合より小さい図は、説明文がなければ飾りのアイコンとみなす
CAPTION_GAP = 25  # 図と説明文の間（ポイント）
_TRIM_DPI = 72
_TRIM_TOLERANCE = 10
_TRIM_PAD = 4
_JPEG_FROM = 200 * 1024  # PNG がこれより大きく、JPEG で半分以下になるもの（写真）は JPEG にする
CAPTION_SHIFT = 100  # 中央の図と左寄せの短い説明文のように、横にずれていてもよい幅（ポイント）
# 「Figure 1-2. …」「Figure 3 Overview…」。「Figure 1-6 shows…」「Figures 1 and 2 are…」のような本文は含めない
_FIGURE_CAPTION = re.compile(
    r"^[\W_]*(?:(?i:figure|fig\.|chart|plate|diagram)\s*(?:\d|[A-Z]\b)(?!(?:[\w\-]|\.\w)*\s+[a-z])|図\s*[\dA-Z])")


def _touches(upper: pymupdf.Rect, lower: pymupdf.Rect) -> bool:
    """upper のすぐ下に lower があるか。"""
    return max(upper.x0, lower.x0) - min(upper.x1, lower.x1) < CAPTION_SHIFT and -2 <= lower.y0 - upper.y1 < CAPTION_GAP


def _has_caption(box: pymupdf.Rect, captions: list[pymupdf.Rect], pictures: list[pymupdf.Rect]) -> bool:
    """図のすぐ下か、すぐ上に説明文があるか。上の説明文が、さらに上の別の図のものなら数えない。"""
    return any(
        _touches(box, c) or (_touches(c, box) and not any(_touches(p, c) for p in pictures if p != box))
        for c in captions
    )


def _trim(page: pymupdf.Page, clip: pymupdf.Rect) -> pymupdf.Rect:
    """まわりの余白（左上の角と同じ色が続く部分）を切り詰める。"""
    pix = page.get_pixmap(clip=clip, dpi=_TRIM_DPI, colorspace=pymupdf.csGRAY)
    w, h, data = pix.width, pix.height, pix.samples
    if w < 8 or h < 8:
        return clip
    bg = data[0]
    same = bytes(0 if abs(v - bg) <= _TRIM_TOLERANCE else 1 for v in range(256))
    rows = [data[y * pix.stride : y * pix.stride + w].translate(same) for y in range(h)]
    used = [y for y, r in enumerate(rows) if 1 in r]
    if not used:
        return clip
    left = min(rows[y].index(1) for y in used)
    right = max(rows[y].rindex(1) for y in used) + 1
    scale = 72 / _TRIM_DPI
    x0, y0 = pix.x * scale, pix.y * scale
    box = pymupdf.Rect(x0 + left * scale, y0 + used[0] * scale, x0 + right * scale, y0 + (used[-1] + 1) * scale)
    return (box + (-_TRIM_PAD, -_TRIM_PAD, _TRIM_PAD, _TRIM_PAD)) & clip


def _encode(page: pymupdf.Page, clip: pymupdf.Rect) -> bytes:
    zoom = min(DPI / 72, MAX_SIDE / max(clip.width, clip.height))
    pix = page.get_pixmap(clip=clip, matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
    png = pix.tobytes("png")
    if len(png) > _JPEG_FROM:
        jpg = pix.tobytes("jpg", jpg_quality=88)
        if len(jpg) < len(png) / 2:
            return jpg
    return png


def crop_figures(page: pymupdf.Page, chunk: dict, store: FigureStore) -> dict[int, int]:
    """ページの図を切り抜いて保存する。戻り値は（page_boxes の中の順番 → 図の番号）。

    pymupdf4llm はページの回転を取り除いてから解析するため、解析に使ったのと同じ Document のページを渡すこと。
    """
    boxes = chunk.get("page_boxes") or []
    text: str = chunk.get("text", "")
    captions = [
        pymupdf.Rect(b["bbox"]) for b in boxes
        if b.get("class") == "caption" or (
            b.get("class") != "picture" and _FIGURE_CAPTION.match(text[slice(*b.get("pos", (0, 0)))].strip()))
    ]
    pictures = [pymupdf.Rect(b["bbox"]) for b in boxes if b.get("class") == "picture"]
    out: dict[int, int] = {}
    for i, b in enumerate(boxes):
        if b.get("class") != "picture":
            continue
        try:
            box = pymupdf.Rect(b["bbox"]) & page.rect
            if box.is_empty or box.width < 4 or box.height < 4:
                continue
            if abs(box) < abs(page.rect) * SMALL_AREA and not _has_caption(box, captions, pictures):
                continue
            clip = _trim(page, box)
            n = store.add(_encode(page, clip), round(clip.width * 96 / 72), round(clip.height * 96 / 72))
        except Exception:  # 図が1つ取れなくても、文書の取り込みは続ける
            log.exception("図を切り抜けませんでした（%d ページ）", page.number + 1)
            continue
        if n is not None:
            out[i] = n
    return out
