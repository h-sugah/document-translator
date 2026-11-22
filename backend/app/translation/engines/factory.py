"""この PC で使う翻訳エンジンを作る（Windows：LM Studio／macOS：MLX。config.engine_kind）。"""
from __future__ import annotations

from pathlib import Path

from app.config import DEFAULT_LOG_DIR, Settings, engine_kind
from app.translation.engines.base import TranslationEngine
from app.translation.engines.lmstudio import LMStudioEngine
from app.translation.engines.mlx import MLXEngine


def make_engine(s: Settings, log_dir: Path = DEFAULT_LOG_DIR) -> TranslationEngine:
    if engine_kind() == "mlx":
        return MLXEngine(s.mlx, s.translation, log_dir=log_dir)
    return LMStudioEngine(s.lmstudio, s.translation)


def engine_label() -> str:
    """画面やエラーの文に出す、エンジンの名前。"""
    return "MLX" if engine_kind() == "mlx" else "LM Studio"
