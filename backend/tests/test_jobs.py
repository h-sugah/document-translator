"""文書の取り込みからジョブの実行まで（FakeEngine を使い、LM Studio なしで試験する）。"""
from __future__ import annotations

import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.db import Database, repo
from app.main import create_app
from app.translation.engines.base import EngineUnavailable
from app.translation.engines.fake import FakeEngine

FIXTURES = Path(__file__).parent / "fixtures"
LONG_MD = "\n\n".join(
    f"# Chapter {c}\n\n" + "\n\n".join(f"Paragraph {c}.{i}. " + "Some words here. " * 12 for i in range(4))
    for c in range(6)
)


class Harness:
    def __init__(self, tmp_path, engine: FakeEngine):
        self.engine = engine
        self.app = create_app(
            config_path=tmp_path / "config" / "settings.toml",
            data_dir=tmp_path / "data",
            log_dir=tmp_path / "logs",
            engine_factory=lambda s: engine,
            frontend_dist=tmp_path / "no-dist",
            poll_engine=False,
        )
        self.client = TestClient(self.app, base_url="http://localhost:8765")

    def __enter__(self):
        self.client.__enter__()
        return self

    def __exit__(self, *a):
        self.client.__exit__(*a)

    def upload(self, name: str, content: bytes) -> str:
        res = self.client.post("/api/documents", files={"file": (name, content)})
        assert res.status_code == 202, res.text
        doc_id = res.json()["id"]
        self.wait(lambda: self.client.get(f"/api/documents/{doc_id}").json()["status"] != "parsing")
        return doc_id

    def start(self, doc_id: str, **options) -> str:
        res = self.client.post("/api/jobs", json={"document_id": doc_id, "options": options})
        assert res.status_code == 201, res.text
        return res.json()["id"]

    def job(self, job_id: str) -> dict:
        return self.client.get(f"/api/jobs/{job_id}").json()

    def wait_status(self, job_id: str, *statuses: str, timeout: float = 20) -> dict:
        self.wait(lambda: self.job(job_id)["status"] in statuses, timeout)
        return self.job(job_id)

    @staticmethod
    def wait(cond, timeout: float = 20) -> None:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if cond():
                return
            time.sleep(0.02)
        raise AssertionError("時間内に条件を満たしませんでした")

    def set_chunk_tokens(self, n: int) -> None:
        s = self.client.get("/api/settings").json()
        s["translation"]["chunk_tokens"] = n
        assert self.client.put("/api/settings", json=s).status_code == 200


def test_upload_translate_and_export(tmp_path):
    with Harness(tmp_path, FakeEngine()) as h:
        doc_id = h.upload("sample.md", (FIXTURES / "sample.md").read_bytes())
        doc = h.client.get(f"/api/documents/{doc_id}").json()
        assert doc["status"] == "ready" and doc["title"] == "Getting Started"
        assert [s["title"] for s in doc["sections"]] == ["Getting Started", "Configuration"]
        assert doc["estimated_seconds"] > 0

        job_id = h.start(doc_id, form="none")
        job = h.wait_status(job_id, "completed")
        assert job["done_chunks"] == job["total_chunks"] >= 1

        items = h.client.get(f"/api/jobs/{job_id}/translations").json()["items"]
        heading = next(i for i in items if i["type"] == "heading")
        assert heading["text_md"] == "# 【訳】Getting Started" and heading["status"] == "done"
        code = next(i for i in items if i["type"] == "code")
        assert code["text_md"] is None  # 訳さないブロック

        out = h.client.get(f"/api/jobs/{job_id}/export?format=md")
        assert out.status_code == 200
        assert "sample_ja.md" in out.headers["content-disposition"]
        assert "# 【訳】Getting Started" in out.text and "```bash" in out.text
        txt = h.client.get(f"/api/jobs/{job_id}/export?format=txt")
        assert txt.headers["content-type"].startswith("text/plain")
        assert "sample_ja.txt" in txt.headers["content-disposition"]
        assert txt.text.startswith("【訳】Getting Started\n\n") and "```" not in txt.text
        html = h.client.get(f"/api/jobs/{job_id}/export?format=html")
        assert html.headers["content-type"].startswith("text/html")
        assert "sample_ja.html" in html.headers["content-disposition"] and "【訳】Getting Started" in html.text
        bi = h.client.get(f"/api/jobs/{job_id}/export?format=md&bilingual=true")
        assert "sample_ja_bilingual.md" in bi.headers["content-disposition"]
        assert bi.text.startswith("---\ntitle: Sample Guide") and "> # Getting Started\n\n# 【訳】Getting Started" in bi.text
        z = h.client.get(f"/api/jobs/{job_id}/export?format=html&bilingual=true&split=true")
        assert z.headers["content-type"] == "application/zip"
        assert "sample_ja_bilingual.zip" in z.headers["content-disposition"]
        assert h.client.get(f"/api/jobs/{job_id}/export?format=docx").status_code == 422

        listing = h.client.get("/api/documents").json()["documents"]
        assert listing[0]["job_status"] == "completed"


