"""土台（実装の順番1）のテスト：設定、DB、LM Studio の状態、セキュリティ。"""
from __future__ import annotations

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings, load_settings
from app.main import create_app
from app.translation.engines.lmstudio import LMStudioEngine

LOADED = {
    "models": [
        {
            "type": "llm",
            "key": "plamo-3-translate-31b",
            "loaded_instances": [{"id": "x", "config": {"context_length": 8192, "parallel": 4}}],
        },
        {"type": "llm", "key": "other-model", "loaded_instances": []},
        {"type": "embedding", "key": "embed", "loaded_instances": []},
    ]
}


def lmstudio_transport(payload: dict | None, status: int = 200) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/v1/models"
        if payload is None:
            raise httpx.ConnectError("refused", request=request)
        return httpx.Response(status, json=payload)

    return httpx.MockTransport(handler)


def make_client(tmp_path, payload) -> TestClient:
    app = create_app(
        config_path=tmp_path / "config" / "settings.toml",
        data_dir=tmp_path / "data",
        log_dir=tmp_path / "logs",
        engine_factory=lambda s: LMStudioEngine(
            s.lmstudio, s.translation, transport=lmstudio_transport(payload)
        ),
        frontend_dist=tmp_path / "no-dist",
        poll_engine=False,
    )
    return TestClient(app, base_url="http://localhost:8765")


# --- 設定 ---------------------------------------------------------------

def test_settings_file_is_created_with_defaults(tmp_path):
    path = tmp_path / "settings.toml"
    s = load_settings(path)
    assert path.exists()
    assert s.server.port == 8765
    assert s.translation.default_form == "auto"
    assert load_settings(path) == s


def test_local_home_follows_env(monkeypatch, tmp_path):
    import app.config as config

    monkeypatch.setenv("DT_HOME", str(tmp_path / "home"))
    assert config._local_home() == tmp_path / "home"
    monkeypatch.delenv("DT_HOME")
    # %LOCALAPPDATA% は使わない（パッケージ化されたアプリからの振り替えを避ける）
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "user"))
    monkeypatch.setenv("HOME", str(tmp_path / "user"))
    assert config._local_home() == tmp_path / "user" / ".document-translator"


# --- LM Studio の状態 ----------------------------------------------------

@pytest.mark.parametrize(
    "payload,state,ctx",
    [
        (LOADED, "ready", 8192),
        ({"models": [{"type": "llm", "key": "plamo-3-translate-31b", "loaded_instances": []}]},
         "not_loaded", 8192),
        ({"models": [{"type": "llm", "key": "other", "loaded_instances": []}]}, "model_missing", 8192),
        (None, "unavailable", 8192),
    ],
)
async def test_engine_states(payload, state, ctx):
    s = Settings()
    engine = LMStudioEngine(s.lmstudio, s.translation, transport=lmstudio_transport(payload))
    info = await engine.info()
    await engine.aclose()
    assert info.state == state
    assert info.context_length == ctx
    assert info.parallel == 4


async def test_engine_reads_loaded_config():
    payload = {"models": [{"type": "llm", "key": "plamo-3-translate-31b",
                           "loaded_instances": [{"config": {"context_length": 16384, "parallel": 2}}]}]}
    s = Settings()
    engine = LMStudioEngine(s.lmstudio, s.translation, transport=lmstudio_transport(payload))
    info = await engine.info()
    await engine.aclose()
    assert (info.state, info.context_length, info.parallel) == ("ready", 16384, 2)
    assert info.available_models == ["plamo-3-translate-31b"]


# --- API ----------------------------------------------------------------

def test_health(tmp_path):
    with make_client(tmp_path, LOADED) as client:
        res = client.get("/api/health")
        assert res.status_code == 200
        body = res.json()
        assert body["app"]["db_schema"] == 3
        assert body["app"]["data_dir"] == str(tmp_path / "data")
        assert (tmp_path / "data" / "app.db").exists()
        assert body["engine"]["state"] == "ready"
        assert body["engine"]["available_models"] == ["plamo-3-translate-31b", "other-model"]


def test_health_when_lmstudio_down(tmp_path):
    with make_client(tmp_path, None) as client:
        body = client.get("/api/health").json()
        assert body["engine"]["state"] == "unavailable"
        assert "LM Studio" in body["engine"]["message"]


