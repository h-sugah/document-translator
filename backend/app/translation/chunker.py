"""チャンクと区間への分割（基本設計書 5.4、5.5）。"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.models.document import Block, Document
from app.translation.masking import Masked, mask, mask_figure, unmask
from app.translation.tokens import TokenEstimator

# 予算（基本設計書 5.4）
SAFETY_MARGIN = 256
FIXED_TOKENS = 30
MAX_CONTEXT_TOKENS = 300
MAX_GLOSSARY_TOKENS = 300
MAX_HISTORY_TOKENS = 2000
OUTPUT_RATIO = 1.5


def max_source_tokens(n_ctx: int, chunk_tokens: int) -> int:
    """1チャンクの原文の上限 S（設定値と、コンテキスト長から計算した値の小さいほう）。"""
    room = n_ctx - SAFETY_MARGIN - FIXED_TOKENS - MAX_CONTEXT_TOKENS - MAX_GLOSSARY_TOKENS - MAX_HISTORY_TOKENS
    return max(100, min(chunk_tokens, int(room / (1 + OUTPUT_RATIO))))


@dataclass
class Piece:
    """チャンクに入る原文の1かたまり。ふつうは1ブロック。長いブロックは複数の Piece に分かれる。"""

    block_id: str
    block_type: str
    index: int  # ブロックの中で何番目か
    count: int  # ブロックがいくつに分かれたか
    masked: Masked
    tokens: int

    @property
    def text(self) -> str:
        """モデルに送る文字列（目印に置き換え済み）"""
        return self.masked.text

    @property
    def source_text(self) -> str:
        """置き換える前の原文"""
        return unmask(self.masked.text, self.masked)[0]


@dataclass
class Chunk:
    section_index: int
    pieces: list[Piece] = field(default_factory=list)

    @property
    def tokens(self) -> int:
        return sum(p.tokens for p in self.pieces)

    @property
    def text(self) -> str:
        return "\n\n".join(p.text for p in self.pieces)

    @property
    def block_ids(self) -> list[str]:
        ids: list[str] = []
        for p in self.pieces:
            if not ids or ids[-1] != p.block_id:
                ids.append(p.block_id)
        return ids


# --- 長いブロックの分割 -----------------------------------------------------------

_ABBR = {
    "mr", "mrs", "ms", "dr", "prof", "sr", "jr", "st", "vs", "etc", "e.g", "i.e", "fig", "figs",
    "eq", "eqs", "no", "vol", "pp", "al", "approx", "cf", "sec", "ch", "inc", "ltd", "co", "u.s",
}
_SENT_SPLIT = re.compile(r"(?<=[.!?。！？])[\"'”’)\]]*\s+(?=[\"'“‘(\[]?[A-Z0-9぀-鿿])")
_LIST_ITEM = re.compile(r"^( *)([-*+]|\d+[.)])(\s+|$)")


def split_sentences(text: str) -> list[str]:
    parts: list[str] = []
    last = 0
    for m in _SENT_SPLIT.finditer(text):
        before = text[last : m.start()].rstrip("\"'”’)]")
        word = re.findall(r"([A-Za-z][A-Za-z.]*)\.$", before)
        if word and word[-1].lower().rstrip(".") in _ABBR:
            continue
        if word and len(word[-1].rstrip(".")) == 1:  # イニシャル（J. Smith）
            continue
        parts.append(text[last : m.start()].strip())
        last = m.end()
    parts.append(text[last:].strip())
    return [p for p in parts if p]


def _group(items: list[str], limit: int, est: TokenEstimator, sep: str) -> list[str]:
    groups: list[list[str]] = [[]]
    size = 0
    for it in items:
        t = est.estimate(it)
        if groups[-1] and size + t > limit:
            groups.append([])
            size = 0
        groups[-1].append(it)
        size += t
    return [sep.join(g) for g in groups if g]


def split_list_items(text: str) -> list[str]:
    lines = text.split("\n")
    base = _LIST_ITEM.match(lines[0])
    indent = len(base.group(1)) if base else 0
    items: list[list[str]] = []
    for ln in lines:
        m = _LIST_ITEM.match(ln)
        if m and len(m.group(1)) == indent or not items:
            items.append([ln])
        else:
            items[-1].append(ln)
    return ["\n".join(i).rstrip("\n") for i in items]


def split_block_text(block: Block, limit: int, est: TokenEstimator) -> list[str]:
    """上限を超えるブロックを、構造が崩れない単位で分ける。"""
    text = block.source_md
    if est.estimate(text) <= limit:
        return [text]
    if block.type == "paragraph":
        return _group(split_sentences(text), limit, est, " ")
    if block.type == "list":
        return _group(split_list_items(text), limit, est, "\n")
    if block.type == "table":
        lines = text.split("\n")
        header, rows = lines[:2], lines[2:]
        groups = _group(rows, limit - est.estimate("\n".join(header)), est, "\n")
        return ["\n".join(header) + "\n" + g for g in groups]
    return _group(text.split("\n"), limit, est, "\n")


# --- チャンクの組み立て ------------------------------------------------------------

def build_chunks(
    doc: Document,
    max_src: int,
    est: TokenEstimator | None = None,
    block_ids: set[str] | None = None,
    first_max: int | None = None,
) -> list[Chunk]:
    """翻訳するブロックを先頭から詰めてチャンクにする。章の切れ目では必ず区切る。

    first_max：最初のチャンクだけの上限。文体を自動で判定するときは、最初のチャンクを1つだけで訳してから
    並列に移るので、小さくして早く並列に移れるようにする。
    """
    est = est or TokenEstimator()
    chunks: list[Chunk] = []
    current: Chunk | None = None
    for section, block in doc.iter_blocks():
        if not block.translatable or (block_ids is not None and block.id not in block_ids):
            continue
        texts = split_block_text(block, max_src, est)
        for i, t in enumerate(texts):
            m = mask_figure(t) if block.type == "figure" else mask(t)
            piece = Piece(block.id, block.type, i, len(texts), m, est.estimate(m.text))
            limit = first_max if (first_max and len(chunks) == 1 and current is chunks[0]) else max_src
            if (
                current is None
                or current.section_index != section.index
                or (current.pieces and current.tokens + piece.tokens > limit)
            ):
                current = Chunk(section.index)
                chunks.append(current)
            current.pieces.append(piece)
    return chunks


def join_pieces(block_type: str, texts: list[str]) -> str:
    """分けて訳したブロックの訳文を1つに戻す。"""
    if len(texts) == 1:
        return texts[0]
    if block_type == "table":
        out = [texts[0]]
        for t in texts[1:]:
            out.append("\n".join(t.split("\n")[2:]))  # くり返した見出し行を除く
        return "\n".join(x for x in out if x)
    if block_type == "paragraph":
        out = texts[0]
        for t in texts[1:]:
            if out[-1:].isascii() and t[:1].isascii():
                out += " " + t
            else:
                out += t
        return out
    return "\n".join(texts)


# --- 区間 ----------------------------------------------------------------------

def make_parts(chunks: list[Chunk], workers: int) -> list[list[Chunk]]:
    """連続するチャンクを区間にまとめる。区間の数は「並列数 × 2」を目安に、章の切れ目で区切る。"""
    if not chunks:
        return []
    target_parts = max(1, workers * 2)
    if len(chunks) <= target_parts:
        return [[c] for c in chunks] if len(chunks) <= workers else _even(chunks, target_parts)
    total = sum(c.tokens for c in chunks)
    target = total / target_parts
    parts: list[list[Chunk]] = [[]]
    size = 0
    for i, c in enumerate(chunks):
        parts[-1].append(c)
        size += c.tokens
        nxt = chunks[i + 1] if i + 1 < len(chunks) else None
        at_section_end = nxt is not None and nxt.section_index != c.section_index
        if nxt is not None and (
            (size >= target and at_section_end) or size >= target * 1.5
        ):
            parts.append([])
            size = 0
    return [p for p in parts if p]


def _even(chunks: list[Chunk], n: int) -> list[list[Chunk]]:
    k, r = divmod(len(chunks), n)
    out, i = [], 0
    for j in range(n):
        size = k + (1 if j < r else 0)
        if size:
            out.append(chunks[i : i + size])
        i += size
    return out
