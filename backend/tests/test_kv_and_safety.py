"""障害調査_コンテキスト超過.md の対策 A・B・D・E のテスト。"""
from __future__ import annotations

import asyncio
import json
from datetime import date

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.db import Database
from app.db.maintenance import check_and_backup
from app.instance import InstanceLock
from app.main import create_app
from app.models.document import default_translatable
from app.parsers.markdown import MarkdownParser
from app.translation.budget import TokenBudget
from app.translation.chunker import build_chunks
from app.translation.engines.base import KvCacheFull, TranslateRequest
from app.translation.engines.fake import FakeEngine, fake_translate
from app.translation.engines.lmstudio import LMStudioEngine
from app.translation.postprocess import quality_reasons
from app.translation.tokens import TokenEstimator
from app.translation.translator import ChunkTranslator, TranslationOptions
from tests.test_jobs import Harness


async def no_sleep(_):
    pass


# --- A：予約 -------------------------------------------------------------------

async def test_budget_limits_concurrency():
    b = TokenBudget(100)
    running, peak = 0, 0

    async def job(n):
        nonlocal running, peak
        async with b.reserve(n):
            running += 1
            peak = max(peak, running)
            await asyncio.sleep(0.01)
            running -= 1

    await asyncio.gather(*(job(40) for _ in range(6)))
    assert peak == 2 and b.used == 0 and b.active == 0
    await asyncio.gather(*(job(10) for _ in range(6)))
    assert b.max_active == 6  # 小さなリクエストは全部同時に通る


async def test_budget_lets_one_oversized_request_run_alone_and_keeps_order():
    b = TokenBudget(100)
    order = []

    async def job(name, n, hold=0.02):
        async with b.reserve(n):
            order.append(name)
            await asyncio.sleep(hold)

    await asyncio.gather(job("big", 500), job("a", 30), job("b", 30))
    assert order[0] == "big"
    # 大きなリクエストが待っている間に、後から来た小さなものが追い越さない
    order.clear()
    await asyncio.gather(job("x", 60, 0.05), job("big2", 80), job("y", 20))
    assert order == ["x", "big2", "y"]


def test_budget_shrink_has_floor_and_interval():
    b = TokenBudget(1000)
    assert b.shrink() and b.capacity == 750
    assert not b.shrink()  # 続けて同時に失敗しても、1回しか下げない
    b._last_shrink = 0
    for _ in range(10):
        b._last_shrink = 0
        b.shrink()
    assert b.capacity == 300  # 最初の 3 割より下げない


# --- B：エラーの見分け ---------------------------------------------------------------

LOG_ERROR = {"error": "Engine protocol raw completion stream returned an error: "
                      "{\"code\":500,\"message\":\"Context size has been exceeded.\",\"type\":\"server_error\"}"}


@pytest.mark.parametrize("mode", ["http", "stream"])
async def test_lmstudio_kv_full_is_recognized(mode):
    def handler(request):
        if mode == "http":
            return httpx.Response(500, json=LOG_ERROR)
        body = b'data: {"choices":[{"text":"a"}]}\n\ndata: ' + json.dumps(LOG_ERROR).encode() + b"\n\n"
        return httpx.Response(200, content=body)

    s = Settings()
    eng = LMStudioEngine(s.lmstudio, s.translation, transport=httpx.MockTransport(handler))
    with pytest.raises(KvCacheFull):
        async for _ in eng.stream(TranslateRequest(text="x")):
            pass
    await eng.aclose()


async def test_translator_shrinks_and_retries_on_kv_full():
    doc = MarkdownParser().parse_string("Hello there.", "d", "x.md")
    chunk = build_chunks(doc, 1200)[0]
    engine = FakeEngine(fail=lambda r, n: KvCacheFull("x") if n <= 2 else None)
    budget = TokenBudget(8000)
    budget_caps, retries = [], []
    tr = ChunkTranslator(engine, TokenEstimator(), 8192, sleep=no_sleep, budget=budget,
                         on_shrink=budget_caps.append, on_retry=lambda a, m, msg, w: retries.append(a))
    res = await tr.translate(chunk.pieces, TranslationOptions(), [], None, None)
    assert res.pieces[0].text == "【訳】Hello there."
    assert budget_caps == [6000] and retries == [1, 2]  # 失敗のたびに知らせ、上限を下げた（3 秒以内は1回）

    always = FakeEngine(fail=lambda r, n: KvCacheFull("x"))
    tr2 = ChunkTranslator(always, TokenEstimator(), 8192, sleep=no_sleep, budget=TokenBudget(8000))
    with pytest.raises(KvCacheFull):
        await tr2.translate(chunk.pieces, TranslationOptions(), [], None, None)


BIG_MD = "\n\n".join(
    f"# Chapter {c}\n\n" + "\n\n".join(f"Paragraph {c}.{i}. " + "Words here and there. " * 25 for i in range(6))
    for c in range(8)
)


