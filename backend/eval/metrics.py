"""評価の指標（2026-11-21）。"""
from __future__ import annotations

import re
from collections import Counter

from app.translation.style import count_endings

_ASCII_JA_TIGHT = re.compile(r"[A-Za-z0-9][぀-ヿ一-鿿]|[぀-ヿ一-鿿][A-Za-z0-9]")
_ASCII_JA_SPACED = re.compile(r"[A-Za-z0-9] [぀-ヿ一-鿿]|[぀-ヿ一-鿿] [A-Za-z0-9]")


_NOT_PROSE = re.compile(r"`[^`]*`|\]\([^)]*\)|https?://\S+|<[^>]+>|\$[^$]*\$")
_EN_WORD = re.compile(r"(?<![A-Za-z0-9_./-])[a-z]{3,}(?:-[a-z]+)*(?![A-Za-z0-9_/])")


def english_left(items: list[dict]) -> int:
    """訳文に英語のまま残った小文字の語の数（コード・URL・リンク先・タグ・数式を除く。表は除く）。"""
    n = 0
    for i in items:
        if i["translatable"] and i["text_md"] and i["type"] != "table":
            n += len(_EN_WORD.findall(_NOT_PROSE.sub(" ", i["text_md"])))
    return n


def minority_ratio(a: int, b: int) -> float:
    """2つの書き方のうち、少ないほうの割合（0 ならそろっている）。"""
    return round(min(a, b) / (a + b), 3) if a + b else 0.0


def term_variants(items: list[dict], terms: dict[str, list[str]]) -> dict[str, dict]:
    """原語を含むブロックの訳文で、訳語の候補がいくつ使われたか。"""
    out = {}
    for src, variants in terms.items():
        pat = re.compile(rf"\b{re.escape(src)}", re.I)
        texts = [i["text_md"] or "" for i in items if i["translatable"] and pat.search(i["source_md"] or "")]
        used = Counter()
        for t in texts:
            for v in variants:
                if re.search(v, t):
                    used[v] += 1
        out[src] = {"blocks": len(texts), "used": dict(used), "variants": len(used)}
    return out


def compute(items: list[dict], terms: dict[str, list[str]], chunk_log: list[dict]) -> dict:
    tr = [i for i in items if i["translatable"] and i["text_md"]]
    reasons = Counter()
    for i in items:
        if i["status"] in ("needs_review", "error"):
            for r in (i["review_reason"] or "").split(","):
                if r:
                    reasons[r] += 1
    paragraphs = [i["text_md"] for i in tr if i["type"] in ("paragraph", "quote", "footnote")]
    polite, plain = count_endings(paragraphs)
    joined = "\n".join(i["text_md"] for i in tr)
    tight, spaced = len(_ASCII_JA_TIGHT.findall(joined)), len(_ASCII_JA_SPACED.findall(joined))
    br_src = sum((i["source_md"] or "").count("<br>") for i in tr if i["type"] == "table")
    br_out = sum((i["text_md"] or "").count("<br>") for i in tr if i["type"] == "table")
    tv = term_variants(items, terms)
    return {
        "blocks": len([i for i in items if i["translatable"]]),
        "translated": len(tr),
        "review": sum(reasons.values()),
        "review_reasons": dict(reasons),
        "style_minority": minority_ratio(polite, plain),
        "percent_mix": minority_ratio(joined.count("%"), joined.count("％")),
        "ascii_space_minority": minority_ratio(tight, spaced),
        "table_br_src": br_src,
        "table_br_out": br_out,
        "english_left": english_left(items),
        "term_inconsistent": sum(1 for v in tv.values() if v["variants"] >= 2),
        "terms": tv,
        "chunks": len(chunk_log),
        "requests": sum(c.get("requests", 1) for c in chunk_log),
        "auto_retried": sum(c.get("auto_retried", 0) for c in chunk_log),
        "completion_tokens": sum(c.get("completion_tokens") or 0 for c in chunk_log),
    }
