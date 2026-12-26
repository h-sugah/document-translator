"""必要なときだけ画面（frontend/dist）をビルドする。start.bat と start.command が起動のたびに呼ぶ。

以前は dist がないときだけビルドしていた。dist は PC ごとに作る（同期しない）ため、ほかの PC で直した画面の
元ファイルが同期で届いても、古い画面のまま動き続けた（2026-12-26）。そこで、元ファイルの中身から計算した値を
ビルドのときに dist に残し、起動のたびに比べる。同期ソフトは元の日時を保つので、日時では判断できない。

標準ライブラリだけで動く（backend/.venv の Python で実行する）。
"""
from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Callable

FRONTEND = Path(__file__).resolve().parents[1] / "frontend"
# package-lock.json は npm install が PC ごとに書き換えることがあるため、含めない
SOURCES = ("src", "public", "index.html", "package.json", "tsconfig.json", "vite.config.ts")
IGNORED = {".DS_Store", "Thumbs.db", "desktop.ini"}

Run = Callable[[list[str]], int]


def _digest(root: Path, files: list[Path]) -> str:
    h = hashlib.sha256()
    for f in files:
        h.update(f.relative_to(root).as_posix().encode("utf-8") + b"\0")
        h.update(hashlib.sha256(f.read_bytes()).digest())
    return h.hexdigest()


def source_digest(frontend: Path) -> str:
    files: list[Path] = []
    for name in SOURCES:
        p = frontend / name
        found = p.rglob("*") if p.is_dir() else [p]
        files += [f for f in found if f.is_file() and f.name not in IGNORED]
    return _digest(frontend, sorted(files, key=lambda f: f.relative_to(frontend).as_posix()))


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="ascii").strip()
    except (OSError, UnicodeDecodeError):
        return None


def needs_install(frontend: Path) -> bool:
    """npm install が要るか。ほかの PC から届いた node_modules は .bin がなかったり、ほかの OS 用だったりする。"""
    tsc = "tsc.cmd" if sys.platform == "win32" else "tsc"
    if not (frontend / "node_modules" / ".bin" / tsc).exists():
        return True
    done = _read(frontend / "node_modules" / ".deps-stamp")
    return done is not None and done != _digest(frontend, [frontend / "package.json"])


def _npm(frontend: Path) -> Run | None:
    npm = shutil.which("npm")  # Windows では npm.cmd
    if npm is None:
        return None
    return lambda args: subprocess.run([npm, *args], cwd=frontend).returncode


def ensure_built(frontend: Path = FRONTEND, run: Run | None = None) -> int:
    """画面が古ければビルドする。戻り値は終了コード（0：使える画面がある）。"""
    index, stamp = frontend / "dist" / "index.html", frontend / "dist" / ".build-stamp"
    digest = source_digest(frontend)
    if index.is_file() and _read(stamp) == digest:
        return 0

    def give_up(reason: str) -> int:
        if index.is_file():  # 古い画面でも動くので、起動は続ける
            print(f"[注意] 画面を新しくできませんでした。前の画面のまま起動します：{reason}", flush=True)
            return 0
        print(f"[エラー] 画面をビルドできませんでした：{reason}", flush=True)
        return 1

    print("[準備] 画面が新しくなったので、ビルドします…" if index.is_file() else "[準備] 画面をビルドします…", flush=True)
    run = run or _npm(frontend)
    if run is None:
        return give_up("Node.js（npm）が見つかりません。https://nodejs.org/ からインストールしてください")
    if needs_install(frontend) and run(["install"]) != 0:
        return give_up("npm install に失敗しました")
    if run(["run", "build"]) != 0 or not index.is_file():
        return give_up("npm run build に失敗しました")
    (frontend / "node_modules" / ".deps-stamp").write_text(
        _digest(frontend, [frontend / "package.json"]), encoding="ascii")
    stamp.write_text(digest, encoding="ascii")
    return 0


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(errors="replace")  # type: ignore[union-attr]
    sys.exit(ensure_built())
