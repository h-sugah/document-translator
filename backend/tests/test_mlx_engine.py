"""MLX 版のエンジン（serve.py を起動して /v1/completions で訳す）のテスト。実際のサーバーは起動しない。"""
from __future__ import annotations

import json
import os
from pathlib import Path

import httpx
import pytest

from app.config import MLXSettings, Settings, TranslationSettings, active_model
from app.translation.engines import mlx as mlx_mod
from app.translation.engines.base import ContextExceeded, Delta, Done, EngineUnavailable, TranslateRequest
from app.translation.engines.mlx import MLXEngine, find_models

NAME = "plamo-3-translate-8b-MLX-4bit"
# untrusted_reason は Windows では確かめない（持ち主と権限の仕組みが違う。MLX 版は Mac だけで使う）
posix_only = pytest.mark.skipif(not hasattr(os, "getuid"), reason="権限の確認は Mac・Linux だけ")


def make_model(root: Path, publisher: str, name: str, model_type: str = "plamo3", serve: bool = True) -> Path:
    d = root / publisher / name
    d.mkdir(parents=True)
    (d / "config.json").write_text(json.dumps({"model_type": model_type}), encoding="utf-8")
    if serve:
        (d / "serve.py").write_text("", encoding="utf-8")
    return d


@pytest.fixture
def models_dir(tmp_path: Path) -> Path:
    root = tmp_path / "models"
    make_model(root, "pfnet", NAME)
    make_model(root, "pfnet", "plamo-3-translate-2b-MLX-4bit")
    make_model(root, "pfnet", "plamo-3-translate-8b-GGUF", serve=False)  # GGUF 版（serve.py がない）
    make_model(root, "google", "gemma-4-12b", model_type="gemma4")
    return root


@pytest.fixture
def python(tmp_path: Path) -> Path:
    p = tmp_path / "venv" / "bin" / "python"
    p.parent.mkdir(parents=True)
    p.write_text("", encoding="utf-8")
    return p


class FakeProc:
    pid = 999_999_991  # 存在しない PID

    def __init__(self):
        self.terminated = False

    def poll(self):
        return 0 if self.terminated else None

    def terminate(self):
        self.terminated = True

    def wait(self, timeout=None):
        return 0

    def kill(self):
        self.terminated = True


class FakeServer:
    """serve.py の代わり。spawn されてから /v1/models に答える。"""

    def __init__(self, served: str | None = None, completion=None):
        self.served = served  # 最初から別のものがポートで動いているとき
        self.spawned: list[tuple[list[str], dict]] = []
        self.procs: list[FakeProc] = []
        self.bodies: list[dict] = []
        self.completion = completion

    def spawn(self, cmd, cwd, env, log_path):
        self.spawned.append((cmd, env))
        self.served = env["PLAMO_MLX_SERVED_MODEL_NAME"]
        proc = FakeProc()
        self.procs.append(proc)
        return proc

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/models":
            if self.served is None or (self.procs and self.procs[-1].terminated):
                raise httpx.ConnectError("refused")
            return httpx.Response(200, json={"object": "list", "data": [{"id": self.served}]})
        if request.url.path == "/v1/completions":
            body = json.loads(request.content)
            self.bodies.append(body)
            if self.completion:
                return self.completion(body)
            sse = (
                'data: {"choices":[{"text":"会議は"}]}\n\n'
                'data: {"choices":[{"text":"月曜日です。","finish_reason":"stop"}]}\n\n'
                'data: {"choices":[],"usage":{"prompt_tokens":31,"completion_tokens":9}}\n\n'
                "data: [DONE]\n\n"
            )
            return httpx.Response(200, text=sse, headers={"content-type": "text/event-stream"})
        return httpx.Response(404)


def engine(models_dir: Path, python: Path, fake: FakeServer, tmp_path: Path, **kw) -> MLXEngine:
    cfg = MLXSettings(models_dir=str(models_dir), python=str(python), **kw)
    return MLXEngine(cfg, TranslationSettings(), transport=httpx.MockTransport(fake.handler),
                     log_dir=tmp_path / "logs", spawn=fake.spawn)


