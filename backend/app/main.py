"""アプリの起動（基本設計書 2.1）。API、画面の配信、翻訳エンジン（LM Studio／MLX）の監視を1つのプロセスで受け持つ。"""
from __future__ import annotations

import asyncio
import contextlib
import logging
from contextlib import asynccontextmanager
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Callable

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api import documents, jobs, system
from app.api.errors import ApiError
from app.jobs.manager import JobManager
from app.config import (
    DEFAULT_CONFIG_PATH,
    DEFAULT_DATA_DIR,
    DEFAULT_LOG_DIR,
    FRONTEND_DIST,
    Settings,
    load_settings,
)
from app.db import Database
from app.db.maintenance import check_and_backup
from app.instance import InstanceLock
from app.events import EventBus
from app.security import LocalOnlyMiddleware
from app.translation.engines.base import TranslationEngine
from app.translation.engines.factory import engine_label, make_engine

log = logging.getLogger("app")
ENGINE_POLL_SEC = 10.0

EngineFactory = Callable[[Settings], TranslationEngine]


def _default_engine_factory(s: Settings) -> TranslationEngine:
    return make_engine(s)


def _setup_logging(log_dir: Path) -> None:
    log_dir.mkdir(parents=True, exist_ok=True)
    if any(isinstance(h, RotatingFileHandler) for h in log.handlers):
        return
    handler = RotatingFileHandler(
        log_dir / "app.log", maxBytes=10 * 1024 * 1024, backupCount=5, encoding="utf-8"
    )
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    log.addHandler(handler)
    log.setLevel(logging.INFO)


def create_app(
    config_path: Path = DEFAULT_CONFIG_PATH,
    data_dir: Path = DEFAULT_DATA_DIR,
    log_dir: Path = DEFAULT_LOG_DIR,
    engine_factory: EngineFactory = _default_engine_factory,
    frontend_dist: Path = FRONTEND_DIST,
    poll_engine: bool = True,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        _setup_logging(log_dir)
        st = app.state
        st.settings_path = config_path
        st.data_dir = data_dir
        st.settings = load_settings(config_path)
        # 1つのデータを2つのサーバーが同時に使わないようにする（データベースに触れる前に確かめる）
        lock = InstanceLock(data_dir / "app.lock")
        if not lock.acquire():
            msg = f"Document Translator は既に起動しています（データ：{data_dir}）。ブラウザーで開いてください"
            log.error(msg)
            raise RuntimeError(msg)
        st.db = Database(data_dir / "app.db")
        st.db_status = await asyncio.to_thread(check_and_backup, st.db, data_dir.parent / "backups")
        st.bus = EventBus()
        st.engine = engine_factory(st.settings)
        st.engine_info = await st.engine.info()

        async def refresh_engine() -> None:
            info = await st.engine.info()
            if info.model_dump() != st.engine_info.model_dump():
                log.info("%s の状態: %s (%s)", engine_label(), info.state, info.message)
                st.bus.publish("engine.status", info.model_dump())
            st.engine_info = info

        async def replace_engine() -> None:
            old = st.engine
            st.engine = engine_factory(st.settings)
            await old.aclose()
            await refresh_engine()

        st.refresh_engine = refresh_engine
        st.replace_engine = replace_engine

        async def poll() -> None:
            while True:
                await asyncio.sleep(ENGINE_POLL_SEC)
                with contextlib.suppress(Exception):
                    await refresh_engine()

        task = asyncio.create_task(poll()) if poll_engine else None
        st.background = set()
        st.jobs = JobManager(st, log_dir)
        await st.jobs.start()
        log.info("起動しました（%s: %s）", engine_label(), st.engine_info.state)
        try:
            yield
        finally:
            await st.jobs.stop()
            for t in list(st.background):
                t.cancel()
            if task:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
            await st.engine.aclose()
            st.db.close()
            lock.release()

    app = FastAPI(title="Document Translator", lifespan=lifespan)
    app.add_middleware(LocalOnlyMiddleware)
    app.include_router(system.router)
    app.include_router(documents.router)
    app.include_router(jobs.router)

    @app.exception_handler(ApiError)
    async def api_error(_: Request, exc: ApiError):
        return JSONResponse({"error": exc.detail}, status_code=exc.status_code)

    # ビルド済みの画面を配信する（開発中は Vite の開発サーバーを使う）
    if (frontend_dist / "index.html").exists():
        app.mount("/assets", StaticFiles(directory=frontend_dist / "assets"), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        async def spa(path: str):
            if path.startswith("api/"):
                raise HTTPException(status_code=404)
            file = (frontend_dist / path).resolve()
            if path and file.is_file() and frontend_dist.resolve() in file.parents:
                return FileResponse(file)
            return FileResponse(frontend_dist / "index.html")

    return app


app = create_app()
