from app.translation.engines.base import GlossaryEntry, TranslateRequest
from app.translation.postprocess import assign_blocks, clean, detect_loop, quality_reasons
from app.translation.prompt.pfml3 import PFML3PromptBuilder, filter_glossary
from app.translation.style import decide_form, detect_form, mismatch_ratio

B = PFML3PromptBuilder()


# --- プロンプト -------------------------------------------------------------

def test_basic_prompt_matches_readme_format():
    p = B.build(TranslateRequest(text="The meeting has been rescheduled."))
    assert p == (
        "<|plamo:tag|>dataset<|plamo:msg|>translation"
        "<|plamo:tag|>input<|plamo:msg|>The meeting has been rescheduled."
        "<|plamo:tag|>output<|plamo:key|>lang<|plamo:val|>ja<|plamo:msg|>"
    )


def test_full_prompt_order():
    req = TranslateRequest(
        text="Open the dashboard.",
        source_lang="en",
        form="polite",
        context="Docs",
        history=[("Hi.", "こんにちは。")],
        glossary=[GlossaryEntry(source="dashboard", target="管理画面"),
                  GlossaryEntry(source="build", target="ビルド")],
    )
    p = B.build(req)
    order = [p.index(x) for x in ["dataset", "context", "Hi.", "glossary", "Open the", "form"]]
    assert order == sorted(order)
    assert "<|plamo:index|>dashboard<|plamo:item|>管理画面" in p
    assert "build" not in p  # 原文に出てこない用語は入れない
    assert p.endswith("<|plamo:key|>lang<|plamo:val|>ja<|plamo:key|>form<|plamo:val|>polite<|plamo:msg|>")
    assert "<|plamo:tag|>input<|plamo:key|>lang<|plamo:val|>en<|plamo:msg|>Open" in p


def test_form_only_for_japanese_and_special_tokens_stripped():
    p = B.build(TranslateRequest(text="x <|plamo:tag|> y", target_lang="en", form="plain"))
    assert "form" not in p
    assert "x  y" in p


def test_glossary_matching():
    g = [GlossaryEntry(source="Tom", target="トム"), GlossaryEntry(source="AI", target="人工知能"),
         GlossaryEntry(source="東京", target="Tokyo")]
    assert [e.source for e in filter_glossary(g, "tom met Tomas; AI rocks. 東京へ")] == ["Tom", "AI", "東京"]
    assert [e.source for e in filter_glossary(g, "Tomas said")] == []


# --- 後処理 -----------------------------------------------------------------

def test_clean():
    assert clean("訳文です。<|plamo:tag|>\n") == "訳文です。"


def test_assign_blocks():
    pieces = ["# Title", "Para one.", "- a\n- b"]
    out = "# 題名\n\n段落1。\n\n- あ\n- い"
    assert assign_blocks(pieces, out) == ["# 題名", "段落1。", "- あ\n- い"]
    assert assign_blocks(pieces, "# 題名\n\n段落1。- あ") is None  # 構造が崩れた


def test_detect_loop():
    assert not detect_loop("普通の文章です。" * 3)
    assert detect_loop("始まり" + "同じ文をくり返しています。ずっと同じです。" * 5)
    # 原文のくり返し（短い単位）も見つける
    assert detect_loop("Intro. " + "Some words here. " * 12, anywhere=True)
    assert not detect_loop("Down, down, down. Would the fall never come to an end?", anywhere=True)


async def test_repetition_in_source_is_not_a_loop():
    from app.parsers.markdown import MarkdownParser
    from app.translation.chunker import build_chunks
    from app.translation.engines.fake import FakeEngine
    from app.translation.tokens import TokenEstimator
    from app.translation.translator import ChunkTranslator, TranslationOptions

    doc = MarkdownParser().parse_string("Chorus. " + "Sing it again, sing it again. " * 8, "d", "x.md")
    chunk = build_chunks(doc, 1200)[0]
    engine = FakeEngine(translate=lambda r: "合唱。" + "もう一度歌おう、もう一度歌おう。" * 8)
    res = await ChunkTranslator(engine, TokenEstimator(), 8192).translate(
        chunk.pieces, TranslationOptions(), [], None, None)
    assert res.pieces[0].error is None and res.pieces[0].text.startswith("合唱。")


def test_quality_reasons():
    src = "This is a reasonably long English sentence that should be translated properly."
    assert quality_reasons(src, "これは適切に翻訳されるべき、それなりに長い英語の文です。", []) == []
    assert quality_reasons(src, "", []) == ["empty"]
    assert "too_short" in quality_reasons(src * 3, "短い。", [])
    assert quality_reasons("Hi.", "やあ。", []) == []  # 短い文は長さを調べない
    assert "untranslated" in quality_reasons(src, src, [])
    assert "mask_lost" in quality_reasons(src, "これは適切に翻訳されるべき、それなりに長い英語の文です。", ["$x$"])


# --- 文体 -------------------------------------------------------------------

POLITE = "会議は月曜日です。準備をお願いします。資料を確認しましょう。"
PLAIN = "会議は月曜日だ。準備が必要である。資料を確認した。"


