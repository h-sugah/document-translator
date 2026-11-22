import pytest

from app.translation import translator


@pytest.fixture(autouse=True)
def _engine_kind(monkeypatch):
    """どの OS で試験しても、LM Studio を使う前提にする（MLX のテストは自分で DT_ENGINE を変える）。"""
    monkeypatch.setenv("DT_ENGINE", "lmstudio")


@pytest.fixture(autouse=True)
def _no_auto_retry(request, monkeypatch):
    """FakeEngine の訳文（「【訳】」＋英語）は「訳されていない」と判定されるため、自動の訳し直しは
    `@pytest.mark.auto_retry` を付けたテストでだけ有効にする（リクエストの数を確かめるテストが多いため）。"""
    if request.node.get_closest_marker("auto_retry") is None:
        monkeypatch.setattr(translator, "AUTO_RETRY_REASONS", set())


def pytest_configure(config):
    config.addinivalue_line("markers", "auto_retry: 要確認のブロックの自動の訳し直しを有効にする")
