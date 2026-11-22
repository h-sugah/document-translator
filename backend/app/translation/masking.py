"""ブロックの中の、訳してはいけない部分を目印に置き換える（基本設計書 5.10）。

目印は `§n§`。原文にすでに同じ並びがあるときは `[[n]]` を使う。
文中のコードとリンクは、モデルがそのまま残すため置き換えない。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

_PATTERNS = [
    re.compile(r"\$\$[^$]+?\$\$"),  # 文中の $$...$$
    re.compile(r"(?<![\\$\w])\$(?![\s$])[^$\n]+?(?<![\s\\])\$(?![\w$])"),  # $...$
    re.compile(r"\\\(.+?\\\)"),  # \( ... \)
    re.compile(r"<https?://[^>\s]+>"),  # <https://...>
    re.compile(r"</?[A-Za-z][A-Za-z0-9-]*(?:\s[^<>]*)?/?>"),  # HTML タグ
    re.compile(r"(?<![(\[<\"'=/\w])https?://[^\s<>()\[\]\"']+[^\s<>()\[\]\"'.,;:!?。、]"),  # むき出しの URL
    re.compile(r"\[\^[^\]\s]+\](?!:)"),  # 脚注の参照 [^1]
]
_CODE_SPAN = re.compile(r"(`+)(?!`).+?(?<!`)\1(?!`)", re.S)
_FENCE = re.compile(r"^( {0,3}|\s*[-*+] +|\s*\d+[.)] +)(```|~~~)", re.M)

_CJK_CHAR = re.compile(r"[぀-ヿ㐀-䶿一-鿿]")  # 句読点・全角記号は含めない
_SECTION_MARK = re.compile(r"§\s*(\d+)\s*§")
_BRACKET_MARK = re.compile(r"\[\[\s*(\d+)\s*\]\]")
_LINE_BREAK_TAG = re.compile(r"<br\s*/?>", re.I)
_HTML_TAG = re.compile(r"</?[A-Za-z][A-Za-z0-9-]*(?:\s[^<>]*)?/?>")


@dataclass
class Masked:
    text: str
    originals: dict[int, str] = field(default_factory=dict)  # 番号 → 元の文字列
    style: str = "section"  # section: §n§ / bracket: [[n]]

    def mark(self, n: int) -> str:
        return f"§{n}§" if self.style == "section" else f"[[{n}]]"


def _protected_ranges(text: str) -> list[tuple[int, int]]:
    """コードブロックと文中のコードの範囲（ここは置き換えない）。"""
    ranges: list[tuple[int, int]] = []
    lines = text.splitlines(keepends=True)
    pos, inside, fence, start = 0, False, "", 0
    for ln in lines:
        m = _FENCE.match(ln)
        if m and not inside:
            inside, fence, start = True, m.group(2), pos
        elif inside and ln.strip().startswith(fence):
            ranges.append((start, pos + len(ln)))
            inside = False
        pos += len(ln)
    if inside:
        ranges.append((start, len(text)))
    for m in _CODE_SPAN.finditer(text):
        ranges.append(m.span())
    return ranges


def mask(text: str) -> Masked:
    style = "bracket" if _SECTION_MARK.search(text) else "section"
    if style == "bracket" and _BRACKET_MARK.search(text):
        return Masked(text)  # どちらの目印も使えないときは置き換えない
    protected = _protected_ranges(text)

    def is_protected(a: int, b: int) -> bool:
        return any(a < pe and b > ps for ps, pe in protected)

    found: list[tuple[int, int]] = []
    for pat in _PATTERNS:
        for m in pat.finditer(text):
            a, b = m.span()
            if is_protected(a, b) or any(a < fe and b > fs for fs, fe in found):
                continue
            found.append((a, b))
    found.sort()

    result = Masked("", style=style)
    out, last = [], 0
    for n, (a, b) in enumerate(found, 1):
        out.append(text[last:a])
        out.append(result.mark(n))
        result.originals[n] = text[a:b]
        last = b
    out.append(text[last:])
    result.text = "".join(out)
    return result


_FIGURE = re.compile(r"^(\[図[:：]\s*)(.+?)(\])$", re.S)


def mask_figure(text: str) -> Masked:
    """図のブロック「[図: 代替テキスト]」は、代替テキストだけを訳す。

    「[図: 」と「]」も目印にして、モデルが「［挿絵：…］」のように書き換えないようにする（実機の確認で見つかった）。
    """
    m = _FIGURE.match(text.strip())
    if not m:
        return mask(text)
    inner = mask(m.group(2))
    n = len(inner.originals)
    return Masked(
        f"{inner.mark(n + 1)}{inner.text}{inner.mark(n + 2)}",
        {**inner.originals, n + 1: m.group(1), n + 2: m.group(3)},
        inner.style,
    )


def unmask(text: str, masked: Masked) -> tuple[str, list[str]]:
    """目印を元の文字列に戻す。同じ目印が何度出てもすべて戻す。

    戻り値の2つ目は、訳文から消えていた元の文字列（HTML タグ以外は、訳文の末尾に補って残す）。<br> は含めない。
    """
    if not masked.originals:
        return text, []
    pat = _SECTION_MARK if masked.style == "section" else _BRACKET_MARK
    seen: set[int] = set()

    def repl(m: re.Match) -> str:
        n = int(m.group(1))
        if n not in masked.originals:
            return m.group(0)
        seen.add(n)
        orig = masked.originals[n]
        if orig.startswith("http"):
            # むき出しの URL が日本語にくっつくと、URL の終わりが分からなくなるため空白で区切る
            before = text[m.start() - 1 : m.start()]
            after = text[m.end() : m.end() + 1]
            if before and _CJK_CHAR.match(before):
                orig = " " + orig
            if after and (_CJK_CHAR.match(after) or after.isalnum()):
                orig = orig + " "
        return orig

    restored = pat.sub(repl, text)
    # 消えた <br> は、改行が1つ減るだけなので、知らせず補いもしない（表の行の末尾に付けると、表が崩れる）
    lost = [masked.originals[n] for n in sorted(masked.originals)
            if n not in seen and not _LINE_BREAK_TAG.fullmatch(masked.originals[n])]
    # ほかの HTML タグ（<sup> など）は、末尾に付けても意味がないため補わない（知らせはする）
    append = [x for x in lost if not _HTML_TAG.fullmatch(x)]
    if append:
        restored = restored.rstrip() + " " + " ".join(append)
    return restored, lost
