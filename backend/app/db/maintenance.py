"""起動時の検査とバックアップ（障害調査_コンテキスト超過.md の対策 E-3）。"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from app.db import Database

log = logging.getLogger("app")
KEEP_BACKUPS = 5


@dataclass
class DbStatus:
    ok: bool
    message: str
    backup_dir: str
    last_backup: str | None


def check_and_backup(db: Database, backup_dir: Path, today: date | None = None,
                     keep: int = KEEP_BACKUPS) -> DbStatus:
    """壊れていなければ、その日の最初の起動でバックアップを作り、古いものを消す（直近 keep 個を残す）。"""
    ok, message = db.quick_check()
    backups = sorted(backup_dir.glob("app-*.db")) if backup_dir.exists() else []
    if not ok:
        log.error("データベースに異常があります：%s", message)
        return DbStatus(False, message, str(backup_dir), backups[-1].name if backups else None)
    name = f"app-{(today or date.today()).isoformat()}.db"
    target = backup_dir / name
    if not target.exists():
        try:
            db.backup_to(target)
            log.info("データベースのバックアップを作りました：%s", target)
        except OSError:
            log.warning("データベースのバックアップを作れませんでした", exc_info=True)
    backups = sorted(backup_dir.glob("app-*.db"))
    for old in backups[:-keep]:
        old.unlink(missing_ok=True)
    backups = backups[-keep:]
    return DbStatus(True, "ok", str(backup_dir), backups[-1].name if backups else None)
