"""PoC R3〜R5: 速度、ストリーミング、Markdown のまとめ送り、コンテキスト長、並列実行。"""
import sys
import time
import urllib.error
from concurrent.futures import ThreadPoolExecutor

sys.stdout.reconfigure(encoding="utf-8")
from pfml3 import build_prompt, complete, complete_stream  # noqa: E402

PARAS = [
    "Local language models have become practical for everyday tasks. A single consumer GPU can now run models "
    "with tens of billions of parameters at interactive speeds, which changes how individuals handle private documents.",
    "Translation is a natural fit for this setup. Documents such as contracts, internal reports, and unpublished "
    "research often cannot be sent to external services, yet their owners still need to read them in another language.",
    "The main challenge is length. A book or a long technical manual does not fit into the context window of a model, "
    "so the text must be split into smaller pieces and translated one after another.",
    "Splitting introduces its own problems. Terms may be translated inconsistently across pieces, pronouns may lose "
    "their referents, and the tone of the text may drift from one section to the next.",
    "To reduce these effects, a translation tool can carry a short history of previous source and target pairs into "
    "each request, and it can supply a glossary that fixes the translation of key terms.",
    "Finally, the tool must preserve the structure of the original document. Headings, lists, tables, and code blocks "
    "should remain recognizable so that readers can navigate the translated version as easily as the original.",
]
LONG = " ".join(PARAS)

MD = """# Getting Started

This guide explains how to **install** the tool and run your first translation.

## Requirements

- Python 3.12 or later
- A GPU with at least 24 GB of memory
- [LM Studio](https://lmstudio.ai) running in server mode

## Installation

Run the following command:

```bash
pip install document-translator
```

| Option | Description |
|---|---|
| `--model` | Name of the model to use |
| `--port` | Port of the LM Studio server |

> Note: The first run may take a few minutes while the model is loaded."""


def section(t):
    print(f"\n===== {t} =====")


# 1. 長めの段落（約 230 語）: 速度
section("long paragraph (non-stream)")
text, usage, dt = complete(build_prompt(LONG), max_tokens=2048)
print(f"{dt:.2f}s usage={usage}  => {usage['completion_tokens'] / dt:.1f} tok/s (全体)")
print(text)

section("long paragraph (stream)")
text2, first, total, n = complete_stream(build_prompt(LONG), max_tokens=2048)
print(f"最初の文字まで {first:.2f}s / 全体 {total:.2f}s / チャンク数 {n} / 非ストリームと同一: {text2 == text}")

# 2. 段落ごと（案A） vs まとめて（案B）
section("案A: 段落ごとに6回")
t = time.perf_counter()
hist = []
outs = []
for p in PARAS:
    o, _, _ = complete(build_prompt(p, history=hist[-1:]), max_tokens=1024)
    hist.append((p, o))
    outs.append(o)
print(f"合計 {time.perf_counter() - t:.2f}s")
for o in outs:
    print("・", o)

section("案B: 6段落を改行区切りで1回")
joined = "\n\n".join(PARAS)
t = time.perf_counter()
o, usage, dt = complete(build_prompt(joined), max_tokens=2048)
print(f"{dt:.2f}s usage={usage}  段落数 原文6 → 訳文{len([x for x in o.split(chr(10) + chr(10)) if x.strip()])}")
print(o)

# 3. Markdown をまとめて送る
section("Markdown まとめ送り")
o, usage, dt = complete(build_prompt(MD), max_tokens=2048)
print(f"{dt:.2f}s usage={usage}")
print(o)

# 4. コンテキスト長（読み込み設定 8192）
section("コンテキスト長")
for n_rep in (20, 30, 45):
    hist = [(LONG, text)] * n_rep
    prompt = build_prompt(PARAS[0], history=hist)
    try:
        o, usage, dt = complete(prompt, max_tokens=512)
        print(f"history x{n_rep}: OK {dt:.2f}s prompt_tokens={usage.get('prompt_tokens')} -> {o[:40]}")
    except urllib.error.HTTPError as e:
        print(f"history x{n_rep}: HTTP {e.code} {e.read().decode('utf-8')[:300]}")

# 5. 並列実行（LM Studio の parallel=4）
section("並列実行")
for workers in (1, 2, 4):
    t = time.perf_counter()
    with ThreadPoolExecutor(workers) as ex:
        res = list(ex.map(lambda p: complete(build_prompt(p), max_tokens=1024), PARAS[:4]))
    el = time.perf_counter() - t
    toks = sum(r[1]["completion_tokens"] for r in res)
    print(f"workers={workers}: 4段落 {el:.2f}s  出力 {toks} tok => {toks / el:.1f} tok/s")