def test_pdf_and_epub_end_to_end(tmp_path):
    from tests.factories import make_epub, make_pdf, make_scanned_pdf

    with Harness(tmp_path, FakeEngine()) as h:
        pdf_id = h.upload("paper.pdf", make_pdf(tmp_path / "paper.pdf").read_bytes())
        doc = h.client.get(f"/api/documents/{pdf_id}").json()
        assert doc["status"] == "ready" and doc["source_format"] == "pdf"
        assert [s["title"] for s in doc["sections"]] == ["1 Introduction", "2 Method", "3 Results"]
        assert doc["sections"][0]["pages"] == [1, 1]
        job = h.wait_status(h.start(pdf_id, form="none"), "completed")
        out = h.client.get(f"/api/jobs/{job['id']}/export?format=md").text
        assert "# 【訳】1 Introduction" in out and "[図]" in out
        assert "[1] A. Author." in out  # 参考文献は訳さない

        epub_id = h.upload("book.epub", make_epub(tmp_path / "book.epub").read_bytes())
        job = h.wait_status(h.start(epub_id, form="none"), "completed")
        out = h.client.get(f"/api/jobs/{job['id']}/export?format=md").text
        assert "# 【訳】Chapter One" in out and "【訳】Built in 1902" in out

        scan_id = h.upload("scan.pdf", make_scanned_pdf(tmp_path / "scan.pdf").read_bytes())
        doc = h.client.get(f"/api/documents/{scan_id}").json()
        assert doc["status"] == "failed" and "文字を取り出せません" in doc["error_message"]


def test_paste_text(tmp_path):
    with Harness(tmp_path, FakeEngine()) as h:
        res = h.client.post("/api/documents", json={"text": "Hello world.\n\nSecond paragraph."})
        assert res.status_code == 202 and res.json()["status"] == "ready"
        doc = h.client.get(f"/api/documents/{res.json()['id']}").json()
        assert doc["title"] == "Hello world."


def test_parallel_parts_and_section_range(tmp_path):
    engine = FakeEngine(delay=0.01)
    with Harness(tmp_path, engine) as h:
        h.set_chunk_tokens(100)
        doc_id = h.upload("book.md", LONG_MD.encode())
        job_id = h.start(doc_id, form="none")
        job = h.wait_status(job_id, "completed")
        assert job["total_chunks"] >= 8
        assert engine.max_active >= 2  # 区間が並列に処理された
        # 同じ区間の2つ目以降のチャンクには、直前のチャンクが履歴として入る
        assert any(r.history for r in engine.requests)

        # 章を選んで翻訳する
        sections = h.client.get(f"/api/documents/{doc_id}").json()["sections"]
        res = h.client.post("/api/jobs", json={"document_id": doc_id, "range": {"sections": [sections[0]["index"]]}})
        job2 = h.wait_status(res.json()["id"], "completed")
        assert job2["total_chunks"] < job["total_chunks"]


def test_auto_form_is_detected_before_parallel_work(tmp_path):
    def tr(r):  # 見出しは見出しのまま、段落は です・ます調 で返す
        return "\n\n".join("# 見出し" if p.startswith("#") else "これは訳文です。説明します。確認しましょう。"
                           for p in r.text.split("\n\n"))

    engine = FakeEngine(translate=tr, delay=0.005)
    with Harness(tmp_path, engine) as h:
        h.set_chunk_tokens(100)
        doc_id = h.upload("book.md", LONG_MD.encode())
        job = h.wait_status(h.start(doc_id, form="auto"), "completed")
        assert job["detected_form"] == "polite"
        assert engine.requests[0].form is None
        assert all(r.form == "polite" for r in engine.requests[1:])
        # 区間の最初のチャンクも、文体の判定に使った最初のチャンクを履歴として受け取る
        first_src = engine.requests[0].text
        assert all(r.history for r in engine.requests[1:])
        assert sum(1 for r in engine.requests[1:] if r.history[-1][0] == first_src) >= 1


def test_engine_failure_pauses_and_resume_completes(tmp_path):
    down = {"on": True}
    engine = FakeEngine(fail=lambda r, n: EngineUnavailable("down") if down["on"] else None)
    with Harness(tmp_path, engine) as h:
        # やり直しの待ち時間を短くする
        doc_id = h.upload("a.md", b"# A\n\nHello there.\n")
        h.app.state.settings.translation.max_retries = 0
        job_id = h.start(doc_id, form="none")
        job = h.wait_status(job_id, "paused")
        assert "down" in job["error_message"]
        down["on"] = False
        assert h.client.post(f"/api/jobs/{job_id}/resume").status_code == 200
        assert h.wait_status(job_id, "completed")["error_message"] is None


