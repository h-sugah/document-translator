"""LM Studio 用の翻訳エンジン（基本設計書 5.7）。"""
from __future__ import annotations

import json
from typing import AsyncIterator

import httpx

from app.config import LMStudioSettings, TranslationSettings
from app.translation.engines.base import (
    ContextExceeded,
    Done,
    EngineInfo,
    EngineUnavailable,
    KvCacheFull,
    ModelNotLoaded,
    StreamEvent,
    TranslateRequest,
)
from app.translation.engines.completions import stream_completions
from app.translation.prompt.pfml3 import PFML3PromptBuilder


class LMStudioEngine:
    def __init__(
        self,
        lm: LMStudioSettings,
        tr: TranslationSettings,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self.lm = lm
        self.tr = tr
        self.prompt = PFML3PromptBuilder()
        self._loaded_once = False
        headers = {"Authorization": f"Bearer {lm.api_token}"} if lm.api_token else {}
        self._client = httpx.AsyncClient(
            base_url=lm.base_url.rstrip("/"),
            headers=headers,
            timeout=httpx.Timeout(10.0, connect=lm.connect_timeout_sec),
            transport=transport,
        )

    # --- 状態 -------------------------------------------------------------

    def _fallback(self, state, message: str, models: list[str] | None = None) -> EngineInfo:
        return EngineInfo(
            state=state,
            model=self.lm.model,
            context_length=self.tr.fallback_context_length,
            parallel=self.tr.fallback_parallel,
            message=message,
            available_models=models or [],
        )

    async def info(self) -> EngineInfo:
        """LM Studio 独自の REST API でモデルの読み込み状態を調べる。"""
        try:
            res = await self._client.get("/api/v1/models")
            res.raise_for_status()
            data = res.json()
        except (httpx.HTTPError, ValueError):
            return self._fallback(
                "unavailable",
                "LM Studio に接続できません。LM Studio を起動し、サーバーを開始してください",
            )

        models = [m for m in data.get("models", []) if m.get("type") == "llm"]
        keys = [m.get("key", "") for m in models]
        target = next((m for m in models if m.get("key") == self.lm.model), None)
        if target is None:
            return self._fallback(
                "model_missing", f"LM Studio に {self.lm.model} が見つかりません", keys
            )
        instances = target.get("loaded_instances") or []
        if not instances:
            self._loaded_once = False
            return self._fallback(
                "not_loaded",
                f"{self.lm.model} は読み込まれていません（最初の翻訳で自動的に読み込まれます）",
                keys,
            )
        self._loaded_once = True
        cfg = instances[0].get("config", {})
        return EngineInfo(
            state="ready",
            model=self.lm.model,
            context_length=int(cfg.get("context_length") or self.tr.fallback_context_length),
            parallel=int(cfg.get("parallel") or self.tr.fallback_parallel),
            message="接続中",
            available_models=keys,
        )

    # --- 翻訳 -------------------------------------------------------------

    async def stream(self, req: TranslateRequest) -> AsyncIterator[StreamEvent]:
        body = {
            "model": self.lm.model,
            "prompt": self.prompt.build(req),
            "max_tokens": req.max_tokens,
            "temperature": 0,
            "stop": self.prompt.stop,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        # モデルの自動読み込み（JIT）が起きうる最初のリクエストは長めに待つ
        idle = self.lm.idle_timeout_sec if self._loaded_once else self.lm.first_load_timeout_sec
        timeout = httpx.Timeout(idle, connect=self.lm.connect_timeout_sec)
        async for ev in stream_completions(self._client, body, timeout, _http_error, "LM Studio"):
            if isinstance(ev, Done):
                self._loaded_once = True
            yield ev

    async def aclose(self) -> None:
        await self._client.aclose()


def _http_error(status: int, text: str) -> Exception:
    low = text.lower()
    # 並列の処理全体で分け合うコンテキスト（KV キャッシュ）が足りなくなった。応答の途中に届くこともある
    # （1件の入力が長すぎる exceed_context_size_error とは別物。障害調査_コンテキスト超過.md）
    if "context size has been exceeded" in low:
        return KvCacheFull("LM Studio のコンテキスト（並列の処理全体で分け合う領域）が足りなくなりました")
    if "exceed_context_size" in low or "exceeds the available context" in low:
        n_prompt = n_ctx = None
        try:
            err = json.loads(text)
            inner = err.get("error", err)
            if isinstance(inner, str):  # LM Studio は中身を文字列で包むことがある
                inner = json.loads(inner[inner.index("{") :]).get("error", {})
            n_prompt, n_ctx = inner.get("n_prompt_tokens"), inner.get("n_ctx")
        except (ValueError, AttributeError):
            pass
        return ContextExceeded("入力がコンテキスト長を超えました", n_prompt, n_ctx)
    if status in (400, 404) and "model" in low and ("not found" in low or "no models loaded" in low or "not loaded" in low):
        return ModelNotLoaded("LM Studio でモデルを読み込んでください")
    if status >= 500:
        return EngineUnavailable(f"LM Studio がエラーを返しました（{status}）")
    return EngineUnavailable(f"LM Studio がリクエストを受け付けませんでした（{status}）: {text[:200]}")
