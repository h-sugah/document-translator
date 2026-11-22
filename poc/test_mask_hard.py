"""基本設計 D6: 目印の形式を厳しい条件で比べる（目印が多い、隣り合う、表・見出しの中、語順が変わる文）。"""
import re
import sys

sys.stdout.reconfigure(encoding="utf-8")
from pfml3 import build_prompt, complete  # noqa: E402

TEMPLATE = (
    "## Using {M1} with {M2}\n\n"
    "{M3} and {M4} are both supported, but {M5} is not. If you need {M6}, install {M7}{M8} first.\n\n"
    "| Symbol | Meaning |\n|---|---|\n| {M9} | the learning rate |\n| {M10} | the number of layers, see {M11} |\n\n"
    "Because {M12} depends on {M13}, which in turn depends on {M14}, changing {M15} affects {M16}, "
    "{M17}, and {M18}. The loss {M19} is minimized when {M20} approaches {M21}.\n\n"
    "Footnote{M22} explains why {M23} was chosen over {M24}."
)
N = 24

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
    marks = [fmt(i) for i in range(1, N + 1)]
    for i in range(N, 0, -1):  # M10 などを M1 より先に置き換える
        src = src.replace(f"{{M{i}}}", marks[i - 1])
    # 目印1つあたりのトークン数（目印だけのプロンプトで測る）
    _, u1, _ = complete(" ".join(marks[:10]), max_tokens=1)
    _, u0, _ = complete(" ", max_tokens=1)
    tok_per_mark = (u1["prompt_tokens"] - u0["prompt_tokens"]) / 10
    results = []
    for run in range(2):
        out, usage, dt = complete(build_prompt(src), max_tokens=1500)
        lost = [m for m in marks if m not in out]
        dup = [m for m in marks if out.count(m) > 1]
        results.append((len(lost), len(dup), dt, out, lost, dup))
    print(f"===== {name}: 目印1つ ≒ {tok_per_mark:.1f} tok / "
          + " / ".join(f"試行{i+1}: 消えた{r[0]} 重複{r[1]} ({r[2]:.1f}s)" for i, r in enumerate(results)))
    for r in results:
        if r[4] or r[5]:
            print("  消えた:", r[4], " 重複:", r[5])
    print(results[0][3])
    print()
