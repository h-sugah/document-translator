"""画面を必要なときだけビルドする（build_ui.py、2026-12-26）。npm は実行しない。"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import build_ui  # noqa: E402

TSC = "tsc.cmd" if sys.platform == "win32" else "tsc"


class Npm:
    """npm の代わり。install は tsc を、build は dist/index.html を作る。"""

    def __init__(self, frontend: Path, fail: str = ""):
        self.frontend, self.fail, self.calls = frontend, fail, []

    def __call__(self, args: list[str]) -> int:
        self.calls.append(args[-1])
        if args[-1] == self.fail:
            return 1
        out = self.frontend / ("node_modules/.bin/" + TSC if args[-1] == "install" else "dist/index.html")
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text("built", encoding="utf-8")
        return 0


@pytest.fixture
def frontend(tmp_path: Path) -> Path:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.tsx").write_text("one", encoding="utf-8")
    (tmp_path / "package.json").write_text("{}", encoding="utf-8")
    (tmp_path / "package-lock.json").write_text("{}", encoding="utf-8")
    return tmp_path


def test_builds_once_then_skips(frontend):
    npm = Npm(frontend)
    assert build_ui.ensure_built(frontend, npm) == 0
    assert build_ui.ensure_built(frontend, npm) == 0
    assert npm.calls == ["install", "build"]


def test_rebuilds_when_synced_source_keeps_an_old_date(frontend):
    npm = Npm(frontend)
    build_ui.ensure_built(frontend, npm)
    f = frontend / "src" / "a.tsx"
    f.write_text("two", encoding="utf-8")
    os.utime(f, (1, 1))  # 同期で届いたファイルは、ビルドより前の日時のことがある
    npm.calls.clear()
    assert build_ui.ensure_built(frontend, npm) == 0
    assert npm.calls == ["build"]


def test_dist_without_stamp_is_rebuilt(frontend):
    """この仕組みを入れる前に作った dist は、新しいかどうか分からないので作り直す。"""
    npm = Npm(frontend)
    npm(["install"]), npm(["run", "build"])
    npm.calls.clear()
    assert build_ui.ensure_built(frontend, npm) == 0
    assert npm.calls == ["build"]


def test_lock_file_change_does_not_rebuild_but_package_json_installs(frontend):
    npm = Npm(frontend)
    build_ui.ensure_built(frontend, npm)
    npm.calls.clear()
    (frontend / "package-lock.json").write_text('{"x":1}', encoding="utf-8")
    build_ui.ensure_built(frontend, npm)
    assert npm.calls == []
    (frontend / "package.json").write_text('{"x":1}', encoding="utf-8")
    build_ui.ensure_built(frontend, npm)
    assert npm.calls == ["install", "build"]


def test_failure_keeps_old_screen_but_fails_without_one(frontend):
    assert build_ui.ensure_built(frontend, Npm(frontend, fail="build")) == 1  # 画面がまだない
    build_ui.ensure_built(frontend, Npm(frontend))
    (frontend / "src" / "a.tsx").write_text("two", encoding="utf-8")
    assert build_ui.ensure_built(frontend, Npm(frontend, fail="build")) == 0  # 前の画面で起動を続ける
    npm = Npm(frontend)
    build_ui.ensure_built(frontend, npm)
    assert npm.calls == ["build"]  # 次の起動でやり直す
