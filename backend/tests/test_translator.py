"""チャンクの翻訳と文書全体の翻訳（FakeEngine と、LM Studio の応答の模擬）。"""
import json
from pathlib import Path

import httpx
import pytest

from app.config import Settings
from app.exporters.markdown import export_markdown
from app.parsers import parse_file
from app.parsers.markdown import MarkdownParser
from app.translation.chunker import build_chunks
from app.translation.document import translate_document
from app.translation.engines.base import ContextExceeded, EngineUnavailable, TranslateRequest
from app.translation.engines.fake import FakeEngine, fake_translate
from app.translation.engines.lmstudio import LMStudioEngine
from app.translation.tokens import TokenEstimator
from app.translation.translator import ChunkTranslator, TranslationOptions

FIXTURES = Path(__file__).parent / "fixtures"


async def no_sleep(_):
    pass


def translator(engine, n_ctx=8192):
    return ChunkTranslator(engine, TokenEstimator(), n_ctx, sleep=no_sleep)


def doc_of(md: str):
    return MarkdownParser().parse_string(md, "d", "x.md")


# --- 文書全体 ----------------------------------------------------------------

async def test_translate_sample_document_with_fake_engine():
    doc = parse_file(FIXTURES / "sample.md", "d", "sample.md")
    engine = FakeEngine()
    res = await translate_document(doc, engine, TranslationOptions(form="none"))
    out = export_markdown(doc, res.blocks)
    assert "# 【訳】Getting Started" in out
    assert "```bash\npip install document-translator\n```" in out  # コードは訳さない
    assert "$E = mc^2$" in out and "§" not in out  # 目印は元に戻る
    assert "すでに日本語で書かれた段落は、そのまま残します。" in out
    assert "[docs]: https://example.com/docs" in out
    assert "`--model`" in out and "|---|---|" in out
    # 文書名と章名が context に入る
    assert "文書：Getting Started" in engine.requests[0].context
    assert all(b.status in ("done", "needs_review") for b in res.blocks.values())


async def test_history_is_passed_between_chunks():
    doc = doc_of("\n\n".join(f"Paragraph {i}. " + "word " * 300 for i in range(3)))
    engine = FakeEngine()
    await translate_document(doc, engine, TranslationOptions(form="none"), chunk_tokens=200)
    assert engine.requests[0].history == []
    assert engine.requests[1].history[0][0].startswith("Paragraph 0.")


async def test_auto_form_detects_then_fixes_form():
    doc = doc_of("\n\n".join(f"Sentence number {i} is here. Another one. And more." for i in range(4)))
    polite_out = "これは文です。次の文です。さらに文です。"
    engine = FakeEngine(translate=lambda r: "\n\n".join([polite_out] * len(r.text.split("\n\n"))))
    res = await translate_document(doc, engine, TranslationOptions(form="auto"), chunk_tokens=30)
    assert res.form == "polite"
    assert engine.requests[0].form is None
    assert all(r.form == "polite" for r in engine.requests[1:])


async def test_auto_form_retranslates_mismatched_first_chunk():
    doc = doc_of("\n\n".join(f"Para {i}. " + "Text here. " * 30 for i in range(3)))
    calls = []

    def tr(r: TranslateRequest) -> str:
        calls.append(r.form)
        n = len(r.text.split("\n\n"))
        if r.form is None:  # 最初は文体がまじる
            return "\n\n".join(["これはペンです。本です。机です。あれは椅子だ。"] * n)
        return "\n\n".join(["これは訳だ。訳である。訳した。"] * n)

    res = await translate_document(doc, FakeEngine(translate=tr), TranslationOptions(form="auto"), chunk_tokens=100)
    assert res.form == "polite"
    # polite が 3/4 で決まり、plain が混ざる割合（25%）は 30% 未満なので訳し直さない
    assert calls.count(None) == 1