async def collect(eng: MLXEngine) -> list:
    return [ev async for ev in eng.stream(TranslateRequest(text="The meeting is on Monday."))]


def test_find_models_only_mlx_plamo(models_dir: Path):
    assert sorted(find_models(models_dir)) == ["plamo-3-translate-2b-MLX-4bit", NAME]


async def test_info_model_missing_lists_models(models_dir, python, tmp_path):
    eng = engine(models_dir, python, FakeServer(), tmp_path, model="plamo-3-translate-31b-MLX-4bit")
    info = await eng.info()
    assert info.state == "model_missing"
    assert NAME in info.available_models
    await eng.aclose()


async def test_info_without_python(models_dir, tmp_path):
    eng = engine(models_dir, tmp_path / "nothing" / "python", FakeServer(), tmp_path)
    info = await eng.info()
    assert info.state == "unavailable" and "start.command" in info.message
    await eng.aclose()


@pytest.mark.parametrize("field", ["models_dir", "model", "python"])
async def test_unknown_user_in_path_does_not_raise(field, models_dir, python, tmp_path):
    """「~/」の / を忘れても例外にしない（保存した設定でツールが起動できなくなるため）。"""
    paths = {"models_dir": str(models_dir), "model": NAME, "python": str(python)}
    paths[field] = "~no-such-user-xyz/models"
    eng = MLXEngine(MLXSettings(**paths), TranslationSettings(), log_dir=tmp_path / "logs",
                    transport=httpx.MockTransport(FakeServer().handler))
    info = await eng.info()
    assert info.state == ("unavailable" if field == "python" else "model_missing")
    assert "~no-such-user-xyz/models" in info.message
    await eng.aclose()


async def test_info_not_loaded_uses_configured_context(models_dir, python, tmp_path):
    eng = engine(models_dir, python, FakeServer(), tmp_path, context_length=12000, parallel=3)
    info = await eng.info()
    assert info.state == "not_loaded"
    assert (info.context_length, info.parallel) == (12000, 3)  # 読み込む前から分かっている値
    await eng.aclose()


async def test_stream_starts_server_and_translates(models_dir, python, tmp_path):
    fake = FakeServer()
    eng = engine(models_dir, python, fake, tmp_path, context_length=12000, parallel=3, port=8123)
    events = await collect(eng)
    assert "".join(e.text for e in events if isinstance(e, Delta)) == "会議は月曜日です。"
    done = events[-1]
    assert isinstance(done, Done) and done.finish_reason == "stop" and done.prompt_tokens == 31

    (cmd, env), = fake.spawned
    assert cmd[1].endswith("serve.py") and "--trust-remote-code" in cmd
    assert cmd[cmd.index("--port") + 1] == "8123"
    assert cmd[cmd.index("--decode-concurrency") + 1] == "3"
    assert env["PLAMO_MLX_MAX_MODEL_LEN"] == "12000"
    assert fake.bodies[0]["model"] == NAME  # 違う名前を送ると mlx-lm がダウンロードしようとする
    assert (await eng.info()).state == "ready"

    await collect(eng)
    assert len(fake.spawned) == 1  # 2回目は起動し直さない
    await eng.aclose()
    assert fake.procs[0].terminated


async def test_context_exceeded_is_recognized(models_dir, python, tmp_path):
    def too_long(_body):
        return httpx.Response(404, json={"error": "Prompt plus generation exceeds the 4096-token context limit"})

    eng = engine(models_dir, python, FakeServer(completion=too_long), tmp_path)
    with pytest.raises(ContextExceeded) as e:
        await collect(eng)
    assert e.value.n_ctx == 4096
    await eng.aclose()