def test_detect_form():
    assert detect_form([POLITE]).form == "polite"
    assert detect_form([PLAIN]).form == "plain"
    assert detect_form(["# 見出しです。\n\n- 項目です。\n- 項目です。"]).form is None  # 見出し・箇条書きは数えない
    mixed = "これはペンだ。それは本です。あれは机だ。どれも物です。"
    assert detect_form([mixed]).form is None
    assert decide_form([mixed]).form == "plain"  # 同数なら plain


def test_mismatch_ratio():
    assert mismatch_ratio([POLITE], "polite") == 0
    assert mismatch_ratio([PLAIN], "polite") == 1


def test_name_and_module_lists_are_not_untranslated():
    # 人名やモジュール名の一覧は、英語のまま残っても「訳されていない」にしない（2026-11-21）
    from app.translation.postprocess import looks_like_names, quality_reasons

    names = "Dan Menicucci Richard Handley Jennifer Jarose Mack Bodie Jason Inks Samuel Emangard Kyle Cira"
    modules = "- Az.Accounts `5.3.4`\n\n- ExchangeOnlineManagement `3.9.2`\n\n- Microsoft.Graph.Applications `2.36.1`"
    for src in (names, modules):
        assert looks_like_names(src)
        assert "untranslated" not in quality_reasons(src, src, [])
    sentence = "The relay forwards every message to the upstream server and retries on failure."
    assert not looks_like_names(sentence)
    assert "untranslated" in quality_reasons(sentence, sentence, [])
    heading = "Introduction to the Security Benchmark for Cloud Services"
    assert "untranslated" in quality_reasons(heading, heading, [])


# --- 英数字と日本語の間の空白（2026-11-21） ----------------------------------------

def test_align_spacing_remove():
    from app.translation.postprocess import align_spacing

    assert align_spacing("PowerShell コマンドで Microsoft 365 を使う。2026 年", "remove") == \
        "PowerShellコマンドでMicrosoft 365を使う。2026年"
    # 見出しの番号、URL、文中のコード、リンク、数式、タグのあとの空白は残す
    for keep in ["## 1 はじめに", "- 3.2 設定", "| 5.2.3 ポリシー |", "詳しくは https://example.com を見る。",
                 "`pip install` で入れる。", "[LM Studio](https://lmstudio.ai) を使う。", "値は $x$ で。",
                 "<sup>2</sup> 件", "<https://x.org> を参照"]:
        assert align_spacing(keep, "remove") == keep, keep


def test_align_spacing_insert_and_keep():
    from app.translation.postprocess import align_spacing

    assert align_spacing("Pythonで3つの値をJSONに書く。", "insert") == "Python で3つの値を JSON に書く。"
    assert align_spacing("`pip`で https://x.com/aで", "insert") == "`pip`で https://x.com/aで"
    assert align_spacing("Python で", "keep") == "Python で"
    assert align_spacing("Python・Java、Go。", "insert") == "Python・Java、Go。"  # 記号の前後には入れない


async def test_translator_aligns_spacing_by_option():
    from app.parsers.markdown import MarkdownParser
    from app.translation.chunker import build_chunks
    from app.translation.engines.fake import FakeEngine
    from app.translation.tokens import TokenEstimator
    from app.translation.translator import ChunkTranslator, TranslationOptions

    async def no_sleep(_):
        pass

    doc = MarkdownParser().parse_string("Use PowerShell commands.", "d", "x.md")
    chunk = build_chunks(doc, 1200)[0]
    engine = FakeEngine(translate=lambda r: "PowerShell コマンドを使う。")
    tr = ChunkTranslator(engine, TokenEstimator(), 8192, sleep=no_sleep)
    res = await tr.translate(chunk.pieces, TranslationOptions(ascii_spacing="remove"), [], None, None)
    assert res.pieces[0].text == "PowerShellコマンドを使う。"
    res = await tr.translate(chunk.pieces, TranslationOptions(), [], None, None)
    assert res.pieces[0].text == "PowerShell コマンドを使う。"  # 初期値（keep）はそのまま


def test_leading_number_pattern_does_not_hang_on_repeated_marks():
    """記号と空白が続く行で固まらない（以前の書き方では、2個増えるごとに約4倍の時間がかかった）。

    別のプロセスで試し、固まったときはテスト全体を止めずに失敗させる。
    """
    import subprocess
    import sys
    from pathlib import Path

    code = (
        "from app.translation.postprocess import align_spacing\n"
        "for mark in ('- ', '* ', '| ', '#', ' '):\n"
        "    line = mark * 2000 + 'abc 日本語'\n"
        "    assert align_spacing(line, 'remove') == mark * 2000 + 'abc日本語'\n"
    )
    subprocess.run([sys.executable, "-c", code], cwd=Path(__file__).parents[1], check=True, timeout=20)


def test_leading_number_space_is_kept():
    from app.translation.postprocess import align_spacing

    for line in ("1 はじめに", "## 3.2 設定", "- 1. A 付録", "| 2 項目", "> **3 まとめ**"):
        assert align_spacing(line, "remove") == line
    assert align_spacing("- Python で書く", "remove") == "- Pythonで書く"