def test_large_document_finishes_without_overflow(tmp_path):
    """実際の障害の再現：1件は収まるが、4件同時だと合計が上限を超える大きさのチャンク。"""
    engine = FakeEngine(delay=0.002, context_length=4000, parallel=4, kv_capacity=4000)
    with Harness(tmp_path, engine) as h:
        h.set_chunk_tokens(600)
        doc_id = h.upload("big.md", BIG_MD.encode())
        job = h.wait_status(h.start(doc_id, form="none"), "completed", timeout=120)
        assert job["done_chunks"] == job["total_chunks"]
        assert engine.kv_failures == 0  # 予約で待たせたので、一度も上限を超えなかった
        assert 1 <= engine.max_active < 4


def test_persistent_kv_full_pauses_with_correct_advice(tmp_path):
    engine = FakeEngine(fail=lambda r, n: KvCacheFull("Context size has been exceeded."))
    with Harness(tmp_path, engine) as h:
        import app.translation.translator as tmod

        tmod.KV_RETRY_WAIT = 0.0
        try:
            doc_id = h.upload("a.md", b"# A\n\nHello there.\n")
            job = h.wait_status(h.start(doc_id, form="none"), "paused", timeout=30)
        finally:
            tmod.KV_RETRY_WAIT = 3.0
        assert "コンテキスト長が足りません" in job["error_message"]
        assert "LM Studio を起動して" not in job["error_message"]


# --- D：構造が合わないとき・目印だけのブロック -------------------------------------------

async def test_structure_mismatch_bisects_instead_of_one_by_one():
    doc = MarkdownParser().parse_string("\n\n".join(f"Para {i}." for i in range(8)), "d", "x.md")
    chunk = build_chunks(doc, 1200)[0]
    assert len(chunk.pieces) == 8

    def tr(r):
        if r.text.count("\n\n") >= 2:  # 3 ブロック以上は構造を崩す
            return "全部まとめた一つの段落。"
        return fake_translate(r.text)

    engine = FakeEngine(translate=tr)
    res = await ChunkTranslator(engine, TokenEstimator(), 8192, sleep=no_sleep).translate(
        chunk.pieces, TranslationOptions(), [], None, None)
    assert [p.text for p in res.pieces] == [f"【訳】Para {i}." for i in range(8)]
    assert len(engine.requests) == 7  # 8 → 4,4 → 2,2,2,2（以前は 1＋8＝9 回）


def test_mark_only_blocks_are_not_translated():
    assert not default_translatable("list", "1. https://a.example.com/x\n2. https://b.example.com/y")
    assert not default_translatable("paragraph", "$E = mc^2$ <br> https://example.com")
    assert default_translatable("list", "1. See https://a.example.com/x for details")


def test_untranslated_check_ignores_masked_urls():
    src_masked = "Reference: §1§ and §2§"
    assert "untranslated" not in quality_reasons(src_masked, "参考：§1§ と §2§", [])


# --- E：二重起動の防止・起動時の検査とバックアップ --------------------------------------------

def test_instance_lock(tmp_path):
    a, b = InstanceLock(tmp_path / "app.lock"), InstanceLock(tmp_path / "app.lock")
    assert a.acquire()
    assert not b.acquire()
    a.release()
    assert b.acquire()
    b.release()


def test_second_server_on_same_data_refuses_to_start(tmp_path):
    def make():
        return create_app(config_path=tmp_path / "c.toml", data_dir=tmp_path / "data", log_dir=tmp_path / "logs",
                          engine_factory=lambda s: FakeEngine(), frontend_dist=tmp_path / "x", poll_engine=False)

    with TestClient(make(), base_url="http://localhost:8765"):
        with pytest.raises(RuntimeError, match="既に起動しています"):
            with TestClient(make(), base_url="http://localhost:8765"):
                pass
    with TestClient(make(), base_url="http://localhost:8765") as c:  # 1つ目が終われば起動できる
        body = c.get("/api/health").json()["app"]
        assert body["db_ok"] is True and body["last_backup"].startswith("app-")


def test_check_and_backup_keeps_five(tmp_path):
    db = Database(tmp_path / "data" / "app.db")
    backups = tmp_path / "backups"
    for d in range(1, 9):
        st = check_and_backup(db, backups, today=date(2026, 11, d))
        assert st.ok
    names = sorted(p.name for p in backups.glob("app-*.db"))
    assert names == [f"app-2026-11-0{d}.db" for d in range(4, 9)]
    assert check_and_backup(db, backups, today=date(2026, 11, 8)).last_backup == "app-2026-11-08.db"

    db.quick_check = lambda: (False, "Tree 11 page 427: invalid page number")  # type: ignore[method-assign]
    st = check_and_backup(db, backups, today=date(2026, 11, 9))
    assert not st.ok and "invalid page" in st.message
    assert not (backups / "app-2026-11-09.db").exists()  # 壊れているときはバックアップを作らない（良いものを消さない）
    db.close()
