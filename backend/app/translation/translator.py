"""1チャンクの翻訳（基本設計書 5.7、5.8）。やり直し、チャンクの分割、ブロックへの割り当てを受け持つ。"""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Awaitable, Callable

from pydantic import BaseModel, Field

from app.translation.chunker import (
    FIXED_TOKENS,
    MAX_CONTEXT_TOKENS,
    MAX_HISTORY_TOKENS,
    Piece,
)
from app.translation.engines.base import (
    ContextExceeded,
    Delta,
    EngineError,
    Done,
    EngineUnavailable,
    KvCacheFull,
    FormValue,
    GlossaryEntry,
    TranslateRequest,
    TranslationEngine,
)
from app.translation.budget import TokenBudget
from app.translation.masking import unmask
from app.translation.prompt.pfml3 import filter_glossary
from app.translation.postprocess import align_spacing, assign_blocks, clean, detect_loop, quality_reasons
from app.translation.tokens import TokenEstimator


class TranslationOptions(BaseModel):
    target_lang: str = "ja"
    source_lang: str | None = None
    form: str = "auto"  # auto | plain | polite | none
    context: str | None = None
    glossary: list[GlossaryEntry] = Field(default_factory=list)
    history_pairs: int = 1
    ascii_spacing: str = "keep"  # 英数字と日本語の間の空白：remove / insert / keep（postprocess.align_spacing）


@dataclass
class PieceResult:
    piece: Piece
    text: str
    reasons: list[str] = field(default_factory=list)
    error: str | None = None
    solo: bool = False  # このブロックだけで訳した結果か
    retried: bool = False  # 要確認だったため、自動で訳し直した結果か


@dataclass
class ChunkResult:
    pieces: list[PieceResult]
    prompt_tokens: int = 0
    completion_tokens: int = 0
    requests: int = 0
    duration: float = 0.0

    @property
    def source(self) -> str:
        return "\n\n".join(r.piece.source_text for r in self.pieces)

    @property
    def output(self) -> str:
        return "\n\n".join(r.text for r in self.pieces)

    def extend(self, other: "ChunkResult") -> None:
        self.pieces += other.pieces
        self.prompt_tokens += other.prompt_tokens
        self.completion_tokens += other.completion_tokens
        self.requests += other.requests


# 要確認になったブロックを、1つだけで自動的に訳し直す理由（翻訳の質の改善 D、2026-11-21）
AUTO_RETRY_REASONS = {"mask_lost", "too_short", "too_long", "untranslated", "loop"}
AUTO_RETRY_MAX = 6  # 1つのチャンクで訳し直すブロックの数の上限

KV_MAX_RETRIES = 6  # コンテキストが足りないときにやり直す回数（そのたびに同時に送る量を減らす）
KV_RETRY_WAIT = 3.0
OUTPUT_RESERVE_RATIO = 1.6


class _Retryable(Exception):
    """チャンクを小さくすれば直る失敗（ループ、生成の打ち切り、コンテキスト超過）。"""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


DeltaCallback = Callable[[str], Awaitable[None] | None]


