"""部分再翻訳・手動修正・元に戻す（実装の順番7）。"""
from __future__ import annotations

from app.translation.engines.fake import FakeEngine, fake_translate
from tests.test_jobs import LONG_MD, Harness

DOC = "# Title\n\nFirst paragraph here.\n\nSecond paragraph here.\n\nThird paragraph here.\n\nFourth paragraph here.\n"


def tagged_engine():
    """何回目のリクエストか分かる訳文を返す（form を指定されたら文末を変える）。"""
    calls = {"n": 0}

    def tr(r):
        calls["n"] += 1
        return fake_translate(r.text, r.form).replace("【訳】", f"【訳{calls['n']}】")

    return FakeEngine(translate=tr), calls


def items(h, job_id):
    return {i["block_id"]: i for i in h.client.get(f"/api/jobs/{job_id}/translations").json()["items"]}


def test_edit_and_undo(tmp_path):
    engine, _ = tagged_engine()
    with Harness(tmp_path, engine) as h:
        doc_id = h.upload("a.md", DOC.encode())
        job_id = h.start(doc_id, form="none")
        h.wait_status(job_id, "completed")
        bid = "s0-b0001"
        before = items(h, job_id)[bid]

        res = h.client.patch(f"/api/jobs/{job_id}/translations/{bid}", json={"text_md": "手で直した訳文。"})
        assert res.status_code == 200
        assert res.json() == {"block_id": bid, "text_md": "手で直した訳文。", "status": "edited",
                              "review_reason": None, "edit_count": 1}
        h.client.patch(f"/api/jobs/{job_id}/translations/{bid}", json={"text_md": "二回目の修正。"})
        assert items(h, job_id)[bid]["edit_count"] == 2
        assert "二回目の修正。" in h.client.get(f"/api/jobs/{job_id}/export?format=md").text

        undo = h.client.post(f"/api/jobs/{job_id}/translations/{bid}/undo").json()
        assert undo["text_md"] == "手で直した訳文。" and undo["status"] == "edited" and undo["edit_count"] == 1
        undo = h.client.post(f"/api/jobs/{job_id}/translations/{bid}/undo").json()
        assert undo["text_md"] == before["text_md"] and undo["status"] == before["status"]
        res = h.client.post(f"/api/jobs/{job_id}/translations/{bid}/undo")
        assert res.status_code == 400 and res.json()["error"]["code"] == "NOTHING_TO_UNDO"

        assert h.client.patch(f"/api/jobs/{job_id}/translations/{bid}", json={"text_md": "  "}).status_code == 400
        assert h.client.patch(f"/api/jobs/{job_id}/translations/nope", json={"text_md": "x"}).status_code == 404


def test_retranslate_selected_blocks_with_options(tmp_path):
    engine, calls = tagged_engine()
    with Harness(tmp_path, engine) as h:
        doc_id = h.upload("a.md", DOC.encode())
        job_id = h.start(doc_id, form="none")
        job = h.wait_status(job_id, "completed")
        old = items(h, job_id)
        n_before = calls["n"]

        res = h.client.post(f"/api/jobs/{job_id}/retranslate", json={
            "block_ids": ["s0-b0002", "s0-b0003"],
            "options": {"form": "polite", "context": "テスト用の文脈", "glossary": [{"source": "Second", "target": "第二"}]},
        })
        assert res.status_code == 202 and res.json() == {"chunks": 1, "blocks": 2}
        done = h.wait_status(job_id, "completed")
        assert done["total_chunks"] == job["total_chunks"] + 1

        new = items(h, job_id)
        for bid in ("s0-b0002", "s0-b0003"):
            assert new[bid]["text_md"] != old[bid]["text_md"] and new[bid]["text_md"].endswith("です。")
        for bid in ("s0-b0000", "s0-b0001", "s0-b0004"):
            assert new[bid]["text_md"] == old[bid]["text_md"]  # 選ばなかったブロックはそのまま

        req = engine.requests[n_before]
        assert req.form == "polite"
        assert "テスト用の文脈" in req.context
        assert [g.source for g in req.glossary] == ["Second"]
        # 直前のブロック（First paragraph）が履歴に入る
        assert req.history and req.history[-1][0] == "First paragraph here."


def test_retranslate_splits_non_contiguous_blocks(tmp_path):
    engine, _ = tagged_engine()
    with Harness(tmp_path, engine) as h:
        doc_id = h.upload("a.md", DOC.encode())
        job_id = h.start(doc_id, form="none")
        h.wait_status(job_id, "completed")
        res = h.client.post(f"/api/jobs/{job_id}/retranslate", json={"block_ids": ["s0-b0001", "s0-b0003"]})
        assert res.json() == {"chunks": 2, "blocks": 2}  # 間に訳すブロックがあるので2つに分ける
        h.wait_status(job_id, "completed")


def test_edited_blocks_are_protected(tmp_path):
    engine, _ = tagged_engine()
    with Harness(tmp_path, engine) as h:
        doc_id = h.upload("a.md", DOC.encode())
        job_id = h.start(doc_id, form="none")
        h.wait_status(job_id, "completed")
        bid = "s0-b0002"
        h.client.patch(f"/api/jobs/{job_id}/translations/{bid}", json={"text_md": "手で直した。"})

        res = h.client.post(f"/api/jobs/{job_id}/retranslate", json={"block_ids": [bid]})
        assert res.status_code == 400 and res.json()["error"]["code"] == "NOTHING_TO_TRANSLATE"

        res = h.client.post(f"/api/jobs/{job_id}/retranslate", json={"block_ids": [bid], "overwrite_edited": True})
        assert res.status_code == 202
        h.wait_status(job_id, "completed")
        it = items(h, job_id)[bid]
        assert it["status"] == "done" and it["text_md"] != "手で直した。"


def test_busy_job_rejects_edit_and_retranslate(tmp_path):
    with Harness(tmp_path, FakeEngine(delay=0.05)) as h:
        h.set_chunk_tokens(100)
        doc_id = h.upload("book.md", LONG_MD.encode())
        job_id = h.start(doc_id, form="none")
        h.wait(lambda: h.job(job_id)["status"] == "running")
        res = h.client.post(f"/api/jobs/{job_id}/retranslate", json={"block_ids": ["s0-b0001"]})
        assert res.status_code == 409 and res.json()["error"]["code"] == "JOB_BUSY"
        res = h.client.patch(f"/api/jobs/{job_id}/translations/s0-b0001", json={"text_md": "x"})
        assert res.status_code == 409
        h.client.post(f"/api/jobs/{job_id}/cancel")
        h.wait_status(job_id, "canceled")

        # 中止したジョブでも部分再翻訳はでき、終わったら「中止」の状態に戻る
        res = h.client.post(f"/api/jobs/{job_id}/retranslate", json={"block_ids": ["s0-b0001"]})
        assert res.status_code == 202
        h.wait(lambda: items(h, job_id)["s0-b0001"]["text_md"] is not None)
        assert h.wait_status(job_id, "canceled")["status"] == "canceled"
        # 中止で残っていた未翻訳のチャンクは、部分再翻訳では実行しない
        assert items(h, job_id)["s5-b0003"]["status"] == "pending"