async def test_auto_form_retranslates_when_mismatch_is_large():
    doc = doc_of("\n\n".join(f"Para {i}. " + "Text here. " * 30 for i in range(3)))
    calls = []

    def tr(r: TranslateRequest) -> str:
        calls.append(r.form)
        n = len(r.text.split("\n\n"))
        if r.form is None:  # 7/10 が polite（判定できる）、3/10 が plain（30%：訳し直す）
            return "\n\n".join(["猫です。犬です。鳥です。馬です。牛です。豚です。羊です。高い山だ。長い川だ。広い海だ。"] * n)
        return "\n\n".join(["これは訳です。訳します。"] * n)

    res = await translate_document(doc, FakeEngine(translate=tr), TranslationOptions(form="auto"), chunk_tokens=100)
    assert res.form == "polite"
    # 1つ目（文体なし）→ 1つ目を polite で訳し直す → 2つ目・3つ目は polite
    assert calls == [None, "polite", "polite", "polite"]
    assert res.blocks["s0-b0000"].text == "これは訳です。訳します。"


# --- チャンクの翻訳の失敗処理 ----------------------------------------------------

async def test_structure_mismatch_falls_back_to_one_by_one():
    doc = doc_of("Para A.\n\nPara B.\n\nPara C.")
    chunk = build_chunks(doc, 1200)[0]

    def tr(r):
        if "\n\n" in r.text:
            return "全部まとめた一つの段落。"  # 構造が崩れた
        return "訳：" + r.text

    engine = FakeEngine(translate=tr)
    res = await translator(engine).translate(chunk.pieces, TranslationOptions(), [], None, None)
    assert [p.text for p in res.pieces] == ["訳：Para A.", "訳：Para B.", "訳：Para C."]
    assert len(engine.requests) == 4
    # 1つずつ訳すときも、直前の訳文を履歴に入れる
    assert engine.requests[2].history[-1] == ("Para A.", "訳：Para A.")


async def test_context_exceeded_splits_chunk():
    doc = doc_of("\n\n".join(f"Para {i}." for i in range(4)))
    chunk = build_chunks(doc, 1200)[0]
    engine = FakeEngine(
        fail=lambda r, n: ContextExceeded("too long", 9000, 8192) if r.text.count("\n\n") >= 2 else None
    )
    res = await translator(engine).translate(chunk.pieces, TranslationOptions(), [], None, None)
    assert [p.text for p in res.pieces] == [f"【訳】Para {i}." for i in range(4)]
    assert res.requests == 2


async def test_loop_in_single_piece_is_marked():
    doc = doc_of("Short.")
    chunk = build_chunks(doc, 1200)[0]
    engine = FakeEngine(translate=lambda r: "同じ文をくり返しています。ずっと同じです。" * 30)
    res = await translator(engine).translate(chunk.pieces, TranslationOptions(), [], None, None)
    assert res.pieces[0].error == "loop"


async def test_unavailable_is_retried_then_raised():
    doc = doc_of("Hello.")
    chunk = build_chunks(doc, 1200)[0]
    engine = FakeEngine(fail=lambda r, n: EngineUnavailable("down") if n <= 2 else None)
    res = await translator(engine).translate(chunk.pieces, TranslationOptions(), [], None, None)
    assert res.pieces[0].text == "【訳】Hello."

    always = FakeEngine(fail=lambda r, n: EngineUnavailable("down"))
    with pytest.raises(EngineUnavailable):
        await translator(always).translate(chunk.pieces, TranslationOptions(), [], None, None)
    assert len(always.requests) == 4  # 最初の1回 ＋ やり直し3回


def test_fake_translate_keeps_structure():
    src = "# T\n\n- a\n- b\n\n| A | B |\n|---|---|\n| 1 | 2 |"
    assert fake_translate(src) == "# 【訳】T\n\n- 【訳】a\n- 【訳】b\n\n| 【訳】A | B |\n|---|---|\n| 【訳】1 | 2 |"


# --- LM Studio の応答の扱い -------------------------------------------------------

def sse(*objs) -> bytes:
    return "".join(f"data: {json.dumps(o, ensure_ascii=False)}\n\n" for o in objs).encode() + b"data: [DONE]\n\n"