class ChunkTranslator:
    def __init__(
        self,
        engine: TranslationEngine,
        estimator: TokenEstimator,
        n_ctx: int,
        max_retries: int = 3,
        backoff: tuple[float, ...] = (2, 4, 8),
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        on_retry: Callable[[int, int, str, float], None] | None = None,
        budget: TokenBudget | None = None,
        on_shrink: Callable[[int], None] | None = None,
    ):
        self.engine = engine
        self.est = estimator
        self.n_ctx = n_ctx
        self.max_retries = max_retries
        self.backoff = backoff
        self.sleep = sleep
        self.on_retry = on_retry  # (何回目, 最大回数, エラーの文, 待つ秒数)
        self.budget = budget  # 並列の処理全体で分け合うトークンの予約（対策 A）
        self.on_shrink = on_shrink  # 予約の上限を下げたとき（新しい上限）

    # --- 公開 -----------------------------------------------------------

    async def translate(
        self,
        pieces: list[Piece],
        opts: TranslationOptions,
        history: list[tuple[str, str]],
        context: str | None,
        form: FormValue | None,
        on_delta: DeltaCallback | None = None,
    ) -> ChunkResult:
        start = time.perf_counter()
        result = await self._translate(pieces, opts, history, context, form, on_delta)
        await self._retry_flagged(result, opts, history, context, form)
        result.duration = time.perf_counter() - start
        return result

    async def _retry_flagged(self, result: ChunkResult, opts, history, context, form) -> None:
        """要確認になったブロックを1つだけで訳し直し、理由が減ったほうを採る。

        まとめて訳したブロックは、直前のブロックの対訳を履歴にして訳し直す。もともと1つだけで訳したブロックは、
        同じ依頼では同じ結果になる（temperature 0）ため、履歴なしで訳し直す。
        """
        tried = 0
        for i, r in enumerate(result.pieces):
            if tried >= AUTO_RETRY_MAX:
                break
            if r.error or not (set(r.reasons) & AUTO_RETRY_REASONS):
                continue
            tried += 1
            if r.solo:
                hist: list[tuple[str, str]] = []
            else:
                hist = list(history) + ([(result.pieces[i - 1].piece.source_text, result.pieces[i - 1].text)]
                                        if i > 0 and result.pieces[i - 1].text else [])
            try:
                again = await self._translate([r.piece], opts, hist, context, form, None)
            except EngineError:
                break  # LM Studio の側の問題：最初の結果を残す（次のチャンクで同じエラーになり、知らせる）
            result.prompt_tokens += again.prompt_tokens
            result.completion_tokens += again.completion_tokens
            result.requests += again.requests
            new = again.pieces[0]
            if not new.error and _score(new.reasons) < _score(r.reasons):
                new.retried = True
                result.pieces[i] = new

    # --- 内部 -----------------------------------------------------------

    def _trim_history(self, history: list[tuple[str, str]], limit: int) -> list[tuple[str, str]]:
        kept: list[tuple[str, str]] = []
        used = 0
        for src, tgt in reversed(history[-limit:] if limit else []):
            t = self.est.estimate(src) + self.est.estimate(tgt)
            if used + t > MAX_HISTORY_TOKENS:
                break
            kept.insert(0, (src, tgt))
            used += t
        return kept

    def _request(self, text: str, opts, history, context, form) -> tuple[TranslateRequest, int]:
        hist = self._trim_history(history, opts.history_pairs)
        src_tokens = self.est.estimate(text)
        prompt_est = (
            FIXED_TOKENS
            + src_tokens
            + sum(self.est.estimate(a) + self.est.estimate(b) for a, b in hist)
            + (min(self.est.estimate(context), MAX_CONTEXT_TOKENS) if context else 0)
            # プロンプトに入るのは、このチャンクの原文に出てくる用語だけ
            + sum(self.est.estimate(g.source + g.target) + 4 for g in filter_glossary(opts.glossary, text))
        )
        max_tokens = max(64, min(src_tokens * 2 + 64, self.n_ctx - prompt_est - 32))
        req = TranslateRequest(
            text=text,
            target_lang=opts.target_lang,
            source_lang=opts.source_lang,
            form=form,
            context=context,
            history=hist,
            glossary=opts.glossary,
            max_tokens=max_tokens,
        )
        return req, prompt_est

    async def _stream(self, req: TranslateRequest, src_tokens: int, source_repeats: bool, on_delta) -> tuple[str, Done]:
        out: list[str] = []
        done = Done(None)
        checked = 0
        async for ev in self.engine.stream(req):
            if isinstance(ev, Delta):
                out.append(ev.text)
                if on_delta:
                    r = on_delta(ev.text)
                    if asyncio.iscoroutine(r):
                        await r
                total = sum(len(x) for x in out)
                if total - checked >= 50:  # 50 文字ごとにループを確かめる
                    checked = total
                    joined = "".join(out)
                    if (detect_loop(joined) and not source_repeats) or \
                            self.est.estimate(joined) > src_tokens * 3 + 100:
                        raise _Retryable("loop")
            elif isinstance(ev, Done):
                done = ev
        text = "".join(out)
        if done.finish_reason == "length":
            raise _Retryable("length")
        if detect_loop(text) and not source_repeats:
            raise _Retryable("loop")
        return text, done

    async def _call(self, req: TranslateRequest, src_tokens: int, need: int, on_delta) -> tuple[str, Done]:
        """1回のリクエスト。接続の失敗は間を空けてやり直す。

        need：このリクエストが使うトークンの見込み（入力＋出力）。予約の合計がコンテキスト長に収まるまで待つ。
        """
        attempt = 0
        kv_attempt = 0
        # 原文そのものがくり返しを含むとき（詩のリフレイン、同じ行が続く表など）は、訳文のくり返しをループとみなさない
        source_repeats = detect_loop(req.text, anywhere=True)
        while True:
            try:
                if self.budget is None:
                    return await self._stream(req, src_tokens, source_repeats, on_delta)
                async with self.budget.reserve(need):
                    return await self._stream(req, src_tokens, source_repeats, on_delta)
            except ContextExceeded as e:
                raise _Retryable("context") from e
            except KvCacheFull as e:
                # 並列の処理全体でコンテキストが足りなくなった：同時に送る量を減らして、少し待ってからやり直す
                kv_attempt += 1
                if self.budget is not None and self.budget.shrink() and self.on_shrink:
                    self.on_shrink(self.budget.capacity)
                if kv_attempt > KV_MAX_RETRIES:
                    raise
                wait = KV_RETRY_WAIT
                if self.on_retry:
                    self.on_retry(kv_attempt, KV_MAX_RETRIES,
                                  "LM Studio のコンテキストが足りないため、同時に訳す量を減らしました", wait)
                await self.sleep(wait)
            except EngineUnavailable as e:
                if attempt >= self.max_retries:
                    raise
                wait = self.backoff[min(attempt, len(self.backoff) - 1)]
                if self.on_retry:
                    self.on_retry(attempt + 1, self.max_retries, e.message, wait)
                await self.sleep(wait)
                attempt += 1

    async def _translate(self, pieces, opts, history, context, form, on_delta) -> ChunkResult:
        text = "\n\n".join(p.text for p in pieces)
        req, prompt_est = self._request(text, opts, history, context, form)
        src_tokens = self.est.estimate(text)
        # 予約する量：入力＋出力の見込み（出力は原文の 1.6 倍まで。実測は約 1.3〜1.4 倍）
        need = prompt_est + min(req.max_tokens, int(src_tokens * OUTPUT_RESERVE_RATIO) + 64)
        try:
            raw, done = await self._call(req, src_tokens, need, on_delta)
        except _Retryable as e:
            if e.reason == "context" and isinstance(e.__cause__, ContextExceeded) and e.__cause__.prompt_tokens:
                self.est.factor = min(1.5, self.est.factor * e.__cause__.prompt_tokens / max(prompt_est, 1))
            if len(pieces) > 1:
                return await self._split(pieces, opts, history, context, form, on_delta)
            reason = {"loop": "loop", "length": "too_long", "context": "context_exceeded"}[e.reason]
            return ChunkResult([PieceResult(pieces[0], "", [reason], error=reason, solo=True)], requests=1)

        if done.prompt_tokens:
            self.est.observe(text, int(done.prompt_tokens * self.est.estimate(text) / max(prompt_est, 1)))
        output = clean(raw)
        base = ChunkResult([], done.prompt_tokens or 0, done.completion_tokens or 0, requests=1)

        if len(pieces) == 1:
            parts = [output]
        else:
            parts = assign_blocks([p.text for p in pieces], output)
            if parts is None:
                # 構造が合わない：半分に分けて訳し直す（合わなければさらに半分に）。3つ以下なら1つずつ
                # （3つなら1つずつのほうがリクエストが少ない）。
                # 以前は最初から1つずつ訳し直していたため、ブロックの多いチャンクで 30 回以上のリクエストになった
                # （障害調査_コンテキスト超過.md の対策 D）
                result = ChunkResult([], base.prompt_tokens, base.completion_tokens, base.requests)
                if len(pieces) > 3:
                    result.extend(await self._split(pieces, opts, history, context, form, on_delta))
                    return result
                hist = list(history)
                for p in pieces:
                    r = await self._translate([p], opts, hist, context, form, on_delta)
                    result.extend(r)
                    hist.append((r.source, r.output))
                return result

        for p, out in zip(pieces, parts):
            restored, lost = unmask(out, p.masked)
            restored = align_spacing(restored, opts.ascii_spacing)
            # 品質の確認は、目印に置き換えた後の文字で行う（URL だけの行を「訳されていない」としないため）
            base.pieces.append(PieceResult(p, restored, quality_reasons(p.text, out, lost), solo=len(pieces) == 1))
        return base

    async def _split(self, pieces, opts, history, context, form, on_delta) -> ChunkResult:
        mid = len(pieces) // 2
        first = await self._translate(pieces[:mid], opts, history, context, form, on_delta)
        second = await self._translate(
            pieces[mid:], opts, list(history) + [(first.source, first.output)], context, form, on_delta
        )
        first.extend(second)
        return first


def _score(reasons: list[str]) -> int:
    """要確認の重さ（小さいほどよい）。訳されていない・短すぎるは、目印が消えたより重い。"""
    weight = {"untranslated": 3, "too_short": 3, "loop": 3, "too_long": 2, "mask_lost": 1}
    return sum(weight.get(x, 2) for x in reasons)
