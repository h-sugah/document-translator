"""接続を閉じるときに、送ったデータの最後が届かないことがある問題の対策（2026-11-21）。

## 起きたこと
`Connection: close` を送るクライアント（Python の urllib、`curl -H "Connection: close"`）で大きな応答を取ると、
最後の約 18KB が届かず、接続も閉じないことがある（クライアントは待ち続けるか、接続のリセットになる）。
100KB の応答でも 6 回に 2 回、約 2MB では 6 回に 4〜6 回起きた。

## 原因
応答を送った直後にサーバーから接続を閉じる（FIN を送る）と、この PC では、送信の途中のデータが届かないことがある。
uvicorn（h11・httptools のどちら）でも、asyncio だけのサーバーでも、asyncio を使わないブロッキングの
ソケット（sendall → close）でも起き、送信の側だけ閉じる方法（shutdown）でも防げなかった。Python ではなく、
Windows の TCP の層か、その間に入るソフトウェア（セキュリティソフトなど）の動きとみられる。
サーバーから閉じなければ、データはすべて届く。ブラウザーは接続を保ったまま（keep-alive）読むので、ふだんの使い方では起きない。

## 対策
応答を送った直後（1 秒以内）にサーバーから閉じるときは、すぐには閉じず、クライアントが閉じるのを待つ（上限 2 秒）。
応答には長さ（Content-Length）か終わりの印（chunked）が付くので、クライアントは読み終えると自分から閉じる。
クライアントが閉じたら、asyncio がこちらの接続も閉じる。検証では、この方法で 26 回とも最後まで届いた。
しばらく何も送っていない接続（keep-alive の時間切れ、サーバーの終了）は、すぐに閉じる。

uvicorn の HTTP の実装（AutoHTTPProtocol：httptools があれば httptools、なければ h11）を包み、
`--http app.lingering:LingeringHTTPProtocol` で使う（start.bat、.claude/launch.json、評価の仕組み）。
"""
from __future__ import annotations

import asyncio
import time
from typing import Any

from uvicorn.protocols.http.auto import AutoHTTPProtocol

LINGER_SEC = 2.0  # クライアントが閉じるのを待つ時間の上限（長さを見ずに閉じるまで読むクライアントは、この時間待つ）
RECENT_SEC = 1.0  # この時間より前に送り終えた接続は、すぐに閉じてよい


class LingeringTransport:
    """close() を「最近送ったデータがあれば、クライアントが閉じるのを待ってから閉じる」にするトランスポート。"""

    def __init__(self, transport: asyncio.Transport, linger: float = LINGER_SEC, recent: float = RECENT_SEC):
        self._t = transport
        self._linger = linger
        self._recent = recent
        self._last_write = float("-inf")
        self.lingering = False

    def __getattr__(self, name: str) -> Any:
        return getattr(self._t, name)

    def write(self, data: bytes | bytearray | memoryview) -> None:
        if not self.lingering:
            self._last_write = time.monotonic()
            self._t.write(data)

    def writelines(self, lines) -> None:
        if not self.lingering:
            self._last_write = time.monotonic()
            self._t.writelines(lines)

    def is_closing(self) -> bool:
        return self.lingering or self._t.is_closing()

    def close(self) -> None:
        if self.lingering or self._t.is_closing():
            return
        if time.monotonic() - self._last_write > self._recent:
            self._t.close()
            return
        self.lingering = True
        try:
            self._t.resume_reading()  # クライアントが閉じたこと（EOF）を受け取るため、読み続ける
        except (AttributeError, RuntimeError):
            pass
        # クライアントが閉じれば、asyncio が eof_received のあとに閉じる。閉じないときは上限で閉じる
        asyncio.get_running_loop().call_later(self._linger, self._t.close)

    def close_now(self) -> None:
        self.lingering = True
        self._t.close()

    def abort(self) -> None:
        self.lingering = True
        self._t.abort()


class LingeringHTTPProtocol(AutoHTTPProtocol):  # type: ignore[misc, valid-type]
    """uvicorn の HTTP の実装に、上の閉じ方を加えたもの。"""

    def connection_made(self, transport: asyncio.BaseTransport) -> None:  # type: ignore[override]
        super().connection_made(LingeringTransport(transport))  # type: ignore[arg-type]

    def data_received(self, data: bytes) -> None:
        if getattr(self.transport, "lingering", False):
            return  # 閉じるのを待つ間に届いたデータは読み捨てる
        super().data_received(data)
