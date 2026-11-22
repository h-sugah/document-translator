from pathlib import Path

from app.exporters.text import markdown_to_text

FIXTURES = Path(__file__).parent / "fixtures"


def test_sample_document():
    out = markdown_to_text((FIXTURES / "sample.md").read_text(encoding="utf-8"))
    assert out.startswith("Getting Started\n\nThis guide explains how to install the tool")
    assert "title: Sample Guide" not in out  # Front Matter は出さない
    assert "・Python 3.12 or later\n・A GPU" in out
    assert "  ・Two smaller GPUs also work" in out
    assert "Option\tDescription\n--model\tName of the model to use" in out
    assert "pip install document-translator" in out and "```" not in out
    assert "[docs]" not in out  # 参照リンクの定義は出さない
    assert "[1] This is a footnote" in out and "mass.[1]" in out
    assert "**" not in out and "#" not in out
    assert out.endswith("\n") and not out.endswith("\n\n")


def test_lists_links_images_breaks():
    md = "1. one\n2. two\n   - nested **bold** and [link](http://x)\n   - ![a cat](c.png)\n3. three\n\nline one\nline two<br>three\n"
    assert markdown_to_text(md) == (
        "1. one\n2. two\n  ・nested bold and link\n  ・[図: a cat]\n3. three\n\nline one\nline two\nthree\n"
    )


def test_ordered_list_start_and_japanese():
    assert markdown_to_text("3. 三つ目\n4. 四つ目\n\n# 見出し\n\n本文です。\n") == "3. 三つ目\n4. 四つ目\n\n見出し\n\n本文です。\n"
