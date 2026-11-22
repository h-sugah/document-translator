"""設定の読み込みと保存（基本設計書 8.1）。"""
from __future__ import annotations

import os
import sys
import tomllib
from pathlib import Path
from typing import Literal

import tomli_w
from pydantic import BaseModel, Field

ROOT_DIR = Path(__file__).resolve().parents[2]


def _local_home() -> Path:
    """データベースとログの置き場所。プロジェクトは同期フォルダーにあるため、PC のローカルに置く。

    環境変数 DT_HOME で変えられる。既定は %USERPROFILE%\\.document-translator。

    %LOCALAPPDATA% は使わない。Claude のデスクトップアプリのようなパッケージ化されたアプリから起動すると、
    Windows が %LOCALAPPDATA% への書き込みをアプリ専用のフォルダーに振り替えるため、エクスプローラーや
    start.bat から起動したときと別のデータを使ってしまう（Doc/障害調査_コンテキスト超過.md 3.2）。
    """
    if env := os.environ.get("DT_HOME"):
        return Path(env)
    return Path.home() / ".document-translator"


LOCAL_HOME = _local_home()
DEFAULT_CONFIG_PATH = ROOT_DIR / "config" / "settings.toml"
DEFAULT_DATA_DIR = LOCAL_HOME / "data"
DEFAULT_LOG_DIR = LOCAL_HOME / "logs"
FRONTEND_DIST = ROOT_DIR / "frontend" / "dist"


class ServerSettings(BaseModel):
    host: str = "127.0.0.1"
    port: int = 8765


EngineKind = Literal["lmstudio", "mlx"]


def engine_kind() -> EngineKind:
    """この PC で使う翻訳エンジン。Windows は LM Studio（GGUF 版）、macOS は MLX 版（2026-11-21）。

    設定ファイルは同期フォルダーにあり Windows と Mac で共有するため、どちらを使うかは設定ファイルに
    書かずに OS で決める。環境変数 DT_ENGINE（lmstudio / mlx）で変えられる。
    """
    env = os.environ.get("DT_ENGINE", "").strip().lower()
    if env in ("lmstudio", "mlx"):
        return env  # type: ignore[return-value]
    return "mlx" if sys.platform == "darwin" else "lmstudio"


class LMStudioSettings(BaseModel):
    base_url: str = "http://localhost:1234"
    api_token: str = ""
    model: str = "plamo-3-translate-31b"
    connect_timeout_sec: float = 5.0
    idle_timeout_sec: float = 120.0
    first_load_timeout_sec: float = 300.0


class MLXSettings(BaseModel):
    """macOS で PLaMo 3 Translate の MLX 版を動かす設定（基本設計書 5.7.2）。

    MLX 版は LM Studio では読み込めない（モデルに同梱のコードが必要で、LM Studio はそれを動かさない）ため、
    モデルに同梱の serve.py（mlx-lm のサーバー）をツールが起動・停止する。
    """

    # モデルを探すフォルダー。この下の「PLaMo 3 Translate の MLX 版」のフォルダーを、フォルダー名で選ぶ
    models_dir: str = "~/.lmstudio/models"
    model: str = "plamo-3-translate-8b-MLX-4bit"
    # serve.py を動かす Python。空なら ~/.document-translator/mlx-venv（start.command が作る）
    python: str = ""
    port: int = Field(8000, ge=1024, le=65535)
    # 1件の入力＋出力の上限（serve.py の PLAMO_MLX_MAX_MODEL_LEN）。同時に訳す量の合計の目安にも使う
    context_length: int = Field(16384, ge=2048, le=32768)
    parallel: int = Field(4, ge=1, le=16)  # 同時に生成する数（serve.py の --decode-concurrency）
    connect_timeout_sec: float = 5.0
    idle_timeout_sec: float = 120.0
    load_timeout_sec: float = 300.0  # サーバーを起動してモデルを読み込むまで待つ時間


class TranslationSettings(BaseModel):
    target_lang: str = "ja"
    chunk_tokens: int = Field(1200, ge=100, le=16000)
    parallel: int | Literal["auto"] = "auto"
    history_pairs: int = Field(1, ge=0, le=5)
    max_retries: int = Field(3, ge=0, le=10)
    max_chunk_attempts: int = Field(5, ge=1, le=20)
    default_form: Literal["auto", "plain", "polite", "none"] = "auto"
    # 英数字と日本語の間の空白：remove（入れない）/ insert（英字の前後に入れる）/ keep（そろえない）
    ascii_spacing: Literal["remove", "insert", "keep"] = "remove"
    # モデルが読み込まれていないときに仮に使う値
    fallback_context_length: int = 8192
    fallback_parallel: int = 4


class PdfSettings(BaseModel):
    remove_header_footer: bool = True
    translate_references: bool = False
    section_pages: int = Field(10, ge=1, le=200)


class ExportSettings(BaseModel):
    newline: Literal["lf", "crlf"] = "lf"


class LimitsSettings(BaseModel):
    max_upload_mb: int = 100
    epub_max_entries: int = 5000
    epub_max_uncompressed_mb: int = 500


class LoggingSettings(BaseModel):
    log_text: bool = False


class Settings(BaseModel):
    server: ServerSettings = ServerSettings()
    lmstudio: LMStudioSettings = LMStudioSettings()
    mlx: MLXSettings = MLXSettings()
    translation: TranslationSettings = TranslationSettings()
    pdf: PdfSettings = PdfSettings()
    export: ExportSettings = ExportSettings()
    limits: LimitsSettings = LimitsSettings()
    logging: LoggingSettings = LoggingSettings()


def active_model(settings: Settings) -> str:
    """この PC で使うエンジンのモデル名（ジョブに記録し、モデルが変わったかを確かめるのに使う）。"""
    return settings.mlx.model if engine_kind() == "mlx" else settings.lmstudio.model


def load_settings(path: Path = DEFAULT_CONFIG_PATH) -> Settings:
    """設定ファイルを読む。なければ初期値で作る。"""
    if not path.exists():
        settings = Settings()
        save_settings(settings, path)
        return settings
    with path.open("rb") as f:
        return Settings.model_validate(tomllib.load(f))


def save_settings(settings: Settings, path: Path = DEFAULT_CONFIG_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with tmp.open("wb") as f:
        tomli_w.dump(settings.model_dump(), f)
    tmp.replace(path)
