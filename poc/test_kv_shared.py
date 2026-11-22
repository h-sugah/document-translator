"""調査用：LM Studio のコンテキスト長は、並列の4件で分け合っているか（2026-11-20）。

同時に4件のリクエストを送り、1件あたりの入力の大きさを変えて、合計がコンテキスト長を超えると失敗するかを見る。
生成はほとんどさせない（max_tokens=4）ので、入力の処理（プレフィル）だけで確かめられる。
"""
import json
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

sys.stdout.reconfigure(encoding="utf-8")
from pfml3 import MODEL, STOP, build_prompt  # noqa: E402

BASE = "http://localhost:1234"
PARA = ("Local language models have become practical for everyday tasks, and translation is a natural fit. "
        "Documents such as contracts and internal reports often cannot be sent to external services. ")


def models():
    with urllib.request.urlopen(BASE + "/api/v1/models", timeout=10) as r:
        for m in json.load(r)["models"]:
            if m["key"] == MODEL:
                return m["loaded_instances"]


def one(prompt: str) -> tuple[bool, int | None, str]:
    body = {"model": MODEL, "prompt": prompt, "max_tokens": 4, "temperature": 0, "stop": STOP, "stream": False}
    req = urllib.request.Request(BASE + "/v1/completions", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=600) as r:
            res = json.load(r)
            return True, res.get("usage", {}).get("prompt_tokens"), ""
    except urllib.error.HTTPError as e:
        return False, None, e.read().decode("utf-8", "replace")[:160]


def prompt_of(reps: int, salt: int) -> str:
    # salt を変えて、4件の入力が同じにならないようにする（キャッシュの共有を避ける）
    return build_prompt(f"[{salt}] " + PARA * reps)


def trial(reps: int, workers: int = 4) -> None:
    t = time.perf_counter()
    with ThreadPoolExecutor(workers) as ex:
        res = list(ex.map(lambda i: one(prompt_of(reps, i)), range(workers)))
    ok = sum(1 for r in res if r[0])
    tokens = [r[1] for r in res]
    print(f"1件あたり約 {reps * 33} トークン × {workers} 件 → 成功 {ok}/{workers}  prompt_tokens={tokens}  "
          f"{time.perf_counter() - t:.1f}s  {[r[2] for r in res if not r[0]][:1]}")


print("読み込み前:", models())
print("1件だけ（JIT 読み込みのため）:", one(prompt_of(1, 99))[:2])
print("読み込み後:", json.dumps(models(), ensure_ascii=False)[:400])
for reps in (30, 55, 66, 75):
    trial(reps)
