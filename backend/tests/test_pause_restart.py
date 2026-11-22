"""一時停止・再起動後の再開・やり直しの通知・エラーの文（実装の順番9）。"""
from __future__ import annotations

import time

from app.translation.engines.base import EngineUnavailable, ModelNotLoaded
from app.translation.engines.fake import FakeEngine
from tests.test_jobs import LONG_MD, Harness


def test_pause_stops_immediately_and_resume_finishes(tmp_path):
    # 1チャンクに数秒かかる遅いエンジン
    engine = FakeEngine(delay=0.15)
    with Harness(tmp_path, engine) as h:
        h.set_chunk_tokens(400)
        doc_id = h.upload("book.md", LONG_MD.encode())
        job_id = h.start(doc_id, form="none")
        h.wait(lambda: h.job(job_id)["status"] == "running")
        time.sleep(0.3)  # 最初のチャンクを受け取っている途中
        t = time.monotonic()
        h.client.post(f"/api/jobs/{job_id}/pause")
        job = h.wait_status(job_id, "paused", timeout=3)
        assert time.monotonic() - t < 2  # 受け取り途中のチャンクを待たずに止まる
        assert job["error_message"] is None and job["done_chunks"] < job["total_chunks"]
        h.client.post(f"/api/jobs/{job_id}/resume")
        assert h.wait_status(job_id, "completed", timeout=60)["done_chunks"] == job["total_chunks"]


def test_restart_keeps_progress_and_resumes(tmp_path):
    engine = FakeEngine(delay=0.05)
    with Harness(tmp_path, engine) as h:
        h.set_chunk_tokens(100)
        doc_id = h.upload("book.md", LONG_MD.encode())
        job_id = h.start(doc_id, form="none")
        h.wait(lambda: h.job(job_id)["done_chunks"] >= 2)
    # ここでツールを終了した（with を抜けた）

    with Harness(tmp_path, FakeEngine()) as h2:
        job = h2.job(job_id)
        assert job["status"] == "paused"
        assert "ツールを終了したため一時停止しました" in job["error_message"]
        done_before = job["done_chunks"]
        assert 2 <= done_before < job["total_chunks"]
        h2.client.post(f"/api/jobs/{job_id}/resume")
        job = h2.wait_status(job_id, "completed")
        assert job["done_chunks"] == job["total_chunks"]
        items = h2.client.get(f"/api/jobs/{job_id}/translations").json()["items"]
        assert all(i["text_md"] for i in items if i["translatable"])  # 訳し漏れがない


def test_engine_error_message_tells_what_to_do(tmp_path):
    engine = FakeEngine(fail=lambda r, n: EngineUnavailable("LM Studio との通信に失敗しました（ConnectError）"))
    with Harness(tmp_path, engine) as h:
        h.app.state.settings.translation.max_retries = 0
        doc_id = h.upload("a.md", b"# A\n\nHello there.\n")
        job = h.wait_status(h.start(doc_id, form="none"), "paused")
        assert job["error_message"] == (
            "LM Studio との通信に失敗しました（ConnectError）。LM Studio を起動してサーバーを開始し、「再開」を押してください")
        row = h.client.get("/api/documents").json()["documents"][0]
        assert row["job_status"] == "paused" and row["job_error"] == job["error_message"]

    engine2 = FakeEngine(fail=lambda r, n: ModelNotLoaded("x"))
    with Harness(tmp_path / "b", engine2) as h:
        doc_id = h.upload("a.md", b"# A\n\nHello there.\n")
        job = h.wait_status(h.start(doc_id, form="none"), "paused")
        assert "モデル（plamo-3-translate-31b）を読み込んでから" in job["error_message"]


async def test_retry_callback_is_called():
    from app.parsers.markdown import MarkdownParser
    from app.translation.chunker import build_chunks
    from app.translation.tokens import TokenEstimator
    from app.translation.translator import ChunkTranslator, TranslationOptions

    calls = []

    async def no_sleep(_):
        pass

    engine = FakeEngine(fail=lambda r, n: EngineUnavailable("down") if n <= 2 else None)
    tr = ChunkTranslator(engine, TokenEstimator(), 8192, sleep=no_sleep,
                         on_retry=lambda a, m, msg, w: calls.append((a, m, msg, w)))
    chunk = build_chunks(MarkdownParser().parse_string("Hello.", "d", "x.md"), 1200)[0]
    res = await tr.translate(chunk.pieces, TranslationOptions(), [], None, None)
    assert res.pieces[0].text == "【訳】Hello."
    assert calls == [(1, 3, "down", 2), (2, 3, "down", 4)]
