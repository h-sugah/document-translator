"""翻訳エンジンの共通インターフェイス（基本設計書 3.2）。"""
from __future__ import annotations

from dataclasses import dataclass
from typing import AsyncIterator, Literal, Protocol

from pydantic import BaseModel, Field

EngineState = Literal["ready", "not_loaded", "model_missing", "unavailable"]
FormValue = Literal["plain", "polite"]


class EngineInfo(BaseModel):
    """エンジンの状態。ready 以外のときの context_length／parallel は設定の仮の値。"""

    state: EngineState
    model: str
    context_length: int
    parallel: int
    message: str
    available_models: list[str] = []


class GlossaryEntry(BaseModel):
    source: str
    target: str


class TranslateRequest(BaseModel):
    """モデルに依存しない翻訳の依頼。プロンプトの形は PromptBuilder が決める。"""

    text: str
    target_lang: str = "ja"
    source_lang: str | None = None
    form: FormValue | None = None
    context: str | None = None
    history: list[tuple[str, str]] = Field(default_factory=list)
    glossary: list[GlossaryEntry] = Field(default_factory=list)
    max_tokens: int = 1024


@dataclass
class Delta:
    text: str


@dataclass
class Done:
    finish_reason: str | None  # "stop" | "length" | None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None


StreamEvent = Delta | Done


class EngineError(Exception):
    code = "ENGINE_ERROR"

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class EngineUnavailable(EngineError):
    """接続できない、タイムアウト、5xx。やり直しても直らなければジョブを止める。"""

    code = "LMSTUDIO_UNAVAILABLE"


class ModelNotLoaded(EngineError):
    code = "MODEL_NOT_LOADED"


class ContextExceeded(EngineError):
    """入力がコンテキスト長を超えた。チャンクを小さくしてやり直す。"""

    code = "CONTEXT_EXCEEDED"

    def __init__(self, message: str, prompt_tokens: int | None = None, n_ctx: int | None = None):
        super().__init__(message)
        self.prompt_tokens = prompt_tokens
        self.n_ctx = n_ctx


class KvCacheFull(EngineError):
    """並列の処理全体で分け合うコンテキストが足りなくなった（そのとき動いていた処理はすべて失敗する）。

    同時に送る量を減らして、少し待ってからやり直す。
    """

    code = "KV_CACHE_FULL"


class TranslationEngine(Protocol):
    async def info(self) -> EngineInfo: ...

    def stream(self, req: TranslateRequest) -> AsyncIterator[StreamEvent]:
        """訳文を少しずつ返す。最後に Done を1つ返す。"""
        ...

    async def aclose(self) -> None: ...
