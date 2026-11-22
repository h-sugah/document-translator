"""画面へ送るイベントの配信（SSE）。通し番号と直近の履歴を持ち、取りこぼしを補える。"""
from __future__ import annotations

import asyncio
import json
from collections import deque
from dataclasses import dataclass
from typing import AsyncIterator, Callable


@dataclass
class Event:
    id: int
    type: str
    data: dict

    def encode(self) -> str:
        payload = json.dumps(self.data, ensure_ascii=False)
        return f"id: {self.id}\nevent: {self.type}\ndata: {payload}\n\n"


class EventBus:
    def __init__(self, history: int = 1000):
        self._seq = 0
        self._history: deque[Event] = deque(maxlen=history)
        self._subscribers: set[asyncio.Queue[Event]] = set()

    def publish(self, type_: str, data: dict) -> Event:
        self._seq += 1
        ev = Event(self._seq, type_, data)
        self._history.append(ev)
        for q in list(self._subscribers):
            try:
                q.put_nowait(ev)
            except asyncio.QueueFull:
                pass  # 遅い購読者は取りこぼす（再接続時に Last-Event-ID で補う）
        return ev

    async def subscribe(
        self,
        last_event_id: int | None = None,
        keepalive_sec: float = 15.0,
        predicate: Callable[[Event], bool] | None = None,
    ) -> AsyncIterator[str]:
        """predicate を渡すと、当てはまるイベントだけを送る（例：1つのジョブのイベント）。"""
        ok = predicate or (lambda ev: True)
        q: asyncio.Queue[Event] = asyncio.Queue(maxsize=1000)
        self._subscribers.add(q)
        try:
            yield ": connected\n\n"
            if last_event_id is not None:
                for ev in list(self._history):
                    if ev.id > last_event_id and ok(ev):
                        yield ev.encode()
            while True:
                try:
                    ev = await asyncio.wait_for(q.get(), timeout=keepalive_sec)
                    if ok(ev):
                        yield ev.encode()
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            self._subscribers.discard(q)
