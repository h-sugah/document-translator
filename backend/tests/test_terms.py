"""用語の候補の取り出しと訳語の案（翻訳の質の改善 A、2026-11-21）。"""
from app.translation.engines.fake import FakeEngine
from app.translation.terms import extract_terms, suggest_translations

TEXTS = [
    "The relay sends failed messages to the dead-letter queue. Enable Multi-Factor Authentication (MFA) first.",
    "Messages in the dead-letter queue are kept for a week. Alice said the dead-letter queue was full.",
    "Ask Alice before you purge the dead-letter queue. Alice owns the clearance program.",
    "The clearance program ends in May, and the clearance program covers every store.",
    "\"Drink me,\" said the bottle. (Automated) The clearance program was a success.",
]


def test_extracts_repeated_terms_and_skips_noise():
    got = {t.source: t for t in extract_terms(TEXTS)}
    assert "dead-letter queue" in got and got["dead-letter queue"].count == 4
    assert "dead-letter" not in got  # 長い候補に含まれる
    assert got["Multi-Factor Authentication"].kind == "acronym"
    assert got["Alice"].kind == "name"
    assert "clearance program" in got
    assert "Drink" not in got and "Automated" not in got  # 引用符・かっこの直後は名前とみなさない


def test_code_and_urls_are_ignored():
    texts = ["Run `Foo Bar` and `Foo Bar` and see https://Example.com/Foo-Bar twice https://Example.com/Foo-Bar"] * 3
    assert extract_terms(texts) == []


async def test_suggest_translations_parses_list_and_falls_back():
    def tr(r):
        if r.text.startswith("- "):
            return "- デッドレターキュー\n- アリス"
        return "訳：" + r.text + "。"

    engine = FakeEngine(translate=tr)
    got = await suggest_translations(engine, ["dead-letter queue", "Alice"], "ja", None, "技術文書")
    assert [(g.source, g.target) for g in got] == [("dead-letter queue", "デッドレターキュー"), ("Alice", "アリス")]
    assert engine.requests[0].context == "技術文書"

    bad = FakeEngine(translate=lambda r: "- 一つだけ" if r.text.startswith("- ") else "アリス")
    got = await suggest_translations(bad, ["dead-letter queue", "Alice"], "ja", None, None)
    assert [g.target for g in got] == ["アリス", "アリス"] and len(bad.requests) == 3


def test_terms_api(tmp_path):
    from tests.test_jobs import Harness

    md = "# Guide\n\n" + "\n\n".join(TEXTS) + "\n\n# Other\n\nThe Blue Widget and the Blue Widget again."
    engine = FakeEngine(translate=lambda r: "\n".join(f"- 訳{i}" for i, _ in enumerate(r.text.splitlines())))
    with Harness(tmp_path, engine) as h:
        doc_id = h.upload("g.md", md.encode())
        res = h.client.post(f"/api/documents/{doc_id}/terms", json={"sections": [0], "context": "技術文書"})
        assert res.status_code == 200, res.text
        items = res.json()["items"]
        assert {"source": "dead-letter queue", "target": "訳0", "count": 4, "kind": "phrase"} in items
        assert all(i["source"] != "Blue Widget" for i in items)  # 範囲外の章
        assert all(i["target"] for i in items)
        res = h.client.post(f"/api/documents/{doc_id}/terms", json={"translate": False})
        assert any(i["source"] == "Blue Widget" for i in res.json()["items"])
        assert all(i["target"] == "" for i in res.json()["items"])


async def test_english_suggestions_are_retried_then_blanked():
    # 訳語の案が英語のままなら1語で訳し直し、それでも英語なら空にする（名前はそのまま）（2026-11-21）
    def tr(r):
        if r.text.startswith("- "):
            return "- RelayKit\n- service\n- dead-letter"
        return {"service": "サービス"}.get(r.text, r.text)

    engine = FakeEngine(translate=tr)
    got = await suggest_translations(engine, ["RelayKit", "service", "dead-letter"], "ja", None, None,
                                     keep_as_is={"RelayKit"})
    assert [(g.source, g.target) for g in got] == [("RelayKit", "RelayKit"), ("service", "サービス"),
                                                   ("dead-letter", "")]
    assert [r.text for r in engine.requests[1:]] == ["service", "dead-letter"]


def test_pick_sample_covers_terms_in_order():
    from app.translation.terms import pick_sample

    texts = ["Intro without terms but long enough to count as a paragraph here.",
             "The dead-letter queue holds failed messages for later inspection by operators.",
             "| dead-letter queue | Alice |",
             "Alice owns the clearance program and reviews the dead-letter queue weekly."]
    got = pick_sample(texts, ["dead-letter queue", "Alice", "clearance program"])
    assert got == texts[3]  # 1つの段落で3語とも含まれる。表は使わない
    assert pick_sample(texts, ["nothing"]) == ""


async def test_sample_translation_is_used_as_history():
    from app.translation.engines.base import GlossaryEntry  # noqa: F401

    def tr(r):
        if r.text.startswith("- "):
            return "- セルフアテンション"
        return "見本の訳。"

    engine = FakeEngine(translate=tr)
    got = await suggest_translations(engine, ["self-attention"], "ja", None, "論文", sample="Self-attention is used.")
    assert got[0].target == "セルフアテンション"
    assert engine.requests[0].text == "Self-attention is used."
    assert engine.requests[1].history == [("Self-attention is used.", "見本の訳。")]
