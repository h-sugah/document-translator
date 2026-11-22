"""テスト用の翻訳エンジン（基本設計書 3.2）。LM Studio なしでジョブの流れを試験する。"""
from __future__ import annotations

import asyncio
import re
from typing import AsyncIterator, Callable

from app.markdown import split_top_level
from app.translation.engines.base import (
    Delta,
    Done,
    EngineInfo,
    KvCacheFull,
    StreamEvent,
    TranslateRequest,
)
from app.translation.tokens import raw_estimate

_PREFIX = re.compile(r"^(\s*(?:#{1,6}\s+|[-*+]\s+|\d+[.)]\s+|>\s*|\|\s*)?)")


def fake_translate(text: str, form: str | None = None) -> str:
    """ブロックの構造を保ったまま、各行の先頭に「【訳】」を付ける。文体を指定すると文末を変える。"""
    end = {"polite": "です。", "plain": "だ。"}.get(form or "", "")
    out_blocks = []
    for b in split_top_level(text):
        if b.type in ("code", "math", "html", "rule", "raw"):
            out_blocks.append(b.text)
            continue
        lines = []
        for ln in b.text.split("\n"):
            if not ln.strip() or re.fullmatch(r"\|?[\s:|-]+\|?", ln):
                lines.append(ln)
                continue
            m = _PREFIX.match(ln)
            lines.append(ln[: m.end()] + "【訳】" + ln[m.end():] + end)
        out_blocks.append("\n".join(lines))
    return "\n\n".join(out_blocks)


class FakeEngine:
    def __init__(
        self,
        translate: Callable[[TranslateRequest], str] | None = None,
        delay: float = 0.0,
        context_length: int = 8192,
        parallel: int = 4,
        fail: Callable[[TranslateRequest, int], Exception | None] | None = None,
        kv_capacity: int | None = None,
    ):
        # kv_capacity：LM Studio と同じく、同時に動く処理の合計がこれを超えると KvCacheFull にする（テスト用）
        self.kv_capacity = kv_capacity
        self.kv_used = 0
        self.kv_failures = 0
        self._translate = translate or (lambda r: fake_translate(r.text, r.form))
        self.delay = delay
        self.context_length = context_length
        self.parallel = parallel
        self.fail = fail
        self.requests: list[TranslateRequest] = []
        self.active = 0
        self.max_active = 0  # 同時に処理したリクエストの最大数（並列のテスト用）

    async def info(self) -> EngineInfo:
        return EngineInfo(
            state="ready", model="fake", context_length=self.context_length,
            parallel=self.parallel, message="テスト用エンジン",
        )

    async def stream(self, req: TranslateRequest) -> AsyncIterator[StreamEvent]:
        self.requests.append(req)
        if self.fail and (err := self.fail(req, len(self.requests))):
            raise err
        out = self._translate(req)
        size = 0
        if self.kv_capacity is not None:
            # 入力（原文＋履歴＋文脈）と出力の大きさの見込み。LM Studio の KV キャッシュの使い方をまねる
            size = int(raw_estimate(req.text) + sum(raw_estimate(a) + raw_estimate(b) for a, b in req.history)
                       + raw_estimate(req.context or "") + raw_estimate(out))
            if self.kv_used + size > self.kv_capacity:
                self.kv_failures += 1
                raise KvCacheFull("Context size has been exceeded.")
            self.kv_used += size
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        try:
            for i in range(0, len(out), 20):
                if self.delay:
                    await asyncio.sleep(self.delay)
                yield Delta(out[i : i + 20])
        finally:
            self.active -= 1
            self.kv_used -= size
        yield Done("stop", len(req.text) // 4, len(out) // 2)

    async def aclose(self) -> None:
        pass
