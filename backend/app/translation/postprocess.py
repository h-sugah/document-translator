"""訳文の後処理と検証（基本設計書 5.8）。"""
from __future__ import annotations

import re

from app.markdown import split_top_level
from app.models.document import is_japanese

_SPECIAL = re.compile(r"<\|plamo:[a-z]+\|>")
_CJK = re.compile(r"[぀-ヿ㐀-䶿一-鿿]")
_LATIN = re.compile(r"[A-Za-z]")
_WORD = re.compile(r"[A-Za-z][A-Za-z'’-]*")
# 英語の機能語。ふつうの文では語の 3〜5 割を占め、人名や部品名の一覧にはほとんど出てこない
_FUNCTION_WORDS = frozenset(
    "a an the of to in on at by for with from into about as and or but nor if then than that this these those "
    "is are was were be been being am do does did has have had will would can could shall should may might must "
    "it its he she they we you i his her their our your him them us me not no so such which who whom whose what "
    "when where why how all any each every some there here".split()
)
NAME_LIST_RATIO = 0.05

LOOP_MIN_LEN = 20
LOOP_MAX_LEN = 120
LOOP_REPEATS = 4
LOOP_WINDOW = 400

# 英語 1 文字 → 日本語 約 0.43 文字（PoC：英語 約 1,300 文字 → 日本語 約 560 文字）
JA_CHARS_PER_LATIN = 0.43


def clean(text: str) -> str:
    return _SPECIAL.sub("", text).strip("\n").rstrip()


def _norm(t: str) -> str:
    return "paragraph" if t in ("raw",) else t


def assign_blocks(piece_texts: list[str], output: str) -> list[str] | None:
    """まとめて訳した訳文を、元のかたまり（Piece）ごとに分ける。

    原文と訳文を同じ解析器で最上位のブロックに分け、種類の並びが一致したときだけ割り当てる。
    一致しなければ None（呼び出し側で1つずつ訳し直す）。
    """
    expected = [[_norm(b.type) for b in split_top_level(t)] or ["paragraph"] for t in piece_texts]
    out_blocks = split_top_level(output)
    flat = [t for e in expected for t in e]
    if [_norm(b.type) for b in out_blocks] != flat:
        return None
    result, i = [], 0
    for e in expected:
        n = len(e)
        result.append("\n\n".join(b.text for b in out_blocks[i : i + n]))
        i += n
    return result


