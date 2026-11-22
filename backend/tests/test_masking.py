from app.translation.masking import mask, unmask


def test_masks_math_url_html_footnote():
    src = "Energy $E = mc^2$ see https://example.com/a/b. Line<br>break and note[^1]."
    m = mask(src)
    assert m.text == "Energy §1§ see §2§. Line§3§break and note§4§."
    assert m.originals == {1: "$E = mc^2$", 2: "https://example.com/a/b", 3: "<br>", 4: "[^1]"}


def test_does_not_mask_code_links_or_currency():
    src = "Run `pip install $PKG` and see [docs](https://example.com). It costs $5 and $10."
    assert mask(src).text == src


def test_does_not_mask_inside_fenced_code():
    src = "- step\n  ```\n  echo $HOME https://x.com\n  ```\n- next $a$"
    m = mask(src)
    assert "echo $HOME https://x.com" in m.text
    assert m.text.endswith("next §1§")


def test_unmask_restores_duplicates_and_reports_lost():
    m = mask("A $x$ depends on $y$, and $z$.")
    restored, lost = unmask("§1§は§2§に依存し、さらに§2§は§3§…", m)
    assert restored == "$x$は$y$に依存し、さらに$y$は$z$…"
    assert lost == []
    restored, lost = unmask("§1§は依存する。", m)
    assert lost == ["$y$", "$z$"]
    assert restored == "$x$は依存する。 $y$ $z$"


def test_unmask_tolerates_spaces_inside_marks():
    m = mask("Value $v$ here.")
    assert unmask("値 § 1 § です。", m)[0] == "値 $v$ です。"


def test_bare_url_is_separated_from_japanese():
    m = mask("A link to https://example.com/x here.")
    assert unmask("これは§1§へのリンクです。", m)[0] == "これは https://example.com/x へのリンクです。"
    assert unmask("リンク：§1§。", m)[0] == "リンク：https://example.com/x。"  # 全角の記号の後は詰める
    assert unmask("See §1§ now", m)[0] == "See https://example.com/x now"


def test_figure_label_is_protected():
    from app.translation.masking import mask_figure

    m = mask_figure("[図: A white rabbit with $x$ items]")
    assert m.text == "§2§A white rabbit with §1§ items§3§"
    assert unmask("§2§§1§個の物を持つ白ウサギ§3§", m)[0] == "[図: $x$個の物を持つ白ウサギ]"
    assert mask_figure("[図]").text == "§1§§2§" or mask_figure("[図]").text == "[図]"
    assert mask_figure("Not a figure").text == "Not a figure"


def test_bracket_style_when_text_already_has_section_marks():
    m = mask("See §1§ of the law and $x$.")
    assert m.style == "bracket"
    assert m.text == "See §1§ of the law and [[1]]."
    assert unmask("法律の§1§と[[1]]を参照。", m)[0] == "法律の§1§と$x$を参照。"


def test_no_marks_needed():
    m = mask("Plain sentence.")
    assert m.text == "Plain sentence." and m.originals == {}
    assert unmask("普通の文。", m) == ("普通の文。", [])


def test_lost_line_break_is_not_reported_or_appended():
    # 表のセルの <br> が訳文から消えても、要確認にせず、行の末尾にも補わない（2026-11-21）
    m = mask("|Ensure MFA<br>for admins|Note $x$|")
    restored, lost = unmask("|管理者に多要素認証|注 §2§|", m)
    assert restored == "|管理者に多要素認証|注 $x$|"
    assert lost == []
    restored, lost = unmask("|管理者に多要素認証|注|", m)
    assert lost == ["$x$"]


def test_lost_inline_tags_are_reported_but_not_appended():
    m = mask("See note<sup>1</sup> and $y$.")
    restored, lost = unmask("注1を参照。", m)
    assert restored == "注1を参照。 $y$"
    assert lost == ["<sup>", "</sup>", "$y$"]
