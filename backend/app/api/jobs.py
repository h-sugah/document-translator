"""翻訳ジョブ（基本設計書 6.2〜6.4）。"""
from __future__ import annotations

import asyncio
import json
from typing import Literal
from urllib.parse import quote

from fastapi import APIRouter, Header, Request
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field

from app.api.errors import ApiError, not_found
from app.db import repo
from app.exporters.bundle import build_export, safe_name
from app.figures import figures_dir
from app.jobs.estimate import estimate_seconds
from app.jobs.manager import JobError, create_job, retranslate
from app.translation.engines.base import GlossaryEntry
from app.translation.translator import TranslationOptions

router = APIRouter(prefix="/api/jobs")


class JobOptions(BaseModel):
    source_lang: str | None = None
    form: Literal["auto", "plain", "polite", "none"] = "auto"
    context: str | None = Field(None, max_length=2000)
    glossary: list[GlossaryEntry] = Field(default_factory=list)
    history_pairs: int = Field(1, ge=0, le=5)
    preset: str | None = None


class JobRange(BaseModel):
    sections: list[int] | None = None


class CreateJob(BaseModel):
    document_id: str
    range: JobRange | None = None
    options: JobOptions = JobOptions()


def _job_json(row, title: str | None = None) -> dict:
    return {
        "id": row["id"], "document_id": row["document_id"], "document_title": title, "status": row["status"],
        "options": json.loads(row["options_json"]), "detected_form": row["detected_form"], "model": row["model"],
        "total_chunks": row["total_chunks"], "done_chunks": row["done_chunks"],
        "total_tokens": row["total_tokens"], "done_tokens": row["done_tokens"],
        "error_message": row["error_message"], "created_at": row["created_at"],
        "started_at": row["started_at"], "finished_at": row["finished_at"], "updated_at": row["updated_at"],
    }


@router.post("", status_code=201)
async def post_job(body: CreateJob, request: Request):
    st = request.app.state
    o = body.options
    opts = TranslationOptions(
        target_lang=st.settings.translation.target_lang, source_lang=o.source_lang or None, form=o.form,
        context=(o.context or "").strip() or None, glossary=[g for g in o.glossary if g.source.strip()],
        history_pairs=o.history_pairs, ascii_spacing=st.settings.translation.ascii_spacing,
    )
    try:
        created = await create_job(st, body.document_id, opts, body.range.sections if body.range else None)
    except JobError as e:
        raise ApiError(404 if e.code == "DOCUMENT_NOT_FOUND" else 400, e.code, e.message)
    return {"id": created["id"], "status": "queued", "total_chunks": created["total_chunks"],
            "estimated_seconds": estimate_seconds(created["total_tokens"], created["total_chunks"], created["parallel"],
                                                  created["first_tokens"])}


async def _load_job(request: Request, job_id: str):
    def load(c):
        row = repo.get_job(c, job_id)
        if row is None:
            return None
        doc = repo.get_document_row(c, row["document_id"])
        return row, doc
    got = await request.app.state.db.run(load)
    if got is None:
        raise not_found("ジョブが見つかりません")
    return got


@router.get("/{job_id}")
async def get_job(job_id: str, request: Request):
    row, doc = await _load_job(request, job_id)
    return _job_json(row, doc["title"] if doc else None)


@router.get("/{job_id}/translations")
async def get_translations(job_id: str, request: Request, offset: int = 0, limit: int = 500,
                           status: str | None = None):
    row, _ = await _load_job(request, job_id)
    rows = await request.app.state.db.run(
        lambda c: repo.list_translations(c, job_id, row["document_id"], offset, min(limit, 50000), status))
    return {"items": [
        {"block_id": r["block_id"], "seq": r["seq"], "section_index": r["section_index"], "type": r["type"],
         "source_md": r["source_md"], "translatable": bool(r["translatable"]), "attrs": json.loads(r["attrs_json"]),
         "text_md": r["text_md"], "status": r["status"], "review_reason": r["review_reason"],
         "edit_count": r["edit_count"]}
        for r in rows
    ]}


class RetranslateOptions(BaseModel):
    form: Literal["auto", "plain", "polite", "none"] | None = None  # None はジョブと同じ
    context: str | None = Field(None, max_length=2000)  # None はジョブと同じ
    glossary: list[GlossaryEntry] | None = None  # None はジョブと同じ


class RetranslateBody(BaseModel):
    block_ids: list[str] = Field(min_length=1, max_length=5000)
    overwrite_edited: bool = False
    allow_model_change: bool = False  # ジョブを始めたときとモデルが違っても続ける
    options: RetranslateOptions = RetranslateOptions()


@router.post("/{job_id}/retranslate", status_code=202)
async def post_retranslate(job_id: str, body: RetranslateBody, request: Request):
    """部分再翻訳（基本設計書 5.12）。"""
    await _load_job(request, job_id)
    opts = body.options.model_dump(exclude_none=True)
    if opts.get("form") == "auto":
        opts.pop("form")  # 「自動」はジョブで判定した文体のまま
    if "glossary" in opts:
        opts["glossary"] = [g for g in opts["glossary"] if g["source"].strip()]
    try:
        res = await retranslate(request.app.state, job_id, body.block_ids, body.overwrite_edited, opts,
                                body.allow_model_change)
    except JobError as e:
        raise ApiError(409 if e.code in ("JOB_BUSY", "MODEL_CHANGED") else 400, e.code, e.message, e.detail)
    return res


