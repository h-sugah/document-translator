"""文書の取り込み・一覧・構成（基本設計書 6.2、6.3）。"""
from __future__ import annotations

import asyncio
import json
import logging
import uuid
from pathlib import Path

from fastapi import APIRouter, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, ValidationError

from app.api.errors import ApiError, not_found
from app.db import repo
from app.figures import delete_figures, figure_path, figures_dir, media_type
from app.jobs.estimate import estimate_seconds
from app.jobs.manager import FIRST_CHUNK_TOKENS
from app.models.document import Document
from app.parsers import ParseError, ParseOptions, detect_format, parse_file, parse_text
from app.translation.chunker import max_source_tokens
from app.translation.engines.base import EngineError
from app.translation.terms import extract_terms, pick_sample, suggest_translations
from app.translation.tokens import TokenEstimator

router = APIRouter(prefix="/api/documents")
log = logging.getLogger("app.documents")


def _token_estimate(doc: Document) -> int:
    est = TokenEstimator()
    return sum(est.estimate(b.source_md) for _, b in doc.iter_blocks() if b.translatable)


async def _store_parsed(state, doc: Document) -> None:
    tokens = _token_estimate(doc)
    await state.db.run(lambda c: repo.save_parsed(c, doc, tokens))


# アップロードのときに変えてよい解析の設定（PDF の扱いだけ）。EPUB の安全のための上限は設定ファイルの値で固定する
_UPLOAD_OPTION_KEYS = {"remove_header_footer", "translate_references", "section_pages"}


def _parse_options(base: ParseOptions, raw) -> ParseOptions:
    try:
        update = json.loads(raw)
        if not isinstance(update, dict):
            raise ValueError
        allowed = {k: v for k, v in update.items() if k in _UPLOAD_OPTION_KEYS}
        options = ParseOptions.model_validate({**base.model_dump(), **allowed})
    except (ValueError, ValidationError):
        raise ApiError(400, "INVALID_REQUEST", "解析の設定（options）が正しくありません")
    if not 1 <= options.section_pages <= 200:
        raise ApiError(400, "INVALID_REQUEST", "解析の設定（options）が正しくありません")
    return options


class PasteBody(BaseModel):
    text: str
    title: str | None = None


@router.post("", status_code=202)
async def create_document(request: Request):
    st = request.app.state
    ctype = request.headers.get("content-type", "")
    doc_id = f"d_{uuid.uuid4().hex[:12]}"

    if ctype.startswith("application/json"):
        body = PasteBody.model_validate(await request.json())
        if not body.text.strip():
            raise ApiError(400, "INVALID_REQUEST", "テキストが空です")
        first = body.text.strip().splitlines()[0].lstrip("#").strip()
        doc = parse_text(body.text, doc_id, (body.title or first)[:60] or "貼り付けたテキスト")
        await st.db.run(lambda c: repo.insert_document(c, doc_id, "貼り付けたテキスト", "txt", "", doc.title))
        await _store_parsed(st, doc)
        return {"id": doc_id, "status": "ready"}

    form = await request.form()
    upload = form.get("file")
    if not isinstance(upload, UploadFile) and not hasattr(upload, "read"):
        raise ApiError(400, "INVALID_REQUEST", "ファイルがありません")
    options = ParseOptions(
        remove_header_footer=st.settings.pdf.remove_header_footer,
        translate_references=st.settings.pdf.translate_references,
        section_pages=st.settings.pdf.section_pages,
        epub_max_entries=st.settings.limits.epub_max_entries,
        epub_max_uncompressed_mb=st.settings.limits.epub_max_uncompressed_mb,
    )
    if form.get("options"):
        options = _parse_options(options, form["options"])
    options.figures_dir = figures_dir(st.data_dir, doc_id)

    filename = Path(upload.filename or "document").name
    limit = st.settings.limits.max_upload_mb * 1024 * 1024
    head = await upload.read(128)
    try:
        fmt = detect_format(filename, head)
    except ParseError as e:
        raise ApiError(400, e.code, e.message)

    uploads = st.data_dir / "uploads"
    uploads.mkdir(parents=True, exist_ok=True)
    stored = uploads / f"{doc_id}{Path(filename).suffix.lower()}"
    size = len(head)
    with stored.open("wb") as f:
        f.write(head)
        while chunk := await upload.read(1024 * 1024):
            size += len(chunk)
            if size > limit:
                f.close()
                stored.unlink(missing_ok=True)
                raise ApiError(413, "FILE_TOO_LARGE",
                               f"ファイルが大きすぎます（上限 {st.settings.limits.max_upload_mb}MB）")
            f.write(chunk)

    await st.db.run(lambda c: repo.insert_document(c, doc_id, filename, fmt, str(stored), Path(filename).stem))
    st.bus.publish("document.status", {"document_id": doc_id, "status": "parsing"})

    async def parse() -> None:
        try:
            doc = await asyncio.to_thread(parse_file, stored, doc_id, filename, options)
            await _store_parsed(st, doc)
            st.bus.publish("document.parsed", {"document_id": doc_id, "status": "ready"})
        except ParseError as e:
            delete_figures(st.data_dir, doc_id)
            await st.db.run(lambda c: repo.fail_document(c, doc_id, e.message))
            st.bus.publish("document.failed", {"document_id": doc_id, "status": "failed", "message": e.message})
        except Exception as e:  # 解析中の想定外の例外
            log.exception("解析に失敗しました: %s", filename)
            msg = f"ファイルを読み込めませんでした：{e}"
            delete_figures(st.data_dir, doc_id)
            await st.db.run(lambda c: repo.fail_document(c, doc_id, msg))
            st.bus.publish("document.failed", {"document_id": doc_id, "status": "failed", "message": msg})

    task = asyncio.create_task(parse())
    st.background.add(task)
    task.add_done_callback(st.background.discard)
    return {"id": doc_id, "status": "parsing"}


