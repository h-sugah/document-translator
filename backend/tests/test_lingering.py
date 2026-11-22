"""接続を閉じるときの対策（app/lingering.py、2026-11-21）。"""
import asyncio
import urllib.request

import uvicorn
from starlette.applications import Starlette
from starlette.responses import Response
from starlette.routing import Route

from app.lingering import LingeringHTTPProtocol, LingeringTransport


class FakeTransport:
    def __init__(self):
        self.closed = False
        self.written = b""
        self.reading = False

    def write(self, data):
        self.written += data

    def writelines(self, lines):
        self.written += b"".join(lines)

    def is_closing(self):
        return self.closed

    def close(self):
        self.closed = True

    def resume_reading(self):
        self.reading = True

    def get_extra_info(self, name, default=None):
        return default


async def test_close_right_after_write_waits_for_client():
    t = FakeTransport()
    lt = LingeringTransport(t, linger=0.05)
    lt.write(b"body")
    lt.close()
    assert not t.closed and lt.is_closing() and t.reading  # すぐには閉じず、読み続ける
    lt.write(b"more")  # 閉じるのを待つ間は書かない
    assert t.written == b"body"
    await asyncio.sleep(0.1)
    assert t.closed  # クライアントが閉じなければ、上限で閉じる


async def test_idle_connection_closes_at_once():
    t = FakeTransport()
    lt = LingeringTransport(t, linger=5, recent=0.01)
    lt.write(b"body")
    await asyncio.sleep(0.05)
    lt.close()  # keep-alive の時間切れやサーバーの終了：しばらく何も送っていない
    assert t.closed
    t2 = FakeTransport()
    LingeringTransport(t2).close()  # 何も送っていない
    assert t2.closed


async def test_large_response_reaches_connection_close_client():
    # urllib は「Connection: close」を送る。以前は約 2MB の応答の最後が届かないことがあった（この PC で再現）
    size = 1_911_900
    app = Starlette(routes=[Route("/big", lambda r: Response(b"x" * size))])
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, http=LingeringHTTPProtocol,
                                           log_level="warning", lifespan="off"))
    task = asyncio.create_task(server.serve())
    while not server.started:
        await asyncio.sleep(0.05)
    port = server.servers[0].sockets[0].getsockname()[1]

    def fetch() -> int:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/big", timeout=10) as r:
            return len(r.read())

    try:
        for _ in range(5):
            assert await asyncio.to_thread(fetch) == size
    finally:
        server.should_exit = True
        await task
