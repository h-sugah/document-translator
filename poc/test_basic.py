"""PoC R2: PFML3 プロンプトで翻訳できるか、特殊トークンが1トークンとして扱われるか。"""
import sys

sys.stdout.reconfigure(encoding="utf-8")
from pfml3 import complete, build_prompt, TAG, MSG, KEY, VAL  # noqa: E402

SRC = "The meeting has been rescheduled to next Monday."


def show(title, prompt, **kw):
    text, usage, dt = complete(prompt, **kw)
    print(f"--- {title} ({dt:.2f}s) usage={usage}")
    print(repr(text))


# 1. 特殊トークンの扱い: 特殊トークンだけのプロンプトのトークン数
for p in [TAG, TAG * 10, "<|plamo:tag|>dataset<|plamo:msg|>translation"]:
    _, usage, _ = complete(p, max_tokens=1)
    print(f"prompt={p[:40]!r}... len={len(p)} prompt_tokens={usage.get('prompt_tokens')}")

# 2. 基本の翻訳
show("basic", build_prompt(SRC))

# 3. 文体
show("plain", build_prompt(SRC, form="plain"))
show("polite", build_prompt(SRC, form="polite"))

# 4. 原文言語の指定
show("source_lang=en", build_prompt(SRC, source_lang="en"))

# 5. 用語集
show("glossary", build_prompt("Open the project dashboard and check the build status.",
                              glossary=[("dashboard", "管理画面"), ("build", "ビルド")]))

# 6. 文脈
show("context", build_prompt("The bank was flooded.",
                             context="They were walking beside a river after heavy rain."))
show("no context", build_prompt("The bank was flooded."))

# 7. 対訳履歴
show("history", build_prompt("It wasn't there either.",
                             history=[("Where did you put the key, Tom?", "トム、鍵をどこに置いたの？")]))

# 8. 中国語・韓国語 → 日本語
show("zh", build_prompt("会议改到下周一了。"))
show("ko", build_prompt("회의가 다음 주 월요일로 변경되었습니다."))
