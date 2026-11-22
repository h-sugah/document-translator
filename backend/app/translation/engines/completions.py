"""OpenAI 互換の Completions API（/v1/completions）で訳文を少しずつ受け取る処理。

LM Studio と、MLX 版を動かす mlx-lm のサーバーの両方で使う。エラーの見分け方だけがエンジンごとに違う。
"""
from __future__ import annotations

import json
from typing import AsyncIterator, Callable

import httpx

from app.translation.engines.base import Delta, Done, EngineUnavailable, StreamEvent

HttpErrorMapper = Callable[[int, str], Exception]


async def stream_completions(
    client: httpx.AsyncClient,
    body: dict,
    timeout: httpx.Timeout,
    map_error: HttpErrorMapper,
    label: str,
) -> AsyncIterator[StreamEvent]:
    """body を送り、Delta を順に返して、最後に Done を1つ返す。label はエラーの文に入れる相手の名前。"""
    finish: str | None = None
    usage: dict = {}
    try:
        async with client.stream("POST", "/v1/completions", json=body, timeout=timeout) as res:
            if res.status_code >= 400:
                await res.aread()
                raise map_error(res.status_code, res.text)
            async for line in res.aiter_lines():
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    obj = json.loads(data)
                except ValueError:
                    continue
                if obj.get("error"):
                    raise map_error(500, json.dumps(obj["error"], ensure_ascii=False))
                if obj.get("usage"):
                    usage = obj["usage"]
                for ch in obj.get("choices") or []:
                    if ch.get("text"):
                        yield Delta(ch["text"])
                    if ch.get("finish_reason"):
                        finish = ch["finish_reason"]
    except (httpx.TimeoutException, httpx.TransportError) as e:
        raise EngineUnavailable(f"{label} との通信に失敗しました（{type(e).__name__}）") from e
    yield Done(finish, usage.get("prompt_tokens"), usage.get("completion_tokens"))
