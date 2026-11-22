"""PoC R3: コンテキスト長の上限付近の挙動と、入力の処理速度。"""
import sys
import urllib.error

sys.stdout.reconfigure(encoding="utf-8")
from pfml3 import build_prompt, complete  # noqa: E402

SRC = ("Splitting introduces its own problems. Terms may be translated inconsistently across pieces, pronouns may "
       "lose their referents, and the tone of the text may drift from one section to the next.")
TGT = ("分割には特有の問題が伴う。箇所によって用語の訳し方にばらつきが生じたり、代名詞が指す対象が失われたり、"
       "セクションごとに文章のトーンがずれたりすることがある。")

for n_rep, max_tokens in [(0, 512), (40, 512), (80, 512), (95, 512), (95, 2048), (105, 512)]:
    prompt = build_prompt(SRC, history=[(SRC, TGT)] * n_rep)
    try:
        o, usage, dt = complete(prompt, max_tokens=max_tokens)
        print(f"history x{n_rep} max_tokens={max_tokens}: OK {dt:.2f}s usage={usage} -> {o[:30]}")
    except urllib.error.HTTPError as e:
        print(f"history x{n_rep} max_tokens={max_tokens}: HTTP {e.code} {e.read().decode('utf-8')[:200]}")
