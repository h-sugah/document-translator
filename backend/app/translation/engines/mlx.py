"""PLaMo 3 Translate の MLX 版を使う翻訳エンジン（macOS。基本設計書 5.7.2）。

MLX 版は、モデルに同梱のコード（modeling_plamo_mlx.py）がないと動かない。LM Studio はそのコードを
動かさないため読み込めない（2026-11-21 に確認）。そこで、モデルに同梱の serve.py（mlx-lm のサーバー）を
ツールが起動し、OpenAI 互換の /v1/completions で訳す。モデルを変えたら、サーバーを起動し直す。

- サーバーは最初の翻訳で起動する（LM Studio の JIT 読み込みと同じ使い勝手）。ツールの終了で止める。
- serve.py は、入力＋出力が PLAMO_MLX_MAX_MODEL_LEN を超えると、生成の前に 404 で
  「Prompt plus generation exceeds the N-token context limit」を返す。これをコンテキスト超過とみなす。
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import signal
import subprocess
import time
from pathlib import Path
from typing import AsyncIterator, Callable

import httpx

from app.config import DEFAULT_LOG_DIR, LOCAL_HOME, MLXSettings, TranslationSettings
from app.translation.engines.base import (
    ContextExceeded,
    EngineInfo,
    EngineState,
    EngineUnavailable,
    StreamEvent,
    TranslateRequest,
)
from app.translation.engines.completions import stream_completions
from app.translation.prompt.pfml3 import PFML3PromptBuilder

log = logging.getLogger("app")

LABEL = "MLX のサーバー"
_CTX_RE = re.compile(r"exceeds the (\d+)-token context limit")


def default_python() -> Path:
    return LOCAL_HOME / "mlx-venv" / "bin" / "python"


def _expand(path: str) -> Path:
    """先頭の ~ をホームフォルダーに直す。

    「~/」の / を忘れて「~lmstudio/models」のように書くと、~ の後ろがユーザー名とみなされ、いなければ例外になる。
    設定の書き間違いでツールが起動できなくならないよう、そのときは直さずに返す（「見つかりません」と表示される）。
    """
    try:
        return Path(path).expanduser()
    except RuntimeError:
        return Path(path)


def find_models(models_dir: Path) -> dict[str, Path]:
    """models_dir の下（3階層まで）から PLaMo 3 Translate の MLX 版を探す。フォルダー名 → パス。

    LM Studio でダウンロードすると ~/.lmstudio/models/pfnet/plamo-3-translate-8b-MLX-4bit のように置かれる。
    """
    found: dict[str, Path] = {}
    if not models_dir.is_dir():
        return found
    for pattern in ("config.json", "*/config.json", "*/*/config.json", "*/*/*/config.json"):
        for cfg in sorted(models_dir.glob(pattern)):
            d = cfg.parent
            if d.name in found or not (d / "serve.py").is_file():
                continue
            try:
                if json.loads(cfg.read_text(encoding="utf-8")).get("model_type") != "plamo3":
                    continue
            except (OSError, ValueError):
                continue
            found[d.name] = d
    return found


def resolve_model(cfg: MLXSettings) -> tuple[Path | None, dict[str, Path]]:
    """設定のモデル（フォルダー名、またはフォルダーのパス）を探す。見つからなければ None。"""
    models = find_models(_expand(cfg.models_dir))
    p = _expand(cfg.model)
    if p.is_absolute():
        return (p if (p / "serve.py").is_file() else None), models
    return models.get(cfg.model), models


def _http_error(status: int, text: str) -> Exception:
    if m := _CTX_RE.search(text):
        return ContextExceeded("入力がコンテキスト長を超えました", None, int(m.group(1)))
    if status >= 500:
        return EngineUnavailable(f"{LABEL}がエラーを返しました（{status}）")
    return EngineUnavailable(f"{LABEL}がリクエストを受け付けませんでした（{status}）: {text[:200]}")


# --- サーバーのプロセス --------------------------------------------------------

Spawn = Callable[[list[str], Path, dict, Path], subprocess.Popen]


def _spawn(cmd: list[str], cwd: Path, env: dict, log_path: Path) -> subprocess.Popen:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("ab") as out:
        out.write(f"\n=== {time.strftime('%Y-%m-%d %H:%M:%S')} {' '.join(cmd)}\n".encode())
        return subprocess.Popen(cmd, cwd=cwd, env=env, stdout=out, stderr=subprocess.STDOUT,
                                stdin=subprocess.DEVNULL)


def untrusted_reason(path: Path) -> str | None:
    """起動に使うファイル・フォルダーが、ほかの利用者に書き換えられうるなら、その理由を返す。

    同じ PC のほかの利用者が作ったモデルのフォルダーや Python を、設定の変更だけで動かさないための確認。
    持ち主が自分か root で、だれでも書き込める状態（o+w）でなければ使ってよい。Windows では確かめない。
    """
    if not hasattr(os, "getuid"):
        return None
    try:
        st = path.resolve().stat()
    except OSError:
        return f"{path} を確かめられません"
    if st.st_uid not in (os.getuid(), 0):
        return f"{path} の持ち主がこの利用者ではありません"
    if st.st_mode & 0o002:
        return f"{path} はだれでも書き込める状態です"
    return None


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except (ProcessLookupError, PermissionError):
        return False


class MLXServer:
    """serve.py の1つのプロセス。同じ設定のエンジンどうしで共有する（設定を保存するたびに起動し直さないため）。"""

    def __init__(self, key: tuple, python: Path, model_dir: Path, name: str, port: int,
                 context_length: int, parallel: int, log_path: Path, spawn: Spawn = _spawn):
        self.key = key
        self.python = python
        self.model_dir = model_dir
        self.name = name
        self.port = port
        self.context_length = context_length
        self.parallel = parallel
        self.log_path = log_path
        # ツールが起動したサーバーの PID。ツールが強制終了されて残ったサーバーを、次の起動で止めるため
        self.pid_path = log_path.with_name("mlx-server.json")
        self._spawn = spawn
        self.proc: subprocess.Popen | None = None
        self.adopted_pid: int | None = None  # 前回のツールが起動し、まだ動いているサーバー
        self.starting = False
        self._lock: asyncio.Lock | None = None

    @property
    def pid_key(self) -> str:
        return json.dumps([str(k) for k in self.key])

    def died(self) -> bool:
        return self.proc is not None and self.proc.poll() is not None

    def log_tail(self, n: int = 3) -> str:
        try:
            lines = [ln.strip() for ln in self.log_path.read_text(encoding="utf-8", errors="replace").splitlines()]
        except OSError:
            return ""
        lines = [ln for ln in lines if ln and not ln.startswith("===")]
        return " / ".join(lines[-n:])

    async def probe(self, client: httpx.AsyncClient) -> str | None:
        """ポートで動いているサーバーが返すモデル名。動いていなければ None。"""
        try:
            res = await client.get("/v1/models", timeout=3.0)
            res.raise_for_status()
            data = res.json().get("data") or []
            return str(data[0].get("id", "")) if data else ""
        except (httpx.HTTPError, ValueError, AttributeError, IndexError):
            return None

    def _read_pid_file(self) -> dict:
        try:
            return json.loads(self.pid_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    async def ensure_started(self, client: httpx.AsyncClient, timeout: float) -> None:
        if self._lock is None:
            self._lock = asyncio.Lock()
        async with self._lock:
            if self.proc is not None and not self.died():
                # 自分で起動したサーバーが動いている。応答が遅いだけなら止めずに待つ
                await self._wait_ready(client, timeout)
                return
            served = await self.probe(client)
            prev = self._read_pid_file()
            prev_pid = int(prev.get("pid") or 0)
            ours = prev_pid > 0 and _pid_alive(prev_pid)
            if served is not None:
                if ours and prev.get("key") == self.pid_key and served == self.name:
                    self.adopted_pid = prev_pid  # 前回のツールが同じ設定で起動したもの：そのまま使う
                    return
                if served == self.name and not ours:
                    return  # 利用者が自分で起動した serve.py：止めずに使う
                if not ours:
                    raise EngineUnavailable(
                        f"ポート {self.port} を別のプログラム（{served or '不明'}）が使っています。"
                        "設定画面で MLX のポートを変えてください")
            if ours:
                # 前回のツールが別の設定で起動したもの、または読み込みの途中で残ったもの
                await asyncio.to_thread(_terminate_pid, prev_pid)
            await self._start(client, timeout)

    async def _start(self, client: httpx.AsyncClient, timeout: float) -> None:
        for p in (self.python, self.model_dir, self.model_dir / "serve.py"):
            if reason := untrusted_reason(p):
                raise EngineUnavailable(f"安全のため {LABEL}を起動しません（{reason}）")
        cmd = [str(self.python), str(self.model_dir / "serve.py"), "--model", str(self.model_dir),
               "--trust-remote-code", "--host", "127.0.0.1", "--port", str(self.port),
               "--decode-concurrency", str(self.parallel)]
        env = dict(os.environ, PLAMO_MLX_SERVED_MODEL_NAME=self.name,
                   PLAMO_MLX_MAX_MODEL_LEN=str(self.context_length), PYTHONUNBUFFERED="1")
        log.info("MLX のサーバーを起動します：%s（ポート %d）", self.name, self.port)
        self.starting = True
        try:
            self.proc = self._spawn(cmd, self.model_dir, env, self.log_path)
            self.pid_path.parent.mkdir(parents=True, exist_ok=True)
            self.pid_path.write_text(json.dumps({"pid": self.proc.pid, "key": self.pid_key}), encoding="utf-8")
            await self._wait_ready(client, timeout)
            log.info("MLX のサーバーが動きました：%s", self.name)
        finally:
            self.starting = False

    async def _wait_ready(self, client: httpx.AsyncClient, timeout: float) -> None:
        deadline = time.monotonic() + timeout
        while True:
            if self.died():
                raise EngineUnavailable(
                    f"{LABEL}を起動できませんでした（{self.log_tail() or '理由は不明'}）。"
                    f"詳しくは {self.log_path} を見てください")
            if await self.probe(client) == self.name:
                return
            if time.monotonic() > deadline:
                await self.stop()
                raise EngineUnavailable(f"{LABEL}が {int(timeout)} 秒たっても応答しません")
            await asyncio.sleep(0.5)

    async def stop(self) -> None:
        proc, self.proc = self.proc, None
        pid = proc.pid if proc is not None else self.adopted_pid
        self.adopted_pid = None
        if pid is None:
            return
        log.info("MLX のサーバーを止めます：%s", self.name)
        if proc is not None:
            await asyncio.to_thread(_terminate_proc, proc)
        else:
            await asyncio.to_thread(_terminate_pid, pid)
        if self._read_pid_file().get("pid") == pid:
            self.pid_path.unlink(missing_ok=True)


def _terminate_proc(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(10)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(5)


def _terminate_pid(pid: int) -> None:
    try:
        os.kill(pid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        return
    for _ in range(100):
        if not _pid_alive(pid):
            return
        time.sleep(0.1)
    try:
        os.kill(pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


# 同じ設定のサーバーを共有する（参照の数が 0 になったら止める）
_servers: dict[tuple, list] = {}


def _acquire(key: tuple, make: Callable[[], MLXServer]) -> MLXServer:
    entry = _servers.get(key)
    if entry is None:
        entry = _servers[key] = [make(), 0]
    entry[1] += 1
    return entry[0]


async def _release(server: MLXServer) -> None:
    entry = _servers.get(server.key)
    if entry is None or entry[0] is not server:
        return
    entry[1] -= 1
    if entry[1] <= 0:
        del _servers[server.key]
        await server.stop()


# --- エンジン -----------------------------------------------------------------


class MLXEngine:
    def __init__(
        self,
        cfg: MLXSettings,
        tr: TranslationSettings,
        transport: httpx.AsyncBaseTransport | None = None,
        log_dir: Path = DEFAULT_LOG_DIR,
        spawn: Spawn = _spawn,
    ):
        self.cfg = cfg
        self.tr = tr
        self.prompt = PFML3PromptBuilder()
        self.python = _expand(cfg.python) if cfg.python else default_python()
        self.log_path = log_dir / "mlx-server.log"
        self._spawn = spawn
        self.server: MLXServer | None = None
        self._client = httpx.AsyncClient(
            base_url=f"http://127.0.0.1:{cfg.port}",
            timeout=httpx.Timeout(10.0, connect=cfg.connect_timeout_sec),
            transport=transport,
        )
        # 作った時点でサーバーを確保する。設定を保存すると新しいエンジンを作ってから古いほうを閉じるので、
        # モデルが同じならサーバーを止めずに引き継げる
        model_dir, _ = resolve_model(cfg)
        if model_dir is not None:
            self._server_for(model_dir)

    def _info(self, state: EngineState, message: str, models: list[str]) -> EngineInfo:
        # コンテキスト長と並列数はツールがサーバーに渡す値なので、読み込む前から分かっている
        return EngineInfo(state=state, model=self.cfg.model, context_length=self.cfg.context_length,
                          parallel=self.cfg.parallel, message=message, available_models=models)

    def _server_for(self, model_dir: Path) -> MLXServer:
        key = (str(self.python), str(model_dir), self.cfg.port, self.cfg.context_length, self.cfg.parallel)
        if self.server is not None and self.server.key == key:
            return self.server
        if self.server is not None:
            # モデルのフォルダーが変わった（ほとんど起きない）。古いほうは close のときに手放す
            asyncio.get_running_loop().create_task(_release(self.server))
        self.server = _acquire(key, lambda: MLXServer(
            key, self.python, model_dir, model_dir.name, self.cfg.port, self.cfg.context_length,
            self.cfg.parallel, self.log_path, self._spawn))
        return self.server

    async def info(self) -> EngineInfo:
        model_dir, models = resolve_model(self.cfg)
        keys = list(models)
        if model_dir is None:
            return self._info("model_missing",
                              f"{self.cfg.models_dir} に MLX 版のモデル {self.cfg.model} が見つかりません", keys)
        if not self.python.exists():
            return self._info("unavailable",
                              f"MLX 版を動かす Python が見つかりません（{self.python}）。"
                              "start.command で起動し直すと用意されます", keys)
        srv = self._server_for(model_dir)
        if srv.starting:
            return self._info("not_loaded", f"{self.cfg.model} を読み込んでいます", keys)
        served = await srv.probe(self._client)
        if served == srv.name:
            return self._info("ready", "接続中", keys)
        if srv.died():
            return self._info("unavailable", f"{LABEL}が止まりました（{srv.log_tail() or '理由は不明'}）", keys)
        return self._info("not_loaded",
                          f"{self.cfg.model} は読み込まれていません（最初の翻訳で自動的に読み込まれます）", keys)

    async def stream(self, req: TranslateRequest) -> AsyncIterator[StreamEvent]:
        model_dir, _ = resolve_model(self.cfg)
        if model_dir is None:
            raise EngineUnavailable(f"MLX 版のモデル {self.cfg.model} が見つかりません")
        if not self.python.exists():
            raise EngineUnavailable(f"MLX 版を動かす Python が見つかりません（{self.python}）")
        srv = self._server_for(model_dir)
        await srv.ensure_started(self._client, self.cfg.load_timeout_sec)
        body = {
            "model": srv.name,  # 違う名前を送ると、mlx-lm はその名前のモデルをダウンロードしようとする
            "prompt": self.prompt.build(req),
            "max_tokens": req.max_tokens,
            "temperature": 0,
            "stop": self.prompt.stop,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        timeout = httpx.Timeout(self.cfg.idle_timeout_sec, connect=self.cfg.connect_timeout_sec)
        try:
            async for ev in stream_completions(self._client, body, timeout, _http_error, LABEL):
                yield ev
        except EngineUnavailable as e:
            if srv.died():
                raise EngineUnavailable(
                    f"{LABEL}が止まりました（{srv.log_tail() or '理由は不明'}）。"
                    "メモリが足りないときは、小さいモデルにするか、並列数を減らしてください") from e
            raise

    async def aclose(self) -> None:
        await self._client.aclose()
        if self.server is not None:
            server, self.server = self.server, None
            await _release(server)
