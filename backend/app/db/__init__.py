"""SQLite の接続とスキーマの初期化（基本設計書 4.2）。"""
from __future__ import annotations

import asyncio
import sqlite3
import threading
from pathlib import Path
from typing import Any, Callable, TypeVar

SCHEMA_VERSION = 3
_SCHEMA_SQL = (Path(__file__).parent / "schema.sql").read_text(encoding="utf-8")

T = TypeVar("T")


class Database:
    """1本の接続をロックで守って使う。重い処理は run() でスレッドに逃がす。"""

    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA foreign_keys=ON")
            self._migrate()

    def _migrate(self) -> None:
        version = self._conn.execute("PRAGMA user_version").fetchone()[0]
        if version < 1:
            self._conn.executescript(_SCHEMA_SQL)
            self._conn.execute("PRAGMA user_version = 1")
        if version < 2:
            # チャンクの中身（目印に置き換えた原文）と結果を持つ。再開のときにそのまま使う
            self._conn.execute("ALTER TABLE chunks ADD COLUMN pieces_json TEXT NOT NULL DEFAULT '[]'")
            self._conn.execute("ALTER TABLE chunks ADD COLUMN result_json TEXT")
            self._conn.execute("PRAGMA user_version = 2")
        if version < 3:
            # 部分再翻訳：チャンクごとのオプション（文体・文脈・用語・編集済みを上書きするか）
            self._conn.execute("ALTER TABLE chunks ADD COLUMN options_json TEXT")
            # 元に戻す：編集する前の状態と要確認の理由
            self._conn.execute("ALTER TABLE edits ADD COLUMN before_status TEXT")
            self._conn.execute("ALTER TABLE edits ADD COLUMN before_reason TEXT")
            self._conn.execute("PRAGMA user_version = 3")
        self._conn.commit()

    @property
    def schema_version(self) -> int:
        with self._lock:
            return self._conn.execute("PRAGMA user_version").fetchone()[0]

    def call(self, fn: Callable[[sqlite3.Connection], T]) -> T:
        """接続を使う関数をロックの中で実行し、終わったらコミットする。"""
        with self._lock:
            try:
                result = fn(self._conn)
                self._conn.commit()
                return result
            except Exception:
                self._conn.rollback()
                raise

    async def run(self, fn: Callable[[sqlite3.Connection], T]) -> T:
        return await asyncio.to_thread(self.call, fn)

    def quick_check(self) -> tuple[bool, str]:
        """データベースが壊れていないかを調べる（PRAGMA quick_check）。"""
        try:
            rows = self.call(lambda c: c.execute("PRAGMA quick_check").fetchall())
        except sqlite3.DatabaseError as e:
            return False, str(e)
        msgs = [r[0] for r in rows]
        return msgs == ["ok"], "ok" if msgs == ["ok"] else "; ".join(msgs[:3])

    def backup_to(self, path: Path) -> None:
        """書き込み中でも一貫した状態のコピーを作る（SQLite のバックアップ機能）。"""
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        dst = sqlite3.connect(tmp)
        try:
            with self._lock:
                self._conn.backup(dst)
        finally:
            dst.close()
        tmp.replace(path)

    def query(self, sql: str, params: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
        return self.call(lambda c: c.execute(sql, params).fetchall())

    def close(self) -> None:
        with self._lock:
            self._conn.close()
