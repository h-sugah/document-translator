"""翻訳の質の評価を実行する（2026-11-21）。

ふだん使うデータに触れないよう、別のデータの場所（一時フォルダー）と別のポートでサーバーを起動し、
評価用の文書を取り込んで翻訳し、指標を計算して保存する。LM Studio は実物を使う。

使い方（backend フォルダーで）:
    .venv\\Scripts\\python.exe -m eval.run <ラベル> [--cases keeper,q3] [--history N]
結果：プロジェクトの `.eval-results/<日時>_<ラベル>/`（summary.json、文書ごとの訳文の Markdown）
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

import httpx

from eval.cases import CASES
from eval.metrics import compute

ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / ".eval-docs"
RESULTS = ROOT / ".eval-results"
PORT = 8770
BASE = f"http://127.0.0.1:{PORT}"
_client = httpx.Client()


def call(method: str, path: str, body=None, file: Path | None = None, timeout: float = 120):
    """API を呼ぶ。読み取り（GET）は、接続が切れたら3回までやり直す。"""
    for attempt in range(3 if method == "GET" else 1):
        try:
            return _call(method, path, body, file, timeout)
        except (ConnectionError, TimeoutError, httpx.TransportError) as e:
            if attempt == 2 or method != "GET":
                raise
            print(f"    （接続が切れたため、やり直します：{e}）", flush=True)
            time.sleep(3)


def _call(method: str, path: str, body=None, file: Path | None = None, timeout: float = 120):
    # urllib は「Connection: close」を送る。サーバーが大きな応答の途中で接続を閉じることがあるため（Windows、
    # 2026-11-21 に確認）、接続を保ったまま読む httpx を使う
    if file is not None:
        r = _client.request(method, BASE + path, files={"file": (file.name, file.read_bytes())}, timeout=timeout)
    else:
        r = _client.request(method, BASE + path, json=body, timeout=timeout)
    r.raise_for_status()
    return r.json() if "json" in r.headers.get("content-type", "") else r.text


def start_server(home: Path) -> subprocess.Popen:
    env = dict(os.environ, DT_HOME=str(home), PYTHONIOENCODING="utf-8")
    p = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--app-dir", str(ROOT / "backend"), "--host", "127.0.0.1",
         "--port", str(PORT), "--timeout-graceful-shutdown", "3", "--http", "app.lingering:LingeringHTTPProtocol"],
        cwd=ROOT, env=env, stdout=open(home / "server.log", "w", encoding="utf-8"), stderr=subprocess.STDOUT,
        creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0,
    )
    for _ in range(120):
        try:
            call("GET", "/api/health", timeout=2)
            return p
        except Exception:
            time.sleep(0.5)
    p.kill()
    raise RuntimeError("評価用のサーバーが起動しませんでした（server.log を見てください）")


def stop_server(p: subprocess.Popen) -> None:
    if os.name == "nt":
        import signal

        p.send_signal(signal.CTRL_BREAK_EVENT)
    else:
        p.terminate()
    try:
        p.wait(timeout=30)
    except subprocess.TimeoutExpired:
        p.kill()


def wait_engine(timeout: float = 300) -> dict:
    t0 = time.time()
    while (e := call("GET", "/api/engine"))["state"] not in ("ready", "not_loaded"):
        if time.time() - t0 > timeout:
            raise RuntimeError(f"LM Studio が使える状態になりませんでした：{e['message']}")
        time.sleep(3)
    return e


def import_doc(case) -> dict:
    doc = call("POST", "/api/documents", file=DOCS / case.file, timeout=600)
    while (d := call("GET", f"/api/documents/{doc['id']}"))["status"] == "parsing":
        time.sleep(1)
    return d


def run_case(case, home: Path, out_dir: Path, history: int | None, glossary_mode: str | None) -> dict:
    d = import_doc(case)
    if d["status"] != "ready":
        return {"error": d.get("error_message")}
    sections = case.sections
    if case.section_titles:
        sections = [s["index"] for s in d["sections"] if (s["title"] or "") in case.section_titles]
    glossary: list[dict] = []
    if glossary_mode == "auto":
        # 用語の自動抽出（対策 A）：画面で「用語を抽出」を押し、案をそのまま使ったときと同じ
        got = call("POST", f"/api/documents/{d['id']}/terms",
                   {"sections": sections, "context": case.preset_context}, timeout=600)
        glossary = [{"source": t["source"], "target": t["target"]} for t in got["items"] if t["target"]]
        (out_dir / f"{case.name}_glossary.json").write_text(json.dumps(got["items"], ensure_ascii=False, indent=1),
                                                             encoding="utf-8")
    options = {"form": "auto", "context": case.preset_context, "glossary": glossary,
               "history_pairs": history if history is not None else case.history_pairs}
    job = call("POST", "/api/jobs", {"document_id": d["id"], "range": {"sections": sections} if sections else None,
                                     "options": options})
    t0 = time.time()
    while (j := call("GET", f"/api/jobs/{job['id']}"))["status"] not in ("completed", "paused", "failed", "canceled"):
        time.sleep(5)
    elapsed = time.time() - t0
    items = call("GET", f"/api/jobs/{job['id']}/translations?limit=50000")["items"]
    # 範囲外のブロックは指標に含めない
    items = [i for i in items if i["status"] is not None]
    log_path = home / "logs" / "jobs" / f"{job['id']}.jsonl"
    chunk_log = [json.loads(l) for l in log_path.read_text(encoding="utf-8").splitlines()] if log_path.exists() else []
    md = call("GET", f"/api/jobs/{job['id']}/export?format=md")
    (out_dir / f"{case.name}_ja.md").write_text(md, encoding="utf-8")
    (out_dir / f"{case.name}_items.json").write_text(json.dumps({"job_id": job["id"], "items": items, "chunks": chunk_log},
                                                                ensure_ascii=False), encoding="utf-8")
    m = compute(items, case.terms, chunk_log)
    m.update({"glossary_terms": len(glossary), "status": j["status"], "error": j["error_message"], "detected_form": j["detected_form"],
              "seconds": round(elapsed), "sections": sections})
    return m


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    ap = argparse.ArgumentParser()
    ap.add_argument("label")
    ap.add_argument("--cases", help="カンマ区切りで、評価する文書を絞る")
    ap.add_argument("--history", type=int, help="対訳履歴の数を、すべての文書で上書きする")
    ap.add_argument("--glossary", choices=["auto"], help="用語の自動抽出を使う（対策 A）")
    ap.add_argument("--list", action="store_true", help="翻訳せず、文書の章の一覧だけを表示する")
    args = ap.parse_args()

    out_dir = RESULTS / f"{datetime.now():%Y%m%d-%H%M}_{args.label}"
    out_dir.mkdir(parents=True, exist_ok=True)
    home = Path(tempfile.mkdtemp(prefix="dt-eval-"))
    server = start_server(home)
    try:
        if args.list:
            for case in CASES:
                d = import_doc(case)
                print(f"== {case.name} ({d['status']}) tokens={d.get('token_estimate')}")
                for s in d.get("sections", []):
                    mark = "*" if case.section_titles and (s["title"] or "") in case.section_titles else " "
                    print(f" {mark}{s['index']:3d} {s['token_estimate']:6d}  {s['title']}")
            return
        engine = wait_engine()
        summary = {"label": args.label, "started": datetime.now().isoformat(timespec="seconds"),
                   "engine": {k: engine[k] for k in ("model", "context_length", "parallel", "state")},
                   "history_override": args.history, "glossary": args.glossary, "cases": {}}
        wanted = set(args.cases.split(",")) if args.cases else None
        for case in CASES:
            if wanted and case.name not in wanted:
                continue
            print(f"[{datetime.now():%H:%M:%S}] {case.name} …", flush=True)
            m = run_case(case, home, out_dir, args.history, args.glossary)
            summary["cases"][case.name] = m
            e = call("GET", "/api/engine")
            if e["state"] == "ready":
                summary["engine"] = {k: e[k] for k in ("model", "context_length", "parallel", "state")}
            print(f"    {m.get('status')} {m.get('seconds')}s review={m.get('review')} "
                  f"terms_inconsistent={m.get('term_inconsistent')} requests={m.get('requests')}", flush=True)
            (out_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    finally:
        stop_server(server)
    print(f"結果：{out_dir}")


if __name__ == "__main__":
    main()
