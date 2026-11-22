"""PoC 用: PLaMo 3 Translate (PFML3) のプロンプト組み立てと LM Studio 呼び出し。標準ライブラリのみ。"""
from __future__ import annotations

import json
import time
import urllib.request

BASE_URL = "http://localhost:1234"
MODEL = "plamo-3-translate-31b"
STOP = ["<|plamo:tag|>", "<|plamo:bos|>"]

TAG, MSG, KEY, VAL = "<|plamo:tag|>", "<|plamo:msg|>", "<|plamo:key|>", "<|plamo:val|>"
INDEX, ITEM = "<|plamo:index|>", "<|plamo:item|>"


def _attrs(**kw: str | None) -> str:
    return "".join(f"{KEY}{k}{VAL}{v}" for k, v in kw.items() if v)


def build_prompt(
    text: str,
    target_lang: str = "ja",
    source_lang: str | None = None,
    form: str | None = None,
    context: str | None = None,
    history: list[tuple[str, str]] | None = None,
    glossary: list[tuple[str, str]] | None = None,
) -> str:
    p = f"{TAG}dataset{MSG}translation"
    if context:
        p += f"{TAG}context{MSG}{context}"
    for src, tgt in history or []:
        p += f"{TAG}input{_attrs(lang=source_lang)}{MSG}{src}"
        p += f"{TAG}output{_attrs(lang=target_lang)}{MSG}{tgt}"
    if glossary:
        p += f"{TAG}glossary" + "".join(f"{INDEX}{s}{ITEM}{t}" for s, t in glossary)
    p += f"{TAG}input{_attrs(lang=source_lang)}{MSG}{text}"
    p += f"{TAG}output{_attrs(lang=target_lang, form=form)}{MSG}"
    return p


def post(path: str, body: dict, timeout: float = 600) -> dict:
    req = urllib.request.Request(
        BASE_URL + path,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def complete(prompt: str, max_tokens: int = 1024, **extra) -> tuple[str, dict, float]:
    """/v1/completions を非ストリーミングで呼ぶ。(訳文, usage, 経過秒) を返す。"""
    body = {"model": MODEL, "prompt": prompt, "max_tokens": max_tokens,
            "temperature": 0, "stop": STOP, **extra}
    t = time.perf_counter()
    res = post("/v1/completions", body)
    dt = time.perf_counter() - t
    return res["choices"][0]["text"], res.get("usage", {}), dt


def complete_stream(prompt: str, max_tokens: int = 1024):
    """/v1/completions をストリーミングで呼ぶ。(全文, 最初の文字までの秒, 全体秒, チャンク数) を返す。"""
    body = {"model": MODEL, "prompt": prompt, "max_tokens": max_tokens,
            "temperature": 0, "stop": STOP, "stream": True}
    req = urllib.request.Request(
        BASE_URL + "/v1/completions",
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    t = time.perf_counter()
    first = None
    out, n = [], 0
    with urllib.request.urlopen(req, timeout=600) as r:
        for raw in r:
            line = raw.decode("utf-8").strip()
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                break
            piece = json.loads(data)["choices"][0].get("text", "")
            if piece and first is None:
                first = time.perf_counter() - t
            out.append(piece)
            n += 1
    return "".join(out), first, time.perf_counter() - t, n
