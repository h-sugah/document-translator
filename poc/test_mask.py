"""基本設計用: 翻訳しない部分を置き換える目印の形式が、訳文でそのまま残るかを比べる。"""
import re
import sys

sys.stdout.reconfigure(encoding="utf-8")
from pfml3 import build_prompt, complete  # noqa: E402

# {M} を目印に置き換えて使う。目印は 1, 2, 3 の番号付き
TEMPLATE = (
    "# Configuration\n\n"
    "Set the variable {M1} before running {M2}. The default value is defined in {M3}.\n\n"
    "{M4}\n\n"
    "- The energy is given by {M5}, where {M6} is the mass.\n"
    "- See the output of {M7} for details.\n\n"
    "If the command fails, check {M8} and try again."
)

FORMATS = {
    "⟦n⟧": lambda n: f"⟦{n}⟧",
    "{{Xn}}": lambda n: f"{{{{X{n}}}}}",
    "[[n]]": lambda n: f"[[{n}]]",
    "`@n`": lambda n: f"`@{n}`",
    "<xn/>": lambda n: f"<x{n}/>",
    "§n§": lambda n: f"§{n}§",
}

for name, fmt in FORMATS.items():
    src = TEMPLATE
    marks = [fmt(i) for i in range(1, 9)]
    for i, m in enumerate(marks, 1):
        src = src.replace(f"{{M{i}}}", m)
    out, usage, dt = complete(build_prompt(src), max_tokens=1024)
    kept = [m for m in marks if out.count(m) == 1]
    lost = [m for m in marks if m not in out]
    print(f"===== {name}: 残った {len(kept)}/8  消えた {lost}  ({dt:.1f}s)")
    print(out)
    print()
