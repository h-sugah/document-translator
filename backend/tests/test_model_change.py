"""ジョブを始めたときとモデルが違うときの警告（2026-11-21）。"""
from __future__ import annotations

import sqlite3

from app.db import repo
from tests.test_jobs import Harness
from tests.test_retranslate import DOC, items, tagged_engine


def set_status(tmp_path, job_id: str, status: str) -> None:
    with sqlite3.connect(tmp_path / "data" / "app.db") as c:
        repo.set_job(c, job_id, status=status)


def switch_model(h, name: str) -> None:
    h.app.state.settings.lmstudio.model = name


def test_retranslate_and_resume_warn_when_model_changed(tmp_path):
    engine, _ = tagged_engine()
    with Harness(tmp_path, engine) as h:
        doc_id = h.upload("a.md", DOC.encode())
        job_id = h.start(doc_id, form="none")
        job = h.wait_status(job_id, "completed")
        first_model = job["model"]
        bid = "s0-b0001"

        switch_model(h, "plamo-3-translate-8b")
        res = h.client.post(f"/api/jobs/{job_id}/retranslate", json={"block_ids": [bid]})
        assert res.status_code == 409
        err = res.json()["error"]
        assert err["code"] == "MODEL_CHANGED"
        assert err["detail"] == {"job_model": first_model, "current_model": "plamo-3-translate-8b"}
        assert first_model in err["message"] and "plamo-3-translate-8b" in err["message"]

        # 一時停止中のジョブの再開も同じ
        set_status(tmp_path, job_id, "paused")
        res = h.client.post(f"/api/jobs/{job_id}/resume")
        assert res.status_code == 409 and res.json()["error"]["code"] == "MODEL_CHANGED"
        assert h.client.get(f"/api/jobs/{job_id}").json()["status"] == "paused"  # 何も変わらない
        set_status(tmp_path, job_id, "completed")

        # 確かめたうえで続けるときは、allow_model_change を付ける
        res = h.client.post(f"/api/jobs/{job_id}/retranslate", json={"block_ids": [bid], "allow_model_change": True})
        assert res.status_code == 202
        h.wait_status(job_id, "completed")
        assert items(h, job_id)[bid]["status"] in ("done", "needs_review")
        assert h.client.get(f"/api/jobs/{job_id}").json()["model"] == first_model  # 始めたときのモデルのまま

        # 同じモデルに戻せば、確かめずに続けられる
        switch_model(h, first_model)
        assert h.client.post(f"/api/jobs/{job_id}/retranslate", json={"block_ids": [bid]}).status_code == 202
        h.wait_status(job_id, "completed")


def test_job_not_started_records_the_model_it_runs_with(tmp_path):
    engine, _ = tagged_engine()
    with Harness(tmp_path, engine) as h:
        switch_model(h, "plamo-3-translate-8b")
        doc_id = h.upload("a.md", DOC.encode())
        job_id = h.start(doc_id, form="none")
        assert h.wait_status(job_id, "completed")["model"] == "plamo-3-translate-8b"
