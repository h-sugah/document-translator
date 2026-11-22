"""同時に使うトークンの量の管理（障害調査_コンテキスト超過.md の対策 A）。

LM Studio（llama.cpp）のコンテキスト長は、並列の処理全体で分け合う上限である。合計が上限を超えると、
その時に動いている処理がすべて失敗する。そこで、リクエストを送る前に使う量（入力＋出力の見込み）を
「予約」し、予約の合計が上限を超えないように待たせる。小さなチャンクは並列に、大きなチャンクは1〜2件ずつ
送られることになる。
"""
from __future__ import annotations

import asyncio
import time
from collections import deque
from contextlib import asynccontextmanager
from typing import AsyncIterator

SHRINK_FACTOR = 0.75  # 足りなくなったときに、上限をこの割合に下げる
SHRINK_INTERVAL = 3.0  # 同時に失敗した複数の処理が、続けて何度も下げないようにする間隔（秒）
MIN_RATIO = 0.3  # 上限は、最初の値のこの割合より下げない


class TokenBudget:
    def __init__(self, capacity: int):
        self.initial = max(1, capacity)
        self.capacity = self.initial
        self.used = 0
        self.active = 0
        self.max_active = 0  # 同時に動いた件数の最大（確認用）
        self._waiters: deque[asyncio.Future] = deque()
        self._last_shrink = 0.0

    def _fits(self, n: int) -> bool:
        # 1件だけなら、上限より大きくても通す（1件の長さは別の仕組みで上限に収めている）
        return self.active == 0 or self.used + n <= self.capacity

    def _wake(self) -> None:
        # 先に待っているものから順に通す（大きなリクエストが後回しにされ続けないように）
        while self._waiters:
            fut = self._waiters[0]
            if fut.done():
                self._waiters.popleft()
                continue
            n = fut.n  # type: ignore[attr-defined]
            if not self._fits(n):
                break
            self._waiters.popleft()
            self._take(n)
            fut.set_result(None)

    def _take(self, n: int) -> None:
        self.used += n
        self.active += 1
        self.max_active = max(self.max_active, self.active)

    @asynccontextmanager
    async def reserve(self, n: int) -> AsyncIterator[None]:
        n = max(1, min(n, self.capacity))
        if not self._waiters and self._fits(n):
            self._take(n)
        else:
            fut = asyncio.get_running_loop().create_future()
            fut.n = n  # type: ignore[attr-defined]
            self._waiters.append(fut)
            try:
                await fut
            except BaseException:
                if fut.done() and not fut.cancelled():
                    self._release(n)  # 予約が取れた直後に取り消された
                raise
        try:
            yield
        finally:
            self._release(n)

    def _release(self, n: int) -> None:
        self.used -= n
        self.active -= 1
        self._wake()

    def shrink(self) -> bool:
        """上限を下げる。下げたら True。"""
        now = time.monotonic()
        if now - self._last_shrink < SHRINK_INTERVAL:
            return False
        floor = int(self.initial * MIN_RATIO)
        new = max(floor, int(self.capacity * SHRINK_FACTOR))
        if new >= self.capacity:
            return False
        self.capacity = new
        self._last_shrink = now
        return True
