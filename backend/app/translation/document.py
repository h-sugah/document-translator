"""文書全体の翻訳（実装の順番3：区間を順番に処理する版）。

並列実行・DB への保存・一時停止は、順番4のジョブ実行部で、この部品を組み合わせて作る。
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Awaitable, Callable

from app.models.document import Document
from app.translation.chunker import Chunk, MAX_CONTEXT_TOKENS, build_chunks, join_pieces, max_source_tokens
from app.translation.engines.base import TranslationEngine
from app.translation.style import decide_form, detect_form, mismatch_ratio
from app.translation.tokens import TokenEstimator
from app.translation.translator import ChunkResult, ChunkTranslator, TranslationOptions

MAX_STYLE_CHUNKS = 3


@dataclass
class BlockTranslation:
    block_id: str
    text: str
    status: str  # done | needs_review | error
    reasons: list[str] = field(default_factory=list)


@dataclass
class DocumentTranslation:
    form: str | None
    blocks: dict[str, BlockTranslation]
    chunks: int
    requests: int
    completion_tokens: int
    duration: float


@dataclass
class Progress:
    done: int
    total: int
    chunk: Chunk
    result: ChunkResult


ProgressCallback = Callable[[Progress], Awaitable[None] | None]


def build_context(user_context: str | None, title: str, section_title: str | None, est: TokenEstimator) -> str:
    """context 要素（基本設計書 5.11）。利用者の入力 ＋ 文書名 ＋ 章名。300 トークンまで。"""
    tail = [f"文書：{title}"] + ([f"章：{section_title}"] if section_title else [])
    tail_text = "\n".join(tail)
    user = (user_context or "").strip()
    room = MAX_CONTEXT_TOKENS - est.estimate(tail_text) - 2
    while user and est.estimate(user) > room:
        user = user[: int(len(user) * 0.8)]
    return "\n".join([user, tail_text]) if user else tail_text


def assemble(doc: Document, results: list[ChunkResult]) -> dict[str, BlockTranslation]:
    """Piece ごとの訳文を、ブロックごとの訳文にまとめる。"""
    pieces: dict[str, list] = {}
    types: dict[str, str] = {}
    for r in results:
        for pr in r.pieces:
            pieces.setdefault(pr.piece.block_id, []).append(pr)
            types[pr.piece.block_id] = pr.piece.block_type
    out: dict[str, BlockTranslation] = {}
    for bid, prs in pieces.items():
        prs.sort(key=lambda x: x.piece.index)
        text = join_pieces(types[bid], [p.text for p in prs])
        reasons = sorted({r for p in prs for r in p.reasons})
        status = "error" if any(p.error for p in prs) else ("needs_review" if reasons else "done")
        out[bid] = BlockTranslation(bid, text, status, reasons)
    return out


async def translate_document(
    doc: Document,
    engine: TranslationEngine,
    opts: TranslationOptions,
    chunk_tokens: int = 1200,
    block_ids: set[str] | None = None,
    on_progress: ProgressCallback | None = None,
    translator: ChunkTranslator | None = None,
) -> DocumentTranslation:
    start = time.perf_counter()
    info = await engine.info()
    est = TokenEstimator()
    chunks = build_chunks(doc, max_source_tokens(info.context_length, chunk_tokens), est, block_ids)
    tr = translator or ChunkTranslator(engine, est, info.context_length)
    titles = {s.index: s.title for s in doc.sections}

    # 文体：auto は最初のチャンクで判定してから固定する（基本設計書 5.6）
    form = None if opts.form in ("auto", "none") else opts.form
    detecting = opts.form == "auto"
    detect_results: list[int] = []  # 判定に使ったチャンクの番号

    results: list[ChunkResult] = []
    history: list[tuple[str, str]] = []
    for i, chunk in enumerate(chunks):
        ctx = build_context(opts.context, doc.title, titles.get(chunk.section_index), est)
        r = await tr.translate(chunk.pieces, opts, history, ctx, form)
        results.append(r)
        history = (history + [(r.source, r.output)])[-max(opts.history_pairs, 1):]

        if detecting:
            detect_results.append(i)
            texts = [results[j].output for j in detect_results]
            style = detect_form(texts)
            if style.form is None and len(detect_results) >= MAX_STYLE_CHUNKS:
                style = decide_form(texts)
            if style.form:
                form, detecting = style.form, False
                # 判定に使ったチャンクで、違う文体の文が多いものは訳し直す
                for j in detect_results:
                    if mismatch_ratio([results[j].output], form) >= 0.3:
                        c = chunks[j]
                        ctx_j = build_context(opts.context, doc.title, titles.get(c.section_index), est)
                        hist_j = [(results[j - 1].source, results[j - 1].output)] if j > 0 else []
                        results[j] = await tr.translate(c.pieces, opts, hist_j, ctx_j, form)

        if on_progress:
            res = on_progress(Progress(i + 1, len(chunks), chunk, r))
            if hasattr(res, "__await__"):
                await res

    if detecting and results:  # チャンクが少なく判定が終わらなかった
        form = decide_form([r.output for r in results]).form

    return DocumentTranslation(
        form=form,
        blocks=assemble(doc, results),
        chunks=len(chunks),
        requests=sum(r.requests for r in results),
        completion_tokens=sum(r.completion_tokens for r in results),
        duration=time.perf_counter() - start,
    )
