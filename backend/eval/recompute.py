r"""保存した訳文から、指標を計算し直す（指標や確かめる訳語を変えたとき）（2026-11-21）。

使い方（backend フォルダーで）:
    .venv\Scripts\python.exe -m eval.recompute <結果のフォルダー> [評価に使ったデータの場所（DT_HOME）]
<case>_items.json がなければ、評価に使ったデータの場所のデータベースを読み取り専用で開いて訳文を読む。
"""
from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

from app.db import repo
from eval.cases import CASES
from eval.metrics import compute


def from_db(home: Path, filename: str) -> tuple[list[dict], list[dict]] | None:
    db = sqlite3.connect(f"file:{(home / 'data' / 'app.db').as_posix()}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    # 1回の評価では、1つの文書を1回だけ訳す
    for j in db.execute("SELECT j.id, j.document_id FROM jobs j JOIN documents d ON d.id = j.document_id"
                        " WHERE d.source_filename = ? ORDER BY j.created_at DESC LIMIT 1", (filename,)):
        rows = repo.list_translations(db, j["id"], j["document_id"], 0, 50000, None)
        items = [{"type": r["type"], "source_md": r["source_md"], "translatable": bool(r["translatable"]),
                  "text_md": r["text_md"], "status": r["status"], "review_reason": r["review_reason"]}
                 for r in rows if r["status"] is not None]
        log = home / "logs" / "jobs" / f"{j['id']}.jsonl"
        chunks = [json.loads(x) for x in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []
        return items, chunks
    return None


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    out = Path(sys.argv[1])
    home = Path(sys.argv[2]) if len(sys.argv) > 2 else None
    summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    for case in CASES:
        m = summary["cases"].get(case.name)
        if not m:
            continue
        f = out / f"{case.name}_items.json"
        if f.exists():
            data = json.loads(f.read_text(encoding="utf-8"))
            got = data["items"], data["chunks"]
        elif home:
            got = from_db(home, case.file)
        else:
            got = None
        if got is None:
            print(f"{case.name}: 訳文が見つかりません")
            continue
        new = compute(got[0], case.terms, got[1])
        m.update(new)
        print(f"{case.name}: review={new['review']} term_inconsistent={new['term_inconsistent']}")
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
