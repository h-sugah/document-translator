"""HTML・対訳・章ごとの ZIP の出力（実装の順番8）。"""
from __future__ import annotations

import io
import zipfile
from dataclasses import dataclass

from app.exporters.bilingual import export_bilingual_html, export_bilingual_markdown
from app.exporters.bundle import build_export, safe_name
from app.exporters.html import export_html
from app.parsers.markdown import MarkdownParser


@dataclass
class T:
    text: str
    status: str = "done"


SRC = """# Guide

Intro with **bold** and a [link](https://example.com).

```bash
echo hi
```

# Second

Last paragraph.
"""


def doc_and_trs():
    doc = MarkdownParser().parse_string(SRC, "d", "guide.md")
    trs = {
        "s0-b0000": T("# ガイド"),
        "s0-b0001": T("**太字**と[リンク](https://example.com)を含む導入。"),
        "s1-b0000": T("# 第二部"),
        "s1-b0001": T("最後の段落。"),
    }
    return doc, trs


# --- HTML ---------------------------------------------------------------------

def test_html_page_structure_and_toc():
    out = export_html("ガイド <訳>", "# 見出し\n\n本文。\n\n## 小見出し\n\nもう一つ。\n")
    assert out.startswith("<!doctype html>")
    assert "<title>ガイド &lt;訳&gt;</title>" in out  # 題名は文字として扱う
    assert '<h1 id="h1">見出し</h1>' in out and '<h2 id="h2">小見出し</h2>' in out
    assert '<a href="#h1">見出し</a>' in out and '<a href="#h2">小見出し</a>' in out
    assert "prefers-color-scheme: dark" in out


def test_html_is_sanitized_and_does_not_load_images():
    md = ('<script>alert(1)</script>\n\nText <img src="x" onerror="alert(2)"> and '
          '[bad](javascript:alert(3)) and ![a cat](https://example.com/cat.png)\n\n<iframe src="https://x"></iframe>\n')
    out = export_html("t", md)
    body = out[out.index("<main"):]
    assert "<script>alert" not in out and "onerror" not in out
    assert 'href="javascript' not in out  # javascript: のリンクはリンクにしない（ただの文字として残る）
    assert "<iframe" not in out and "<img" not in body
    assert "[図: a cat]" in body
    assert out.count("<script>") == 1  # テンプレートのテーマ切り替えだけ


def test_html_keeps_math_tables_and_footnotes():
    out = export_html("t", "E is $E=mc^2$.[^1]\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n[^1]: Note.\n")
    assert '<span class="math inline">E=mc^2</span>' in out
    assert "<table>" in out and "<td>2</td>" in out
    assert 'class="footnotes"' in out and 'href="#fn1"' in out


# --- 対訳 ---------------------------------------------------------------------

def test_bilingual_markdown():
    doc, trs = doc_and_trs()
    out = export_bilingual_markdown(doc, trs)
    assert out.startswith("> # Guide\n\n# ガイド\n\n> Intro with **bold**")
    assert out.count("echo hi") == 1  # 訳さないブロックは1回だけ
    assert out.endswith("> Last paragraph.\n\n最後の段落。\n")


def test_bilingual_markdown_without_translation_keeps_source_once():
    doc, _ = doc_and_trs()
    out = export_bilingual_markdown(doc, {"s1-b0001": T("", "error")})
    assert ">" not in out and out.count("Last paragraph.") == 1


def test_bilingual_html():
    doc, trs = doc_and_trs()
    out = export_bilingual_html(doc, trs, "Guide")
    assert out.count('<div class="pair">') == 4 and out.count('<div class="pair single">') == 1
    assert '<div class="src"><h1>Guide</h1>' in out and '<div class="tgt"><h1 id="h1">ガイド</h1>' in out
    assert '<a href="#h2">第二部</a>' in out  # 目次は訳文の見出し
    assert "--width:1200px" in out


# --- まとめ ---------------------------------------------------------------------

def test_build_export_single_and_zip():
    doc, trs = doc_and_trs()
    f = build_export(doc, trs, "md", False, False, "guide")
    assert f.filename == "guide_ja.md" and f.media_type.startswith("text/markdown")
    f = build_export(doc, trs, "html", True, False, "guide")
    assert f.filename == "guide_ja_bilingual.html"

    z = build_export(doc, trs, "txt", False, True, "guide", newline="\r\n")
    assert z.filename == "guide_ja.zip" and z.media_type == "application/zip"
    with zipfile.ZipFile(io.BytesIO(z.body)) as zf:
        assert zf.namelist() == ["01_Guide.txt", "02_Second.txt"]
        second = zf.read("02_Second.txt").decode("utf-8")
        assert second == "第二部\r\n\r\n最後の段落。\r\n"


def test_split_with_one_section_is_a_single_file():
    doc = MarkdownParser().parse_string("Just one part.\n", "d", "x.md")
    assert build_export(doc, {}, "md", False, True, "x").filename == "x_ja.md"


def test_safe_name():
    assert safe_name('a/b:c*?"<>|d') == "a_b_c_d"
    assert safe_name("  ..  ") == "document"
    assert len(safe_name("x" * 200)) == 60