@router.get("")
async def list_documents(request: Request):
    rows = await request.app.state.db.run(repo.list_documents)
    return {"documents": rows}


@router.get("/{doc_id}")
async def get_document(doc_id: str, request: Request):
    st = request.app.state

    def load(c):
        row = repo.get_document_row(c, doc_id)
        if row is None:
            return None
        return row, repo.section_summaries(c, doc_id), repo.section_sources(c, doc_id), repo.jobs_of_document(c, doc_id)

    got = await st.db.run(load)
    if got is None:
        raise not_found("文書が見つかりません")
    row, sections, sources, jobs = got
    info = st.engine_info
    p = st.settings.translation.parallel
    parallel = info.parallel if p == "auto" else int(p)
    est = TokenEstimator()
    sec_list = []
    for s in sections:
        tokens = sum(est.estimate(t) for t in sources.get(s["idx"], []))
        sec_list.append({
            "index": s["idx"], "title": s["title"], "block_count": s["block_count"],
            "translatable_count": s["translatable_count"] or 0, "token_estimate": tokens,
            "pages": [s["page_from"], s["page_to"]] if s["page_from"] is not None else None,
        })
    max_src = max_source_tokens(info.context_length, st.settings.translation.chunk_tokens)
    # 文体が「自動」（初期値）なら、最初のチャンクは小さく、1つだけで訳す
    auto = st.settings.translation.default_form == "auto"
    first = min(FIRST_CHUNK_TOKENS, row["token_estimate"]) if auto else 0
    chunks = max(1, (1 if first else 0) + -(-(row["token_estimate"] - first) // max_src))
    return {
        "id": row["id"], "title": row["title"], "source_format": row["source_format"],
        "source_filename": row["source_filename"], "status": row["status"], "error_message": row["error_message"],
        "block_count": row["block_count"], "token_estimate": row["token_estimate"],
        "estimated_seconds": estimate_seconds(row["token_estimate"], chunks, parallel, first), "parallel": parallel,
        "created_at": row["created_at"], "sections": sec_list,
        "jobs": [{"id": j["id"], "status": j["status"], "created_at": j["created_at"],
                  "done_chunks": j["done_chunks"], "total_chunks": j["total_chunks"]} for j in jobs],
    }


@router.get("/{doc_id}/blocks")
async def get_blocks(doc_id: str, request: Request, offset: int = 0, limit: int = 200, section: int | None = None):
    rows = await request.app.state.db.run(lambda c: repo.list_blocks(c, doc_id, offset, min(limit, 1000), section))
    return {"blocks": [
        {"id": r["id"], "seq": r["seq"], "section_index": r["section_index"], "type": r["type"],
         "source_md": r["source_md"], "translatable": bool(r["translatable"]), "attrs": json.loads(r["attrs_json"])}
        for r in rows
    ]}


@router.get("/{doc_id}/figures/{name}")
async def get_figure(doc_id: str, name: str, request: Request):
    """元の文書の図（基本設計書 5.15）。"""
    st = request.app.state
    # 文書の ID がデータベースにあることを確かめてから、フォルダー名に使う
    path = None
    if await st.db.run(lambda c: repo.get_document_row(c, doc_id)) is not None:
        path = figure_path(figures_dir(st.data_dir, doc_id), name)
    if path is None:
        raise not_found("図が見つかりません")
    return FileResponse(path, media_type=media_type(name), headers={
        "Cache-Control": "private, max-age=86400",
        "Cross-Origin-Resource-Policy": "same-origin",
        # EPUB の SVG を直接開いても、中のスクリプトを動かさない
        "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; img-src data:; sandbox; "
                                   "frame-ancestors 'none'",
    })


class TermsBody(BaseModel):
    sections: list[int] | None = None
    context: str | None = None
    source_lang: str | None = None
    translate: bool = True


@router.post("/{doc_id}/terms")
async def post_terms(doc_id: str, body: TermsBody, request: Request):
    """原文から用語の候補を取り出し、訳語の案を付ける（翻訳の質の改善 A）。"""
    st = request.app.state
    row = await st.db.run(lambda c: repo.get_document_row(c, doc_id))
    if row is None:
        raise not_found("文書が見つかりません")
    texts = await st.db.run(lambda c: repo.term_sources(c, doc_id, body.sections))
    found = extract_terms(texts)
    targets: dict[str, str] = {}
    if body.translate and found:
        try:
            entries = await suggest_translations(
                st.engine, [t.source for t in found], st.settings.translation.target_lang,
                body.source_lang or None, (body.context or "").strip() or None,
                keep_as_is={t.source for t in found if t.kind in ("name", "acronym")},
                sample=pick_sample(texts, [t.source for t in found]) or None)
        except EngineError as e:
            raise ApiError(503, e.code, f"訳語の案を作れませんでした：{e.message}")
        targets = {e.source: e.target for e in entries}
    return {"items": [{"source": t.source, "target": targets.get(t.source, ""), "count": t.count, "kind": t.kind}
                      for t in found]}


@router.delete("/{doc_id}", status_code=204)
async def delete_document(doc_id: str, request: Request):
    st = request.app.state
    jobs = await st.db.run(lambda c: repo.jobs_of_document(c, doc_id))
    for j in jobs:
        await st.jobs.cancel(j["id"])
    stored = await st.db.run(lambda c: repo.delete_document(c, doc_id))
    if stored is None:
        raise not_found("文書が見つかりません")
    if stored:
        Path(stored).unlink(missing_ok=True)
    delete_figures(st.data_dir, doc_id)
    st.bus.publish("document.deleted", {"document_id": doc_id})
