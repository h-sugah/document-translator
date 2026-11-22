"""PLaMo 3 Translate 用のプロンプト（PFML3）の組み立て（要件定義書 4.2、基本設計書 5.11）。

文頭トークンは LM Studio が自動で付けるので、ここでは付けない（PoC で確認）。
"""
from __future__ import annotations

import re

from app.translation.engines.base import GlossaryEntry, TranslateRequest

TAG, MSG, KEY, VAL = "<|plamo:tag|>", "<|plamo:msg|>", "<|plamo:key|>", "<|plamo:val|>"
INDEX, ITEM = "<|plamo:index|>", "<|plamo:item|>"
STOP = ["<|plamo:tag|>", "<|plamo:bos|>"]
_SPECIAL = re.compile(r"<\|plamo:[a-z]+\|>")


def strip_special(text: str) -> str:
    """原文や過去の訳文に紛れ込んだ特殊トークンを除く（プロンプトの構造を壊さないため）。"""
    return _SPECIAL.sub("", text)


def _attrs(**kw: str | None) -> str:
    return "".join(f"{KEY}{k}{VAL}{v}" for k, v in kw.items() if v)


def filter_glossary(entries: list[GlossaryEntry], text: str) -> list[GlossaryEntry]:
    """このチャンクの原文に出てくる用語だけを残す（英字は大文字・小文字を区別せず、単語の境界で照合）。"""
    out = []
    for e in entries:
        src = e.source.strip()
        if not src:
            continue
        if re.fullmatch(r"[\x00-\x7f]+", src):
            if re.search(rf"(?<![A-Za-z0-9]){re.escape(src)}(?![A-Za-z0-9])", text, re.I):
                out.append(e)
        elif src in text:
            out.append(e)
    return out


class PFML3PromptBuilder:
    stop = STOP

    def build(self, req: TranslateRequest) -> str:
        p = f"{TAG}dataset{MSG}translation"
        if req.context:
            p += f"{TAG}context{MSG}{strip_special(req.context)}"
        for src, tgt in req.history:
            p += f"{TAG}input{_attrs(lang=req.source_lang)}{MSG}{strip_special(src)}"
            p += f"{TAG}output{_attrs(lang=req.target_lang)}{MSG}{strip_special(tgt)}"
        glossary = filter_glossary(req.glossary, req.text)
        if glossary:
            p += f"{TAG}glossary" + "".join(
                f"{INDEX}{strip_special(g.source)}{ITEM}{strip_special(g.target)}" for g in glossary
            )
        p += f"{TAG}input{_attrs(lang=req.source_lang)}{MSG}{strip_special(req.text)}"
        form = req.form if req.target_lang == "ja" else None
        p += f"{TAG}output{_attrs(lang=req.target_lang, form=form)}{MSG}"
        return p
