"""2つ以上の評価の結果を、文書ごとに並べて Markdown の表にする（2026-11-21）。

使い方（backend フォルダーで）:
    .venv\\Scripts\\python.exe -m eval.compare <結果のフォルダー> <結果のフォルダー> ...
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROWS = [
    ("review", "要確認のブロック"),
    ("review_reasons", "　理由の内訳"),
    ("auto_retried", "自動の訳し直しで直った数"),
    ("term_inconsistent", "訳語が揺れた語の数"),
    ("terms_detail", "　確かめた語の訳し方"),
    ("english_left", "訳文に英語のまま残った語"),
    ("style_minority", "文体の混在（少ないほうの割合）"),
    ("ascii_space_minority", "英数字と日本語の間の空白の混在"),
    ("percent_mix", "% と ％ の混在"),
    ("table_br", "表の中の `<br>`（原文 → 訳文）"),
    ("glossary_terms", "用語集の数"),
    ("requests", "リクエストの数（チャンク数）"),
    ("seconds", "所要時間（秒）"),
]


def cell(m: dict, key: str) -> str:
    if not m:
        return "—"
    if key == "review_reasons":
        return "、".join(f"{k} {v}" for k, v in sorted(m.get(key, {}).items())) or "なし"
    if key == "terms_detail":
        parts = []
        for src, t in m.get("terms", {}).items():
            if t["used"]:
                parts.append(f"{src}: " + "／".join(f"{v.replace('(?<!航海)', '')} {n}" for v, n in t["used"].items()))
        return "<br>".join(parts) or "—"
    if key == "table_br":
        return f"{m.get('table_br_src', 0)} → {m.get('table_br_out', 0)}"
    if key == "requests":
        return f"{m.get('requests', 0)}（{m.get('chunks', 0)}）"
    v = m.get(key)
    return "—" if v is None else str(v)


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    runs = [json.loads((Path(p) / "summary.json").read_text(encoding="utf-8")) for p in sys.argv[1:]]
    cases = list(dict.fromkeys(c for r in runs for c in r["cases"]))
    for r in runs:
        e = r["engine"]
        print(f"- **{r['label']}**：{r['started']}、{e['model']}、コンテキスト {e['context_length']}、並列 {e['parallel']}"
              + (f"、対訳履歴 {r['history_override']}" if r.get("history_override") is not None else "")
              + ("、用語の自動抽出あり" if r.get("glossary") else ""))
    print()
    for c in cases:
        print(f"#### {c}\n")
        print("| 指標 | " + " | ".join(r["label"] for r in runs) + " |")
        print("|---|" + "---|" * len(runs))
        for key, label in ROWS:
            print(f"| {label} | " + " | ".join(cell(r["cases"].get(c, {}), key) for r in runs) + " |")
        print()


if __name__ == "__main__":
    main()
