"""ツールの状態、翻訳エンジン（LM Studio／MLX）の状態、設定、イベントの API。"""
from __future__ import annotations

from fastapi import APIRouter, Header, Request
from fastapi.responses import StreamingResponse

from app import __version__
from app.config import Settings, engine_kind, save_settings
from app.translation.engines.base import EngineInfo
from app.translation.engines.factory import make_engine

router = APIRouter(prefix="/api")


@router.get("/health")
async def health(request: Request) -> dict:
    state = request.app.state
    engine: EngineInfo = state.engine_info
    return {
        "app": {
            "version": __version__,
            "db_schema": state.db.schema_version,
            "data_dir": str(state.data_dir),
            "db_ok": state.db_status.ok,
            "db_message": state.db_status.message,
            "backup_dir": state.db_status.backup_dir,
            "last_backup": state.db_status.last_backup,
            "engine_kind": engine_kind(),
        },
        "engine": engine.model_dump(),
    }


@router.get("/engine", response_model=EngineInfo)
async def engine_info(request: Request) -> EngineInfo:
    """その場で翻訳エンジンに問い合わせる（ヘッダーの状態表示は /api/events で受け取る）。"""
    await request.app.state.refresh_engine()
    return request.app.state.engine_info


@router.get("/settings", response_model=Settings)
async def get_settings(request: Request) -> Settings:
    return request.app.state.settings


@router.put("/settings", response_model=Settings)
async def put_settings(body: Settings, request: Request) -> Settings:
    state = request.app.state
    body.server = state.settings.server  # 待ち受けの設定は画面から変えない
    # MLX の serve.py を動かす Python も画面から変えない（API から任意のプログラムを起動させないため）。
    # 変えるときは設定ファイルを直接直す
    body.mlx.python = state.settings.mlx.python
    save_settings(body, state.settings_path)
    state.settings = body
    await state.replace_engine()
    return body


@router.post("/settings/test-connection", response_model=EngineInfo)
async def test_connection(body: Settings, request: Request) -> EngineInfo:
    """保存する前の入力内容で、翻訳エンジンに接続できるかを試す（MLX はモデルが見つかるかまで。起動はしない）。"""
    # 保存と同じく、API から渡された Python は使わない（任意のファイルがあるかどうかを調べさせないため）
    body.mlx.python = request.app.state.settings.mlx.python
    engine = make_engine(body)
    try:
        return await engine.info()
    finally:
        await engine.aclose()


@router.get("/events")
async def events(request: Request, last_event_id: str | None = Header(None)) -> StreamingResponse:
    last = int(last_event_id) if last_event_id and last_event_id.isdigit() else None
    return StreamingResponse(
        request.app.state.bus.subscribe(last),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