def test_settings_roundtrip_keeps_server_section(tmp_path):
    with make_client(tmp_path, LOADED) as client:
        s = client.get("/api/settings").json()
        s["translation"]["chunk_tokens"] = 900
        s["server"]["port"] = 9999  # 画面からは変えられない
        res = client.put("/api/settings", json=s)
        assert res.status_code == 200
        again = client.get("/api/settings").json()
        assert again["translation"]["chunk_tokens"] == 900
        assert again["server"]["port"] == 8765
    assert load_settings(tmp_path / "config" / "settings.toml").translation.chunk_tokens == 900


def test_settings_validation(tmp_path):
    with make_client(tmp_path, LOADED) as client:
        s = client.get("/api/settings").json()
        s["translation"]["chunk_tokens"] = 10
        assert client.put("/api/settings", json=s).status_code == 422


# --- セキュリティ ----------------------------------------------------------

def test_rejects_foreign_host(tmp_path):
    with make_client(tmp_path, LOADED) as client:
        res = client.get("/api/health", headers={"host": "evil.example.com"})
        assert res.status_code == 403


def test_rejects_foreign_origin_on_write(tmp_path):
    with make_client(tmp_path, LOADED) as client:
        s = client.get("/api/settings").json()
        res = client.put("/api/settings", json=s, headers={"origin": "https://evil.example.com"})
        assert res.status_code == 403
        res = client.put("/api/settings", json=s, headers={"origin": "http://localhost:5173"})
        assert res.status_code == 200


def test_security_headers_forbid_framing(tmp_path):
    with make_client(tmp_path, LOADED) as client:
        for res in (client.get("/api/health"), client.get("/api/health", headers={"host": "evil.example.com"})):
            assert res.headers["x-frame-options"] == "DENY"
            assert "frame-ancestors 'none'" in res.headers["content-security-policy"]
            assert res.headers["x-content-type-options"] == "nosniff"


def test_settings_cannot_change_mlx_python(tmp_path):
    with make_client(tmp_path, LOADED) as client:
        s = client.get("/api/settings").json()
        s["mlx"]["python"] = "/tmp/evil/python"  # API からは任意のプログラムを指定させない
        s["mlx"]["context_length"] = 8192
        assert client.put("/api/settings", json=s).status_code == 200
        again = client.get("/api/settings").json()
        assert again["mlx"]["python"] == ""
        assert again["mlx"]["context_length"] == 8192


def test_connection_test_ignores_mlx_python(tmp_path, monkeypatch):
    used = []

    def fake_make_engine(s: Settings) -> LMStudioEngine:
        used.append(s.mlx)
        return LMStudioEngine(s.lmstudio, s.translation, transport=lmstudio_transport(LOADED))

    monkeypatch.setattr("app.api.system.make_engine", fake_make_engine)
    with make_client(tmp_path, LOADED) as client:
        s = client.get("/api/settings").json()
        s["mlx"]["python"] = "/etc/hosts"  # ファイルがあるかどうかを調べさせない
        s["mlx"]["models_dir"] = "/tmp/models"
        assert client.post("/api/settings/test-connection", json=s).status_code == 200
    assert used[0].python == ""
    assert used[0].models_dir == "/tmp/models"  # ほかの項目は、入力中の値で試す


def test_upload_options_cannot_override_limits(tmp_path):
    with make_client(tmp_path, LOADED) as client:
        st = client.app.state
        from app.api.documents import _parse_options
        from app.parsers import ParseOptions

        base = ParseOptions(epub_max_entries=5000, epub_max_uncompressed_mb=500)
        o = _parse_options(base, '{"epub_max_uncompressed_mb": 999999, "epub_max_entries": 10, "section_pages": 20}')
        assert (o.epub_max_entries, o.epub_max_uncompressed_mb, o.section_pages) == (5000, 500, 20)

        files = {"file": ("a.md", b"# Title\n\nHello.\n", "text/markdown")}
        for bad in ("{not json", "[1]", '{"section_pages": "many"}', '{"section_pages": 0}'):
            res = client.post("/api/documents", files=files, data={"options": bad})
            assert res.status_code == 400, bad
            assert res.json()["error"]["code"] == "INVALID_REQUEST"
        res = client.post("/api/documents", files=files, data={"options": '{"section_pages": 5}'})
        assert res.status_code == 202
        assert st is client.app.state
