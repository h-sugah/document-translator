"""文体の判定（基本設計書 5.6）。"""
from __future__ import annotations

import re
from dataclasses import dataclass

from app.markdown import split_top_level

_POLITE = re.compile(
    r"(です|ます|でした|ました|ません|ませんでした|でしょう|ください|ましょう|ございます)(か|ね|よ|が)?$"
)
_PLAIN = re.compile(r"(だ|である|だった|であった|た|ない|なかった|る|う|だろう|か|ぬ|い|よう)(ね|よ)?$")
_CLOSERS = "」』）)】\"'”’ 　"
_SENTENCE_TYPES = {"paragraph", "quote", "footnote"}


@dataclass
class StyleResult:
    form: str | None  # "plain" | "polite" | None（判定できない）
    polite: int
    plain: int


def count_endings(texts: list[str]) -> tuple[int, int]:
    polite = plain = 0
    for text in texts:
        for b in split_top_level(text):
            if b.type not in _SENTENCE_TYPES:
                continue  # 見出し・箇条書き・表は体言止めが多く、判定に使えない
            for s in re.split(r"[。！？!?]", b.text):
                s = s.strip().rstrip(_CLOSERS)
                if len(s) < 3:
                    continue
                if _POLITE.search(s):
                    polite += 1
                elif _PLAIN.search(s):
                    plain += 1
    return polite, plain


def detect_form(texts: list[str], min_sentences: int = 3, threshold: float = 0.7) -> StyleResult:
    polite, plain = count_endings(texts)
    total = polite + plain
    if total >= min_sentences:
        if polite / total >= threshold:
            return StyleResult("polite", polite, plain)
        if plain / total >= threshold:
            return StyleResult("plain", polite, plain)
    return StyleResult(None, polite, plain)


def decide_form(texts: list[str]) -> StyleResult:
    """判定を打ち切るとき：多いほうの文体にする（同数なら plain）。"""
    r = detect_form(texts)
    if r.form:
        return r
    return StyleResult("polite" if r.polite > r.plain else "plain", r.polite, r.plain)


def mismatch_ratio(texts: list[str], form: str) -> float:
    """判定した文体と違う文末の割合。"""
    polite, plain = count_endings(texts)
    total = polite + plain
    if not total:
        return 0.0
    return (plain if form == "polite" else polite) / total