class EditBody(BaseModel):
    text_md: str = Field(max_length=200_000)


def _translation_json(r) -> dict:
    return {"block_id": r["block_id"], "text_md": r["text_md"], "status": r["status"],
            "review_reason": r["review_reason"]}


@router.patch("/{job_id}/translations/{block_id}")
async def edit_translation(job_id: str, block_id: str, body: EditBody, request: Request):
    """手動修正（基本設計書 5.12）。直す前の訳文は edits に残し、元に戻せるようにする。"""
    st = request.app.state
    row, _ = await _load_job(request, job_id)
    if row["status"] in ("queued", "running"):
        raise ApiError(409, "JOB_BUSY", "翻訳中は訳文を直せません。終わるのを待つか、一時停止してください")
    if not body.text_md.strip():
        raise ApiError(400, "INVALID_REQUEST", "訳文が空です")
    r = await st.db.run(lambda c: repo.edit_translation(c, job_id, block_id, body.text_md))
    if r is None:
        raise not_found("このブロックには訳文がありません")
    data = {**_translation_json(r), "edit_count": await st.db.run(
        lambda c: repo.edit_counts(c, job_id).get(block_id, 0))}
    st.bus.publish("translation.updated", {"job_id": job_id, **data})
    return data


@router.post("/{job_id}/translations/{block_id}/undo")
async def undo_translation(job_id: str, block_id: str, request: Request):
    st = request.app.state
    row, _ = await _load_job(request, job_id)
    if row["status"] in ("queued", "running"):
        raise ApiError(409, "JOB_BUSY", "翻訳中は元に戻せません")
    r = await st.db.run(lambda c: repo.undo_edit(c, job_id, block_id))
    if r is None:
        raise ApiError(400, "NOTHING_TO_UNDO", "元に戻せる修正がありません")
    data = {**_translation_json(r), "edit_count": await st.db.run(
        lambda c: repo.edit_counts(c, job_id).get(block_id, 0))}
    st.bus.publish("translation.updated", {"job_id": job_id, **data})
    return data


@router.get("/{job_id}/events")
async def job_events(job_id: str, request: Request, last_event_id: str | None = Header(None)):
    await _load_job(request, job_id)
    # 初めての接続では、このジョブの直近のイベントを送り直す（画面を開く前に始まった翻訳の途中経過を見せるため）
    last = int(last_event_id) if last_event_id and last_event_id.isdigit() else 0
    return StreamingResponse(
        request.app.state.bus.subscribe(last, predicate=lambda ev: ev.data.get("job_id") == job_id),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/{job_id}/pause")
async def pause(job_id: str, request: Request):
    await _load_job(request, job_id)
    await request.app.state.jobs.pause(job_id)
    return {"ok": True}


class ResumeBody(BaseModel):
    allow_model_change: bool = False  # ジョブを始めたときとモデルが違っても続ける


@router.post("/{job_id}/resume")
async def resume(job_id: str, request: Request, body: ResumeBody | None = None):
    await _load_job(request, job_id)
    try:
        await request.app.state.jobs.resume(job_id, body.allow_model_change if body else False)
    except JobError as e:
        raise ApiError(409, e.code, e.message, e.detail)
    return {"ok": True}


@router.post("/{job_id}/cancel")
async def cancel(job_id: str, request: Request):
    await _load_job(request, job_id)
    await request.app.state.jobs.cancel(job_id)
    return {"ok": True}


class _Tr:
    def __init__(self, r):
        self.text = r["text_md"] or ""
        self.status = r["status"]


@router.get("/{job_id}/export")
async def export(job_id: str, request: Request, format: Literal["md", "txt", "html"] = "md",
                 bilingual: bool = False, split: bool = False):
    """ダウンロード（基本設計書 5.13）。bilingual は対訳、split は章ごとに分けて ZIP にする。"""
    st = request.app.state
    row, doc_row = await _load_job(request, job_id)

    def load(c):
        return repo.load_document(c, row["document_id"]), repo.translation_map(c, job_id)

    doc, trs = await st.db.run(load)
    src = doc_row["source_filename"] or ""
    stem = src.rsplit(".", 1)[0] if "." in src and src != "貼り付けたテキスト" else (doc_row["title"] or "document")
    newline = "\r\n" if st.settings.export.newline == "crlf" else "\n"
    # 図を埋め込む HTML は大きくなることがあるため、ほかの処理を止めないように別のスレッドで作る
    f = await asyncio.to_thread(
        build_export, doc, {k: _Tr(v) for k, v in trs.items()}, format, bilingual, split, safe_name(stem, 80), newline,
        figures_dir(st.data_dir, row["document_id"]))
    ascii_name = "document" + f.filename[f.filename.rfind("_ja"):]
    return Response(
        f.body, media_type=f.media_type,
        headers={"Content-Disposition": f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(f.filename)}"},
    )
