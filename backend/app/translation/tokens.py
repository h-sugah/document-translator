"""トークン数の見積もり（基本設計書 5.3）。LM Studio が返す実数で係数を補正する。"""
from __future__ import annotations

import re

_CJK = re.compile(r"[぀-ヿ㐀-䶿一-鿿가-힯＀-￯]")

LATIN_PER_CHAR = 0.25  # PoC の実測 約 0.16 に余裕をみた値
CJK_PER_CHAR = 0.6  # PoC の実測 約 0.4 に余裕をみた値


def raw_estimate(text: str) -> float:
    cjk = len(_CJK.findall(text))
    other = len(text) - cjk
    return cjk * CJK_PER_CHAR + other * LATIN_PER_CHAR


class TokenEstimator:
    """見積もりの係数を、実際のトークン数で少しずつ補正する（0.6〜1.5 倍の範囲）。"""

    def __init__(self, factor: float = 1.0):
        self.factor = factor

    def estimate(self, text: str) -> int:
        return int(raw_estimate(text) * self.factor) + 1

    def observe(self, text: str, actual_tokens: int) -> None:
        raw = raw_estimate(text)
        if raw < 50 or actual_tokens <= 0:
            return  # 短すぎる文は補正に使わない
        ratio = actual_tokens / raw
        self.factor = min(1.5, max(0.6, self.factor * 0.8 + ratio * 0.2))