def _repeats_at_end(tail: str, min_len: int) -> bool:
    for n in range(min_len, min(LOOP_MAX_LEN, len(tail) // LOOP_REPEATS) + 1):
        if tail.endswith(tail[-n:] * LOOP_REPEATS):
            return True
    return False


_REPEAT_ANYWHERE = re.compile(r"(.{%d,%d}?)\1{%d,}" % (LOOP_MIN_LEN // 2, LOOP_MAX_LEN, LOOP_REPEATS - 1), re.S)


def detect_loop(text: str, anywhere: bool = False) -> bool:
    """末尾で、20 文字以上の同じ文字列が4回以上続けてくり返されていればループとみなす。

    anywhere=True は原文を調べるとき：どこかに、10 文字以上の同じ文字列が4回以上続く部分があるか。
    （英語の原文と日本語の訳文では長さが違うため、原文は短めの単位で調べる）
    """
    if anywhere:
        return bool(_REPEAT_ANYWHERE.search(text))
    tail = text[-LOOP_WINDOW:]
    if len(tail) < LOOP_MIN_LEN * LOOP_REPEATS:
        return False
    return _repeats_at_end(tail, LOOP_MIN_LEN)


def expected_ja_chars(source: str) -> float:
    latin = len(_LATIN.findall(source))
    cjk = len(_CJK.findall(source))
    return latin * JA_CHARS_PER_LATIN + cjk


def looks_like_names(source: str) -> bool:
    """人名・製品名・モジュール名などを並べただけの文か（訳さずに残すのが正しいことが多い）。

    機能語（the, of, to …）が語の 5% 未満なら、そうみなす（翻訳の質の改善 D、2026-11-21）。
    """
    words = [w.lower() for w in _WORD.findall(source)]
    if not words:
        return True
    return sum(1 for w in words if w in _FUNCTION_WORDS) < len(words) * NAME_LIST_RATIO


def quality_reasons(source: str, translated: str, lost: list[str]) -> list[str]:
    """要確認にする理由（基本設計書 5.8 の表）。"""
    reasons: list[str] = []
    body = translated.strip()
    if not body:
        return ["empty"]
    if lost:
        reasons.append("mask_lost")
    exp = expected_ja_chars(source)
    got = len(_CJK.findall(body)) + len(_LATIN.findall(body)) * JA_CHARS_PER_LATIN
    if exp >= 40:
        if got < exp * 0.3:
            reasons.append("too_short")
        elif got > exp * 3:
            reasons.append("too_long")
    if not is_japanese(source) and len(_LATIN.findall(source)) >= 20 and not looks_like_names(source):
        letters = len(_CJK.findall(body)) + len(_LATIN.findall(body))
        if letters and len(_CJK.findall(body)) / letters < 0.1:
            reasons.append("untranslated")
    return reasons


# --- 英数字と日本語の間の空白（2026-11-21） ----------------------------------------
# モデルは「Python で」と「Pythonで」を混ぜて書く（評価で、同じ文書の中で 3〜5 割が少ないほうの書き方だった）。
# 設定（translation.ascii_spacing）に合わせて、訳文の中でそろえる。
#   remove：空白を入れない（JTF 日本語標準スタイルガイドと同じ。初期値）
#   insert：英字と日本語の間に半角の空白を入れる（数字と日本語の間には入れない：「3つ」「100件」）
#   keep  ：そろえない

# かな・漢字（「・」や句読点・全角記号は含めない）
_JA_WORD = "[\u3041-\u3096\u30a1-\u30fa\u30fc\u3005\u3400-\u4dbf\u4e00-\u9fff]"
_SPACE_AFTER_ASCII = re.compile(rf"(?<=[A-Za-z0-9]) +(?={_JA_WORD})")
_SPACE_BEFORE_ASCII = re.compile(rf"(?<={_JA_WORD}) +(?=[A-Za-z0-9])")
_TIGHT = re.compile(rf"(?<=[A-Za-z])(?={_JA_WORD})|(?<={_JA_WORD})(?=[A-Za-z])")
# 空白を変えない部分：文中のコード、URL、リンク先、HTML タグ、数式、脚注の参照
_SPACING_PROTECT = re.compile(
    r"(`+)(?!`).+?(?<!`)\1(?!`)|<[^<>\n]+>|https?://[^\s<>()]+|\]\([^)\n]*\)|\$[^$\n]+\$|\[\^[^\]\s]+\]"
)
# 行頭の番号（「1 はじめに」「3.2 設定」「A 付録」）のあとの空白は残す（見出しや表の項目の番号）
# 空白や記号の区切り方が1通りになるように書く。何通りもあると、「- - - - …」のような行で時間が急に延びて固まる
_HEAD_MARK = r"(?:[#\-*+>|]|\d+[.)])"
_LEADING_NUMBER = re.compile(
    rf"^(?:\s*{_HEAD_MARK}(?:\s*{_HEAD_MARK})*\s*)?(?:\*\*)?[0-9A-Z](?:[0-9.]*[0-9])?\.?$")


def align_spacing(text: str, mode: str) -> str:
    """英数字と日本語の間の空白を、mode（remove / insert / keep）にそろえる。"""
    if mode not in ("remove", "insert") or not text:
        return text
    protected: list[tuple[int, int]] = [m.span() for m in _SPACING_PROTECT.finditer(text)]

    def in_protected(pos: int) -> bool:
        return any(a <= pos < b for a, b in protected)

    def line_head(pos: int) -> str:
        return text[text.rfind("\n", 0, pos) + 1 : pos]

    if mode == "remove":
        def drop_after(m: re.Match) -> str:
            ascii_pos = m.start() - 1
            if in_protected(ascii_pos) or _LEADING_NUMBER.match(line_head(m.start())):
                return m.group(0)
            return ""

        def drop_before(m: re.Match) -> str:
            return m.group(0) if in_protected(m.end()) else ""

        text = _SPACE_AFTER_ASCII.sub(drop_after, text)
        protected[:] = [m.span() for m in _SPACING_PROTECT.finditer(text)]
        return _SPACE_BEFORE_ASCII.sub(drop_before, text)

    def add(m: re.Match) -> str:
        p = m.start()
        return "" if in_protected(p - 1) or in_protected(p) else " "

    return _TIGHT.sub(add, text)