async def test_lmstudio_stream_parses_deltas_and_usage():
    seen = {}

    def handler(request: httpx.Request):
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, content=sse(
            {"choices": [{"text": "会議は"}]},
            {"choices": [{"text": "月曜日です。", "finish_reason": "stop"}]},
            {"choices": [], "usage": {"prompt_tokens": 25, "completion_tokens": 8}},
        ))

    s = Settings()
    eng = LMStudioEngine(s.lmstudio, s.translation, transport=httpx.MockTransport(handler))
    events = [e async for e in eng.stream(TranslateRequest(text="The meeting is Monday.", form="polite"))]
    await eng.aclose()
    assert "".join(e.text for e in events[:-1]) == "会議は月曜日です。"
    assert (events[-1].finish_reason, events[-1].prompt_tokens) == ("stop", 25)
    body = seen["body"]
    assert body["temperature"] == 0 and body["stop"] == ["<|plamo:tag|>", "<|plamo:bos|>"]
    assert body["prompt"].endswith("<|plamo:key|>form<|plamo:val|>polite<|plamo:msg|>")
    assert not body["prompt"].startswith("<|plamo:bos|>")  # 文頭トークンは LM Studio が付ける


async def test_lmstudio_context_error_from_poc_response():
    # PoC で実際に返ってきたエラーの本文
    body = {"error": "Engine protocol completeRawText request returned 400: {\"error\":{\"code\":400,"
            "\"message\":\"request (8568 tokens) exceeds the available context size (8192 tokens), try increasing it\","
            "\"type\":\"exceed_context_size_error\",\"n_prompt_tokens\":8568,\"n_ctx\":8192}}"}
    s = Settings()
    eng = LMStudioEngine(s.lmstudio, s.translation,
                         transport=httpx.MockTransport(lambda r: httpx.Response(400, json=body)))
    with pytest.raises(ContextExceeded) as e:
        async for _ in eng.stream(TranslateRequest(text="x")):
            pass
    await eng.aclose()
    assert (e.value.prompt_tokens, e.value.n_ctx) == (8568, 8192)


async def test_lmstudio_connection_error():
    def handler(request):
        raise httpx.ConnectError("refused", request=request)

    s = Settings()
    eng = LMStudioEngine(s.lmstudio, s.translation, transport=httpx.MockTransport(handler))
    with pytest.raises(EngineUnavailable):
        async for _ in eng.stream(TranslateRequest(text="x")):
            pass
    await eng.aclose()


# --- 要確認のブロックの自動の訳し直し（翻訳の質の改善 D、2026-11-21） --------------------

LONG_B = "Paragraph B explains how the relay forwards every message to the upstream server."


@pytest.mark.auto_retry
async def test_flagged_piece_is_retried_alone_and_better_result_kept():
    doc = doc_of(f"Para A.\n\n{LONG_B}")
    chunk = build_chunks(doc, 1200)[0]

    def tr(r):
        if "\n\n" in r.text:  # まとめて訳すと、2つ目が英語のまま
            return "訳：Para A。\n\n" + LONG_B
        return "中継は、すべてのメッセージを上流のサーバーへ転送する方法を説明しています。"

    engine = FakeEngine(translate=tr)
    res = await translator(engine).translate(chunk.pieces, TranslationOptions(), [("h", "履歴")], None, None)
    assert res.pieces[1].text.startswith("中継は")
    assert res.pieces[1].reasons == [] and res.pieces[1].retried
    assert res.requests == 2
    # まとめて訳したブロックは、直前のブロックの対訳を履歴にして訳し直す（履歴の数は history_pairs まで）
    assert engine.requests[1].history == [("Para A.", "訳：Para A。")]


@pytest.mark.auto_retry
async def test_solo_piece_is_retried_without_history_and_worse_result_dropped():
    doc = doc_of(LONG_B)
    chunk = build_chunks(doc, 1200)[0]
    engine = FakeEngine(translate=lambda r: LONG_B)  # 何度訳しても英語のまま
    res = await translator(engine).translate(chunk.pieces, TranslationOptions(), [("h", "履歴")], None, None)
    assert res.pieces[0].reasons == ["untranslated"] and not res.pieces[0].retried
    assert res.requests == 2
    assert engine.requests[1].history == []


@pytest.mark.auto_retry
async def test_good_pieces_are_not_retried():
    doc = doc_of("Para A.\n\nPara B.")
    chunk = build_chunks(doc, 1200)[0]
    engine = FakeEngine()
    res = await translator(engine).translate(chunk.pieces, TranslationOptions(), [], None, None)
    assert res.requests == 1 and not any(p.retried for p in res.pieces)