async def test_same_settings_share_one_server(models_dir, python, tmp_path):
    """設定を保存するとエンジンを作り直す。モデルが同じなら、サーバーを起動し直さない。"""
    fake = FakeServer()
    old = engine(models_dir, python, fake, tmp_path)
    await collect(old)
    new = engine(models_dir, python, fake, tmp_path)
    await old.aclose()
    assert not fake.procs[0].terminated
    await collect(new)
    assert len(fake.spawned) == 1
    await new.aclose()
    assert fake.procs[0].terminated


async def test_model_change_restarts_server(models_dir, python, tmp_path):
    fake = FakeServer()
    old = engine(models_dir, python, fake, tmp_path)
    await collect(old)
    new = engine(models_dir, python, fake, tmp_path, model="plamo-3-translate-2b-MLX-4bit")
    await old.aclose()  # 古いモデルのサーバーを止める
    assert fake.procs[0].terminated
    await collect(new)
    assert fake.spawned[1][1]["PLAMO_MLX_SERVED_MODEL_NAME"] == "plamo-3-translate-2b-MLX-4bit"
    assert fake.bodies[-1]["model"] == "plamo-3-translate-2b-MLX-4bit"
    await new.aclose()


@posix_only
async def test_refuses_world_writable_serve_py(models_dir, python, tmp_path):
    """ほかの利用者が書き換えられる serve.py は起動しない。"""
    (models_dir / "pfnet" / NAME / "serve.py").chmod(0o666)
    fake = FakeServer()
    eng = engine(models_dir, python, fake, tmp_path)
    with pytest.raises(EngineUnavailable, match="安全のため"):
        await collect(eng)
    assert fake.spawned == []
    await eng.aclose()


@posix_only
def test_untrusted_reason(tmp_path):
    f = tmp_path / "x"
    f.write_text("", encoding="utf-8")
    f.chmod(0o644)
    assert mlx_mod.untrusted_reason(f) is None
    f.chmod(0o646)
    assert "だれでも書き込める" in mlx_mod.untrusted_reason(f)
    assert mlx_mod.untrusted_reason(tmp_path / "missing") is not None


async def test_port_used_by_other_program(models_dir, python, tmp_path):
    eng = engine(models_dir, python, FakeServer(served="something-else"), tmp_path)
    with pytest.raises(EngineUnavailable, match="ポート 8000"):
        await collect(eng)
    await eng.aclose()


async def test_server_that_fails_to_start(models_dir, python, tmp_path):
    class Dying(FakeServer):
        def spawn(self, cmd, cwd, env, log_path):
            log_path.parent.mkdir(parents=True, exist_ok=True)
            log_path.write_text("ModuleNotFoundError: No module named 'mlx'\n", encoding="utf-8")
            proc = FakeProc()
            proc.terminated = True
            self.procs.append(proc)
            return proc

    eng = engine(models_dir, python, Dying(), tmp_path)
    with pytest.raises(EngineUnavailable, match="No module named 'mlx'"):
        await collect(eng)
    await eng.aclose()


def test_active_model_follows_engine(monkeypatch):
    s = Settings()
    s.lmstudio.model, s.mlx.model = "plamo-3-translate-31b", NAME
    assert active_model(s) == "plamo-3-translate-31b"
    monkeypatch.setenv("DT_ENGINE", "mlx")
    assert active_model(s) == NAME


def test_settings_file_keeps_both_sections(tmp_path):
    """設定ファイルは Windows と Mac で共有する。片方で保存しても、もう片方のモデルを消さない。"""
    from app.config import load_settings, save_settings

    path = tmp_path / "settings.toml"
    s = Settings()
    s.lmstudio.model, s.mlx.model = "plamo-3-translate-31b", "plamo-3-translate-2b-MLX-4bit"
    save_settings(s, path)
    loaded = load_settings(path)
    assert (loaded.lmstudio.model, loaded.mlx.model) == ("plamo-3-translate-31b", "plamo-3-translate-2b-MLX-4bit")


def test_registry_is_empty_after_tests():
    assert mlx_mod._servers == {}