def test_pause_resume_and_cancel(tmp_path):
    engine = FakeEngine(delay=0.02)
    with Harness(tmp_path, engine) as h:
        h.set_chunk_tokens(100)
        doc_id = h.upload("book.md", LONG_MD.encode())
        job_id = h.start(doc_id, form="none")
        h.wait(lambda: h.job(job_id)["done_chunks"] >= 1)
        h.client.post(f"/api/jobs/{job_id}/pause")
        paused = h.wait_status(job_id, "paused")
        assert paused["done_chunks"] < paused["total_chunks"]
        h.client.post(f"/api/jobs/{job_id}/resume")
        assert h.wait_status(job_id, "completed")["done_chunks"] == paused["total_chunks"]

        job2 = h.start(doc_id, form="none")
        h.wait(lambda: h.job(job2)["status"] == "running")
        h.client.post(f"/api/jobs/{job2}/cancel")
        assert h.wait_status(job2, "canceled")["status"] == "canceled"


def test_jobs_run_one_at_a_time(tmp_path):
    engine = FakeEngine(delay=0.01)
    with Harness(tmp_path, engine) as h:
        doc_id = h.upload("a.md", b"# A\n\n" + b"Text. " * 50)
        j1, j2 = h.start(doc_id, form="none"), h.start(doc_id, form="none")
        assert h.job(j2)["status"] == "queued"
        h.wait_status(j2, "completed")
        assert h.job(j1)["status"] == "completed"


def test_errors_and_delete(tmp_path):
    with Harness(tmp_path, FakeEngine()) as h:
        res = h.client.post("/api/documents", files={"file": ("a.docx", b"PK...")})
        assert res.status_code == 400 and res.json()["error"]["code"] == "UNSUPPORTED_FORMAT"
        assert h.client.get("/api/jobs/nope").json()["error"]["code"] == "NOT_FOUND"

        doc_id = h.upload("a.md", "すでに日本語の文書です。".encode())
        res = h.client.post("/api/jobs", json={"document_id": doc_id})
        assert res.json()["error"]["code"] == "NOTHING_TO_TRANSLATE"

        assert h.client.delete(f"/api/documents/{doc_id}").status_code == 204
        assert h.client.get(f"/api/documents/{doc_id}").status_code == 404
        assert not list((tmp_path / "data" / "uploads").iterdir())


def test_recover_after_restart(tmp_path):
    db = Database(tmp_path / "app.db")
    db.call(lambda c: c.execute(
        "INSERT INTO documents (id, title, source_format, source_filename, stored_path, created_at)"
        " VALUES ('d', 't', 'md', 'a.md', '', 'x')"))
    for jid, st in (("j1", "running"), ("j2", "queued")):
        db.call(lambda c, jid=jid, st=st: c.execute(
            "INSERT INTO jobs (id, document_id, status, options_json, model, created_at, updated_at)"
            " VALUES (?, 'd', ?, '{}', 'm', ?, 'x')", (jid, st, jid)))
    db.call(lambda c: c.execute(
        "INSERT INTO chunks (id, job_id, part_index, seq, block_ids_json, kind, status, src_tokens_est, updated_at)"
        " VALUES ('c', 'j1', 0, 0, '[]', 'normal', 'running', 1, 'x')"))
    assert db.call(repo.recover_after_restart) == ["j2"]
    assert db.query("SELECT status FROM jobs WHERE id = 'j1'")[0]["status"] == "paused"
    assert db.query("SELECT status FROM chunks WHERE id = 'c'")[0]["status"] == "pending"


async def test_event_bus_replays_history_for_first_connection():
    import asyncio

    from app.events import EventBus

    bus = EventBus()
    bus.publish("chunk.started", {"job_id": "j1", "chunk_id": "c1"})
    bus.publish("chunk.started", {"job_id": "j2", "chunk_id": "c2"})
    gen = bus.subscribe(0, predicate=lambda ev: ev.data.get("job_id") == "j1", keepalive_sec=0.05)
    assert await gen.__anext__() == ": connected\n\n"
    got = await asyncio.wait_for(gen.__anext__(), 1)
    assert '"chunk_id": "c1"' in got
    assert await asyncio.wait_for(gen.__anext__(), 1) == ": keepalive\n\n"  # j2 のイベントは送らない
    await gen.aclose()


@pytest.mark.parametrize("pred_job,expected", [("j1", 1), ("j2", 0)])
async def test_event_bus_filters_by_job(pred_job, expected):
    import asyncio

    from app.events import EventBus

    bus = EventBus()
    gen = bus.subscribe(predicate=lambda ev: ev.data.get("job_id") == pred_job, keepalive_sec=0.05)
    assert await gen.__anext__() == ": connected\n\n"
    bus.publish("job.progress", {"job_id": "j1"})
    got = await asyncio.wait_for(gen.__anext__(), 1)
    assert got.startswith("id: 1\nevent: job.progress") if expected else got == ": keepalive\n\n"
    await gen.aclose()
