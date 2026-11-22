"""ジョブの実行（基本設計書 5.5、5.6、5.9）。

- ジョブは同時に1つだけ実行し、ほかは実行待ちの列に並べる。
- 1つのジョブの中では、区間（part）をワーカーが取り合って並列に翻訳する。区間の中は順番どおり。
- 文体が「自動」のときは、区間0 の先頭のチャンクで文体を決めてから並列で始める。
- チャンクが終わるたびに DB に保存し、イベントを送る。再起動しても続きから再開できる。
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from collections import deque
from pathlib import Path
from typing import Any

from app.config import active_model, engine_kind
from app.db import repo
from app.db.repo import ChunkRec
from app.translation.chunker import build_chunks, join_pieces, make_parts, max_source_tokens
from app.translation.document import MAX_STYLE_CHUNKS, build_context
from app.translation.budget import TokenBudget
from app.translation.engines.base import (
    EngineError,
    EngineUnavailable,
    GlossaryEntry,
    KvCacheFull,
    ModelNotLoaded,
)
from app.translation.style import decide_form, detect_form, mismatch_ratio
from app.translation.tokens import TokenEstimator
from app.translation.translator import ChunkResult, ChunkTranslator, TranslationOptions

log = logging.getLogger("app.jobs")
DELTA_INTERVAL = 0.2
FIRST_CHUNK_TOKENS = 400  # 文体の判定に使う最初のチャンクの上限（文が十数個入る大きさ）
KV_BUDGET_RATIO = 0.9  # コンテキスト長のうち、同時に予約してよい割合


class JobError(Exception):
    def __init__(self, code: str, message: str, detail: dict | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail or {}


def check_model(state: Any, job: Any) -> None:
    """ジョブを始めたときと、今の設定のモデルが違えば JobError（MODEL_CHANGED）にする（2026-11-21）。

    続けると、違うモデルの訳文が1つの結果に混ざる（訳語や文体がそろわなくなる）ため、利用者に確かめてもらう。
    まだ何も訳していないジョブは、始めるときに今のモデルを記録し直すので、確かめない。
    """
    current = active_model(state.settings)
    if job["model"] == current or not job["done_chunks"]:
        return
    raise JobError(
        "MODEL_CHANGED",
        f"このジョブは「{job['model']}」で訳しましたが、今の設定のモデルは「{current}」です。"
        f"続けると、「{current}」の訳文が混ざり、訳語や文体がそろわなくなることがあります。",
        {"job_model": job["model"], "current_model": current},
    )


def parallel_of(state: Any, engine_parallel: int) -> int:
    p = state.settings.translation.parallel
    return engine_parallel if p == "auto" else int(p)


async def create_job(state: Any, document_id: str, options: TranslationOptions,
                     sections: list[int] | None) -> dict:
    """チャンクと区間に分けて DB に登録し、実行待ちの列に入れる。"""
    db = state.db
    doc = await db.run(lambda c: repo.load_document(c, document_id))
    if doc is None:
        raise JobError("DOCUMENT_NOT_FOUND", "文書が見つかりません")
    info = await state.engine.info()
    est = TokenEstimator()
    block_ids = None
    if sections is not None:
        wanted = set(sections)
        block_ids = {b.id for s, b in doc.iter_blocks() if s.index in wanted}
    # 文体を自動で判定するときは、最初のチャンク（1つだけで訳す）を小さくして、早く並列に移る
    first_max = FIRST_CHUNK_TOKENS if options.form == "auto" else None
    chunks = build_chunks(doc, max_source_tokens(info.context_length, state.settings.translation.chunk_tokens),
                          est, block_ids, first_max=first_max)
    if not chunks:
        raise JobError("NOTHING_TO_TRANSLATE", "翻訳する部分がありません")
    parallel = parallel_of(state, info.parallel)
    parts = make_parts(chunks, parallel)
    ids = [[f"c_{uuid.uuid4().hex[:12]}" for _ in p] for p in parts]
    job_id = f"j_{uuid.uuid4().hex[:12]}"
    await db.run(lambda c: repo.create_job(c, job_id, document_id, options.model_dump(), info.model, parts, ids))
    state.jobs.submit(job_id)
    return {"id": job_id, "total_chunks": len(chunks), "total_tokens": sum(c.tokens for c in chunks),
            "parallel": parallel, "first_tokens": chunks[0].tokens if first_max else 0}


RUNNING_STATES = ("queued", "running")


def _contiguous_runs(doc, selected: set[str]) -> list[list[str]]:
    """選んだブロックを、文書の中で連続するまとまりに分ける（訳すブロックが間に挟まれば切れる）。"""
    runs: list[list[str]] = [[]]
    for _, b in doc.iter_blocks():
        if b.id in selected:
            runs[-1].append(b.id)
        elif b.translatable and runs[-1]:
            runs.append([])
    return [r for r in runs if r]


async def retranslate(state: Any, job_id: str, block_ids: list[str], overwrite_edited: bool,
                      options: dict, allow_model_change: bool = False) -> dict:
    """部分再翻訳（基本設計書 5.12）。選んだブロックだけをチャンクにして、実行待ちの列の先頭に入れる。"""
    db = state.db
    job = await db.run(lambda c: repo.get_job(c, job_id))
    if job is None:
        raise JobError("JOB_NOT_FOUND", "ジョブが見つかりません")
    if job["status"] in RUNNING_STATES:
        raise JobError("JOB_BUSY", "翻訳中は翻訳し直せません。終わるのを待つか、一時停止してください")
    if not allow_model_change:
        check_model(state, job)
    doc = await db.run(lambda c: repo.load_document(c, job["document_id"]))
    trs = await db.run(lambda c: repo.translation_map(c, job_id))
    translatable = {b.id for _, b in doc.iter_blocks() if b.translatable}
    selected = {
        b for b in block_ids
        if b in translatable and (overwrite_edited or (trs.get(b) is None or trs[b]["status"] != "edited"))
    }
    if not selected:
        raise JobError("NOTHING_TO_TRANSLATE", "翻訳し直すブロックがありません（手で直したブロックは上書きしない設定です）")

    info = await state.engine.info()
    est = TokenEstimator()
    max_src = max_source_tokens(info.context_length, state.settings.translation.chunk_tokens)
    groups = [build_chunks(doc, max_src, est, set(run)) for run in _contiguous_runs(doc, selected)]
    groups = [g for g in groups if g]
    ids = [[f"c_{uuid.uuid4().hex[:12]}" for _ in g] for g in groups]
    opts = {**options, "overwrite_edited": overwrite_edited}
    await db.run(lambda c: repo.add_retranslate_chunks(c, job_id, groups, ids, opts))
    prev = job["status"]
    await db.run(lambda c: repo.set_job(c, job_id, status="queued"))
    state.bus.publish("job.status", {"job_id": job_id, "status": "queued"})
    state.jobs.submit(job_id, front=True, only={i for g in ids for i in g}, restore=prev)
    return {"chunks": sum(len(g) for g in groups), "blocks": len(selected)}


class JobManager:
    def __init__(self, state: Any, log_dir: Path | None = None):
        self.st = state
        self.log_dir = log_dir
        self.queue: deque[str] = deque()
        self._wake = asyncio.Event()
        self._task: asyncio.Task | None = None
        self.current: "JobRun | None" = None
        # 部分再翻訳：ジョブ → （実行するチャンク、終わったら戻す状態）
        self.restricted: dict[str, tuple[set[str], str]] = {}

    # --- 起動・停止 -----------------------------------------------------------

    async def start(self) -> None:
        queued = await self.st.db.run(repo.recover_after_restart)
        self.queue.extend(queued)
        self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        """ツールの終了：実行中のジョブを一時停止にして、状態を DB に残してから止める。"""
        run = self.current
        if run:
            run.shutdown = True
            run.request("pause")
            await run.cancel_tasks()
            end = time.monotonic() + 5
            while self.current is run and time.monotonic() < end:
                await asyncio.sleep(0.05)
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass

    # --- 操作 ---------------------------------------------------------------

    def submit(self, job_id: str, front: bool = False, only: set[str] | None = None,
               restore: str | None = None) -> None:
        if only is not None:
            ids, _ = self.restricted.get(job_id, (set(), restore))
            self.restricted[job_id] = (ids | only, restore or "completed")
        if job_id in self.queue or (self.current and self.current.job_id == job_id):
            return
        (self.queue.appendleft if front else self.queue.append)(job_id)
        self._wake.set()

    async def _set_status(self, job_id: str, status: str, **extra) -> None:
        await self.st.db.run(lambda c: repo.set_job(c, job_id, status=status, **extra))
        self.st.bus.publish("job.status", {"job_id": job_id, "status": status, **extra})

    async def pause(self, job_id: str) -> None:
        """一時停止はすぐに止める。受け取り途中のチャンクは捨て、再開したときに最初から訳し直す。"""
        if self.current and self.current.job_id == job_id:
            self.current.request("pause")
            await self.current.cancel_tasks()
        elif job_id in self.queue:
            self.queue.remove(job_id)
            _, restore = self.restricted.pop(job_id, (None, "paused"))
            await self._set_status(job_id, restore if restore in ("completed", "canceled") else "paused",
                                   error_message=None)

    async def resume(self, job_id: str, allow_model_change: bool = False) -> None:
        row = await self.st.db.run(lambda c: repo.get_job(c, job_id))
        if row is None or row["status"] not in ("paused", "failed"):
            return
        if not allow_model_change:
            check_model(self.st, row)
        await self._set_status(job_id, "queued", error_message=None)
        self.submit(job_id)

    async def cancel(self, job_id: str) -> None:
        if self.current and self.current.job_id == job_id:
            self.current.request("cancel")
            await self.current.cancel_tasks()
        else:
            if job_id in self.queue:
                self.queue.remove(job_id)
            self.restricted.pop(job_id, None)
            row = await self.st.db.run(lambda c: repo.get_job(c, job_id))
            if row is not None and row["status"] not in ("completed", "canceled"):
                await self._set_status(job_id, "canceled")

    async def wait_idle(self, timeout: float = 30.0) -> None:
        """テスト用：実行待ちと実行中のジョブがなくなるまで待つ。"""
        end = time.monotonic() + timeout
        while (self.queue or self.current) and time.monotonic() < end:
            await asyncio.sleep(0.01)

    # --- 実行 ---------------------------------------------------------------

    async def _loop(self) -> None:
        while True:
            while not self.queue:
                self._wake.clear()
                await self._wake.wait()
            job_id = self.queue.popleft()
            run = JobRun(self, job_id)
            self.current = run
            try:
                await run.run()
            except Exception as e:  # 想定外の例外
                log.exception("ジョブ %s が失敗しました", job_id)
                await self._set_status(job_id, "failed", error_message=f"想定外のエラー：{e}")
            finally:
                self.current = None


class JobRun:
    def __init__(self, mgr: JobManager, job_id: str):
        self.mgr = mgr
        self.st = mgr.st
        self.job_id = job_id
        self.control = "run"
        self.tasks: list[asyncio.Task] = []
        self.engine_error: EngineError | None = None
        self.pieces: dict[str, dict[int, dict]] = {}  # block_id → index → 結果
        self.piece_count: dict[str, int] = {}
        self.block_type: dict[str, str] = {}
        self._counted: set[str] = set()
        self.shutdown = False  # ツールの終了で止めたか

    def request(self, control: str) -> None:
        if self.control != "cancel":
            self.control = control

    async def cancel_tasks(self) -> None:
        for t in self.tasks:
            t.cancel()
        if self.tasks:
            await asyncio.gather(*self.tasks, return_exceptions=True)

    def publish(self, type_: str, data: dict) -> None:
        self.st.bus.publish(type_, {"job_id": self.job_id, **data})

    async def db(self, fn):
        return await self.st.db.run(fn)

    # --- 本体 ---------------------------------------------------------------

    async def run(self) -> None:
        job = await self.db(lambda c: repo.get_job(c, self.job_id))
        if job is None or job["status"] != "queued":
            return
        self.doc = await self.db(lambda c: repo.load_document(c, job["document_id"]))
        self.opts = TranslationOptions.model_validate(json.loads(job["options_json"]))
        self.chunks = await self.db(lambda c: repo.load_chunks(c, self.job_id))
        self.titles = {s.index: s.title for s in self.doc.sections}
        self.section_of = {b.id: s.index for s, b in self.doc.iter_blocks()}
        for ch in self.chunks:
            for p in ch.pieces:
                self.piece_count[p.block_id] = p.count
                self.block_type[p.block_id] = p.block_type
            if ch.status == "done":
                self._remember(ch)
        # 部分再翻訳なら、指定されたチャンクだけを実行し、終わったら元の状態に戻す
        restricted = self.mgr.restricted.pop(self.job_id, None)
        self.only: set[str] | None = restricted[0] if restricted else None
        self.restore: str | None = restricted[1] if restricted else None
        trs = await self.db(lambda c: repo.translation_map(c, self.job_id))
        self.trans = {k: v["text_md"] for k, v in trs.items() if v["text_md"]}

        engine = self.st.engine
        info = await engine.info()
        self.parallel = parallel_of(self.st, info.parallel)
        self.est = TokenEstimator()
        # LM Studio のコンテキスト長は、並列の処理全体で分け合う上限（障害調査_コンテキスト超過.md）。
        # 予約の合計がその 9 割を超えないように、リクエストを待たせる
        self.budget = TokenBudget(int(info.context_length * KV_BUDGET_RATIO))
        self.tr = ChunkTranslator(engine, self.est, info.context_length,
                                  max_retries=self.st.settings.translation.max_retries,
                                  on_retry=self._on_retry, budget=self.budget, on_shrink=self._on_shrink)
        extra = {"started_at": repo.now()} if job["started_at"] is None else {}
        # まだ何も訳していなければ、実際に訳すモデル（今の設定）を記録する（待っている間に設定を変えたとき）
        if not any(ch.status == "done" for ch in self.chunks) and job["model"] != active_model(self.st.settings):
            extra["model"] = active_model(self.st.settings)
        await self.mgr._set_status(self.job_id, "running", error_message=None, **extra)
        self.t0 = time.perf_counter()
        self.run_src_tokens = 0
        self.run_completion_tokens = 0

        if self.only is not None:  # 部分再翻訳では文体を判定し直さない
            mode = self.opts.form
            form = mode if mode in ("plain", "polite") else (job["detected_form"] if mode == "auto" else None)
            await self._run_parts(form)
            await self._finish()
            return
        # 文体の判定も、中止のときに打ち切れるようにタスクにする
        task = asyncio.create_task(self._decide_form(job["detected_form"]))
        self.tasks = [task]
        try:
            form = await task
        except asyncio.CancelledError:
            if self.control == "run":
                raise  # ツールの終了など、外からの取り消し
            form = None
        self.tasks = []
        if self.control == "run" and self.engine_error is None:
            await self._run_parts(form)
        await self._finish()

    async def _decide_form(self, detected: str | None) -> str | None:
        mode = self.opts.form
        if mode in ("plain", "polite"):
            return mode
        if mode == "none":
            return None
        if detected:
            return detected
        # 区間0 の先頭から、最大3チャンクで文体を決める（ほかのワーカーは待つ）
        part0 = [c for c in self.chunks if c.part_index == 0]
        used: list[ChunkRec] = []
        style = None
        for ch in part0[:MAX_STYLE_CHUNKS]:
            if self.control != "run":
                return None
            if ch.status != "done":
                ok = await self._guarded(self._translate(ch, None))
                if not ok:
                    return None
            used.append(ch)
            texts = [c.output for c in used]
            style = detect_form(texts)
            if style.form:
                break
        if not used:
            return None
        if not style or not style.form:
            style = decide_form([c.output for c in used])
        form = style.form
        await self.db(lambda c: repo.set_job(c, self.job_id, detected_form=form))
        self.publish("style.detected", {"form": form, "polite": style.polite, "plain": style.plain})
        for ch in used:  # 判定に使ったチャンクで、違う文体の文が多いものは訳し直す
            if mismatch_ratio([ch.output], form) >= 0.3:
                ok = await self._guarded(self._translate(ch, form))
                if not ok:
                    break
        return form

    async def _run_parts(self, form: str | None) -> None:
        parts: dict[int, list[ChunkRec]] = {}
        for ch in self.chunks:
            if self.only is None or ch.id in self.only:
                parts.setdefault(ch.part_index, []).append(ch)
        pending = asyncio.Queue()
        for pi, chs in sorted(parts.items()):
            if any(c.status not in ("done", "skipped") for c in chs):
                pending.put_nowait(pi)

        async def worker() -> None:
            while self.control == "run":
                try:
                    pi = pending.get_nowait()
                except asyncio.QueueEmpty:
                    return
                for ch in parts[pi]:
                    if self.control != "run":
                        return
                    if ch.status in ("done", "skipped"):
                        continue
                    if not await self._guarded(self._translate(ch, form)):
                        return

        self.tasks = [asyncio.create_task(worker()) for _ in range(max(1, self.parallel))]
        results = await asyncio.gather(*self.tasks, return_exceptions=True)
        self.tasks = []
        for res in results:  # 想定外の例外は隠さずに上へ伝える
            if isinstance(res, Exception):
                raise res

    async def _guarded(self, coro) -> bool:
        """LM Studio の障害ならジョブを止める。False を返したら呼び出し側は進まない。"""
        try:
            await coro
            return True
        except (EngineUnavailable, ModelNotLoaded, KvCacheFull) as e:
            if self.engine_error is None:
                self.engine_error = e
            self.request("pause")
            return False

    def _on_shrink(self, capacity: int) -> None:
        log.info("ジョブ %s：コンテキストが足りないため、予約の上限を %d トークンに下げました", self.job_id, capacity)

    def _on_retry(self, attempt: int, max_retries: int, message: str, wait: float) -> None:
        """LM Studio につながらず、間を空けてやり直すとき：画面に知らせる。"""
        self.publish("job.retrying", {"attempt": attempt, "max": max_retries, "message": message,
                                      "wait_seconds": wait})

    def _error_message(self, e: EngineError) -> str:
        """画面に出すエラーの文。何をすればよいかまで書く。"""
        if isinstance(e, ModelNotLoaded):
            return f"LM Studio でモデル（{self.st.settings.lmstudio.model}）を読み込んでから、「再開」を押してください"
        if isinstance(e, KvCacheFull):
            return ("LM Studio のコンテキスト長が足りません。同時に訳す量を減らしても解消しませんでした。"
                    "LM Studio でモデルのコンテキスト長を増やすか（例：16384）、並列数を減らして読み込み直してから、"
                    "「再開」を押してください")
        if engine_kind() == "mlx":
            return f"{e.message}。「再開」を押すと、MLX のサーバーを起動し直して続きから訳します"
        return f"{e.message}。LM Studio を起動してサーバーを開始し、「再開」を押してください"

    async def _finish(self) -> None:
        await self.db(lambda c: c.execute(
            "UPDATE chunks SET status = 'pending' WHERE job_id = ? AND status = 'running'", (self.job_id,)))
        if self.shutdown and self.engine_error is None:
            await self.mgr._set_status(
                self.job_id, "paused" if self.only is None else (self.restore or "completed"),
                error_message="ツールを終了したため一時停止しました。「再開」で続きから翻訳します" if self.only is None else None)
            return
        if self.only is not None:
            # 部分再翻訳：止めた・失敗した場合も含め、元の状態に戻す（未実行のチャンクは「訳し直さない」ことにする）
            await self.db(lambda c: c.execute(
                "UPDATE chunks SET status = 'skipped' WHERE job_id = ? AND kind = 'retranslate' AND status = 'pending'",
                (self.job_id,)))
            for ch in self.chunks:
                if ch.id in self.only and ch.status != "done":
                    ch.status = "skipped"
            restore = self.restore if self.restore in ("completed", "canceled", "paused", "failed") else "completed"
            msg = self._error_message(self.engine_error) if self.engine_error is not None else None
            await self.mgr._set_status(self.job_id, restore, error_message=msg)
            if self.engine_error is not None:
                self.publish("job.paused_by_error", {"code": self.engine_error.code, "message": msg})
            return
        if self.control == "cancel":
            await self.mgr._set_status(self.job_id, "canceled", finished_at=repo.now())
        elif self.engine_error is not None:
            e = self.engine_error
            msg = self._error_message(e)
            await self.mgr._set_status(self.job_id, "paused", error_message=msg)
            self.publish("job.paused_by_error", {"code": e.code, "message": msg})
        elif self.control == "pause":
            await self.mgr._set_status(self.job_id, "paused", error_message=None)
        elif all(c.status in ("done", "skipped") for c in self.chunks):
            await self.mgr._set_status(self.job_id, "completed", finished_at=repo.now(), error_message=None)
        else:
            await self.mgr._set_status(self.job_id, "paused", error_message="翻訳が終わっていない部分があります")

    # --- 1チャンク ------------------------------------------------------------

    def _history(self, ch: ChunkRec) -> list[tuple[str, str]]:
        n = max(self.opts.history_pairs, 0)
        if not n:
            return []
        prev = [c for c in self.chunks
                if c.part_index == ch.part_index and c.seq < ch.seq and c.status == "done" and c.result]
        if prev:
            return [(c.source, c.output) for c in prev[-n:]]
        if ch.kind != "retranslate":
            # 区間の最初のチャンク：それより前で訳し終わったチャンクを手本にする（少なくとも文体の判定に使った
            # 最初のチャンクは、並列の翻訳より先に終わっている）。区間をまたいで訳語・文体・書き方がずれるのを防ぐ
            # （実機の確認で、「%」と「％」、「クリアランスプログラム」と「クリアランスセール」のずれが見つかった）
            idx = self.chunks.index(ch)
            before = [c for c in self.chunks[:idx] if c.kind == "normal" and c.status == "done" and c.result]
            return [(c.source, c.output) for c in before[-n:]]
        # 部分再翻訳の先頭：文書の中で直前にある、訳し済みのブロックを履歴にする（前後の流れに合わせるため）
        first = ch.pieces[0].block_id
        before: list[tuple[str, str]] = []
        for _, b in self.doc.iter_blocks():
            if b.id == first:
                break
            if b.translatable and self.trans.get(b.id):
                before.append((b.source_md, self.trans[b.id]))
        return before[-n:]

    def _chunk_options(self, ch: ChunkRec, form: str | None) -> tuple[TranslationOptions, str | None, bool]:
        """部分再翻訳のチャンクは、その時に指定したオプション（文体・文脈・用語）で訳す。"""
        o = ch.options or {}
        opts = self.opts
        update: dict = {}
        if o.get("context") is not None:
            update["context"] = o["context"].strip() or None
        if o.get("glossary") is not None:
            update["glossary"] = [GlossaryEntry(**g) for g in o["glossary"] if g.get("source", "").strip()]
        if update:
            opts = opts.model_copy(update=update)
        if o.get("form") in ("plain", "polite"):
            form = o["form"]
        elif o.get("form") == "none":
            form = None
        return opts, form, bool(o.get("overwrite_edited"))

    async def _translate(self, ch: ChunkRec, form: str | None) -> None:
        ch.status = "running"
        await self.db(lambda c: repo.set_chunk(c, ch.id, status="running"))
        block_ids = list(dict.fromkeys(p.block_id for p in ch.pieces))
        self.publish("chunk.started", {"chunk_id": ch.id, "part": ch.part_index, "block_ids": block_ids})
        section = self.section_of.get(ch.pieces[0].block_id)
        opts, form, overwrite = self._chunk_options(ch, form)
        ctx = build_context(opts.context, self.doc.title, self.titles.get(section), self.est)

        buf: list[str] = []
        last = [time.perf_counter()]

        def on_delta(text: str) -> None:
            buf.append(text)
            t = time.perf_counter()
            if t - last[0] >= DELTA_INTERVAL:
                self.publish("chunk.delta", {"chunk_id": ch.id, "text": "".join(buf)})
                buf.clear()
                last[0] = t

        try:
            r: ChunkResult = await self.tr.translate(ch.pieces, opts, self._history(ch), ctx, form, on_delta)
        except BaseException:
            ch.status = "pending"
            raise
        if buf:
            self.publish("chunk.delta", {"chunk_id": ch.id, "text": "".join(buf)})

        result = [{"block_id": pr.piece.block_id, "index": pr.piece.index, "text": pr.text,
                   "reasons": pr.reasons, "error": pr.error} for pr in r.pieces]
        ch.result = result
        ch.status = "done"
        self._remember(ch)
        if ch.id not in self._counted:
            self.run_src_tokens += ch.src_tokens
            self._counted.add(ch.id)
        self.run_completion_tokens += r.completion_tokens

        completed = self._completed_blocks(block_ids)

        def save(c):
            repo.set_chunk(c, ch.id, status="done", attempts=r.requests, prompt_tokens=r.prompt_tokens,
                           completion_tokens=r.completion_tokens, duration_ms=int(r.duration * 1000),
                           result_json=json.dumps(result, ensure_ascii=False))
            written = []
            for b in completed:
                if repo.upsert_translation(c, self.job_id, b["block_id"], b["text_md"], b["status"],
                                           b["reasons"], ch.id, overwrite_edited=overwrite):
                    written.append(b)
                    self.trans[b["block_id"]] = b["text_md"]
            done = [x for x in self.chunks if x.status == "done"]
            repo.set_job(c, self.job_id, done_chunks=len(done), done_tokens=sum(x.src_tokens for x in done))
            return written, len(done), sum(x.src_tokens for x in done)

        written, done_chunks, done_tokens = await self.db(save)
        self._write_log(ch, r)
        self.publish("chunk.completed", {"chunk_id": ch.id, "translations": [
            {"block_id": b["block_id"], "text_md": b["text_md"], "status": b["status"],
             "review_reason": ",".join(b["reasons"]) or None} for b in written]})
        self._progress(done_chunks, done_tokens)

    def _remember(self, ch: ChunkRec) -> None:
        for res in ch.result or []:
            self.pieces.setdefault(res["block_id"], {})[res["index"]] = res

    def _completed_blocks(self, block_ids: list[str]) -> list[dict]:
        out = []
        for bid in block_ids:
            got = self.pieces.get(bid, {})
            if len(got) < self.piece_count.get(bid, 1):
                continue  # 分けたブロックの残りがまだ
            prs = [got[i] for i in sorted(got)]
            reasons = sorted({x for p in prs for x in p["reasons"]})
            status = "error" if any(p["error"] for p in prs) else ("needs_review" if reasons else "done")
            out.append({"block_id": bid, "text_md": join_pieces(self.block_type[bid], [p["text"] for p in prs]),
                        "status": status, "reasons": reasons})
        return out

    def _progress(self, done_chunks: int, done_tokens: int) -> None:
        total_tokens = sum(c.src_tokens for c in self.chunks)
        elapsed = time.perf_counter() - self.t0
        tps = self.run_completion_tokens / elapsed if elapsed > 0 and self.run_completion_tokens else None
        rate = self.run_src_tokens / elapsed if elapsed > 0 and self.run_src_tokens else None
        eta = int((total_tokens - done_tokens) / rate) if rate else None
        self.publish("job.progress", {
            "done_chunks": done_chunks, "total_chunks": len(self.chunks), "done_tokens": done_tokens,
            "total_tokens": total_tokens, "tokens_per_sec": round(tps, 1) if tps else None, "eta_seconds": eta,
        })

    def _write_log(self, ch: ChunkRec, r: ChunkResult) -> None:
        if self.mgr.log_dir is None:
            return
        try:
            d = self.mgr.log_dir / "jobs"
            d.mkdir(parents=True, exist_ok=True)
            rec = {"ts": repo.now(), "chunk": ch.id, "part": ch.part_index, "requests": r.requests,
                   "prompt_tokens": r.prompt_tokens, "completion_tokens": r.completion_tokens,
                   "duration_ms": int(r.duration * 1000),
                   "review": sorted({x for p in r.pieces for x in p.reasons}),
                   "auto_retried": sum(1 for p in r.pieces if p.retried)}
            if self.st.settings.logging.log_text:
                rec["source"], rec["output"] = r.source, r.output
            with (d / f"{self.job_id}.jsonl").open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        except OSError:
            log.warning("ジョブのログを書けませんでした", exc_info=True)
