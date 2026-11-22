"""データベースの読み書き（基本設計書 4.2）。SQL はこのファイルにまとめる。"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone

from app.models.document import Block, Document, Section
from app.translation.chunker import Chunk, Piece
from app.translation.masking import Masked


def now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


# --- 文書 -----------------------------------------------------------------------

def insert_document(c: sqlite3.Connection, doc_id: str, filename: str, fmt: str, stored_path: str,
                    title: str, status: str = "parsing") -> None:
    c.execute(
        "INSERT INTO documents (id, title, source_format, source_filename, stored_path, status, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (doc_id, title, fmt, filename, stored_path, status, now()),
    )


def save_parsed(c: sqlite3.Connection, doc: Document, token_estimate: int) -> None:
    c.execute("DELETE FROM blocks WHERE document_id = ?", (doc.id,))
    c.execute("DELETE FROM sections WHERE document_id = ?", (doc.id,))
    seq = 0
    for s in doc.sections:
        c.execute("INSERT INTO sections (document_id, idx, title) VALUES (?, ?, ?)", (doc.id, s.index, s.title))
        for b in s.blocks:
            c.execute(
                "INSERT INTO blocks (document_id, id, seq, section_index, type, source_md, translatable,"
                " sep_after, attrs_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (doc.id, b.id, seq, s.index, b.type, b.source_md, int(b.translatable), b.sep_after,
                 json.dumps(b.attrs, ensure_ascii=False)),
            )
            seq += 1
    c.execute(
        "UPDATE documents SET title = ?, status = 'ready', error_message = NULL, meta_json = ?,"
        " block_count = ?, token_estimate = ? WHERE id = ?",
        (doc.title, json.dumps(doc.meta, ensure_ascii=False), seq, token_estimate, doc.id),
    )


def fail_document(c: sqlite3.Connection, doc_id: str, message: str) -> None:
    c.execute("UPDATE documents SET status = 'failed', error_message = ? WHERE id = ?", (message, doc_id))


def get_document_row(c: sqlite3.Connection, doc_id: str) -> sqlite3.Row | None:
    return c.execute("SELECT * FROM documents WHERE id = ?", (doc_id,)).fetchone()


def load_document(c: sqlite3.Connection, doc_id: str) -> Document | None:
    row = get_document_row(c, doc_id)
    if row is None:
        return None
    sections = {
        r["idx"]: Section(index=r["idx"], title=r["title"])
        for r in c.execute("SELECT * FROM sections WHERE document_id = ? ORDER BY idx", (doc_id,))
    }
    for r in c.execute("SELECT * FROM blocks WHERE document_id = ? ORDER BY seq", (doc_id,)):
        sections.setdefault(r["section_index"], Section(index=r["section_index"])).blocks.append(
            Block(id=r["id"], type=r["type"], source_md=r["source_md"], translatable=bool(r["translatable"]),
                  sep_after=r["sep_after"], attrs=json.loads(r["attrs_json"]))
        )
    return Document(
        id=row["id"], title=row["title"], source_format=row["source_format"],
        source_filename=row["source_filename"], meta=json.loads(row["meta_json"]),
        sections=[sections[k] for k in sorted(sections)],
    )


def list_documents(c: sqlite3.Connection) -> list[dict]:
    rows = c.execute(
        """
        SELECT d.id, d.title, d.source_format, d.source_filename, d.status, d.error_message,
               d.block_count, d.token_estimate, d.created_at,
               j.id AS job_id, j.status AS job_status, j.done_chunks, j.total_chunks, j.updated_at AS job_updated_at,
               j.error_message AS job_error,
               (SELECT COUNT(*) FROM translations t WHERE t.job_id = j.id
                 AND t.status IN ('needs_review', 'error')) AS review_count
        FROM documents d
        LEFT JOIN jobs j ON j.id = (SELECT id FROM jobs WHERE document_id = d.id ORDER BY created_at DESC, rowid DESC LIMIT 1)
        ORDER BY COALESCE(j.updated_at, d.created_at) DESC
        """
    ).fetchall()
    return [dict(r) for r in rows]


def delete_document(c: sqlite3.Connection, doc_id: str) -> str | None:
    row = get_document_row(c, doc_id)
    if row is None:
        return None
    for (job_id,) in c.execute("SELECT id FROM jobs WHERE document_id = ?", (doc_id,)).fetchall():
        for t in ("translations", "chunks", "edits"):
            c.execute(f"DELETE FROM {t} WHERE job_id = ?", (job_id,))
    c.execute("DELETE FROM jobs WHERE document_id = ?", (doc_id,))
    c.execute("DELETE FROM blocks WHERE document_id = ?", (doc_id,))
    c.execute("DELETE FROM sections WHERE document_id = ?", (doc_id,))
    c.execute("DELETE FROM documents WHERE id = ?", (doc_id,))
    return row["stored_path"]


def section_summaries(c: sqlite3.Connection, doc_id: str) -> list[sqlite3.Row]:
    return c.execute(
        """
        SELECT s.idx, s.title, COUNT(b.id) AS block_count, SUM(b.translatable) AS translatable_count,
               MIN(json_extract(b.attrs_json, '$.page')) AS page_from, MAX(json_extract(b.attrs_json, '$.page')) AS page_to
        FROM sections s LEFT JOIN blocks b ON b.document_id = s.document_id AND b.section_index = s.idx
        WHERE s.document_id = ? GROUP BY s.idx ORDER BY s.idx
        """,
        (doc_id,),
    ).fetchall()


def section_sources(c: sqlite3.Connection, doc_id: str) -> dict[int, list[str]]:
    out: dict[int, list[str]] = {}
    for r in c.execute(
        "SELECT section_index, source_md FROM blocks WHERE document_id = ? AND translatable = 1", (doc_id,)
    ):
        out.setdefault(r["section_index"], []).append(r["source_md"])
    return out


def term_sources(c: sqlite3.Connection, doc_id: str, sections: list[int] | None) -> list[str]:
    """用語を取り出すための原文（訳すブロックのうち見出し以外）。"""
    sql = "SELECT section_index, source_md FROM blocks WHERE document_id = ? AND translatable = 1 AND type != 'heading'"
    rows = c.execute(sql + " ORDER BY seq", (doc_id,)).fetchall()
    return [r["source_md"] for r in rows if sections is None or r["section_index"] in sections]


def list_blocks(c: sqlite3.Connection, doc_id: str, offset: int, limit: int, section: int | None) -> list[sqlite3.Row]:
    sql = "SELECT * FROM blocks WHERE document_id = ?"
    params: list = [doc_id]
    if section is not None:
        sql += " AND section_index = ?"
        params.append(section)
    sql += " ORDER BY seq LIMIT ? OFFSET ?"
    return c.execute(sql, (*params, limit, offset)).fetchall()


# --- ジョブ -----------------------------------------------------------------------

def piece_to_json(p: Piece) -> dict:
    return {
        "block_id": p.block_id, "block_type": p.block_type, "index": p.index, "count": p.count,
        "text": p.masked.text, "originals": p.masked.originals, "style": p.masked.style, "tokens": p.tokens,
    }


def piece_from_json(d: dict) -> Piece:
    m = Masked(d["text"], {int(k): v for k, v in d["originals"].items()}, d["style"])
    return Piece(d["block_id"], d["block_type"], d["index"], d["count"], m, d["tokens"])


def create_job(c: sqlite3.Connection, job_id: str, doc_id: str, options: dict, model: str,
               parts: list[list[Chunk]], chunk_ids: list[list[str]]) -> None:
    ts = now()
    total_chunks = sum(len(p) for p in parts)
    total_tokens = sum(ch.tokens for p in parts for ch in p)
    c.execute(
        "INSERT INTO jobs (id, document_id, status, options_json, model, total_chunks, total_tokens,"
        " created_at, updated_at) VALUES (?, ?, 'queued', ?, ?, ?, ?, ?, ?)",
        (job_id, doc_id, json.dumps(options, ensure_ascii=False), model, total_chunks, total_tokens, ts, ts),
    )
    blocks: list[str] = []
    for pi, (part, ids) in enumerate(zip(parts, chunk_ids)):
        for seq, (ch, cid) in enumerate(zip(part, ids)):
            c.execute(
                "INSERT INTO chunks (id, job_id, part_index, seq, block_ids_json, kind, status, src_tokens_est,"
                " pieces_json, updated_at) VALUES (?, ?, ?, ?, ?, 'normal', 'pending', ?, ?, ?)",
                (cid, job_id, pi, seq, json.dumps(ch.block_ids), ch.tokens,
                 json.dumps([piece_to_json(p) for p in ch.pieces], ensure_ascii=False), ts),
            )
            for b in ch.block_ids:
                if not blocks or blocks[-1] != b:
                    blocks.append(b)
    c.executemany(
        "INSERT OR IGNORE INTO translations (job_id, block_id, status, updated_at) VALUES (?, ?, 'pending', ?)",
        [(job_id, b, ts) for b in blocks],
    )


def get_job(c: sqlite3.Connection, job_id: str) -> sqlite3.Row | None:
    return c.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()


def jobs_of_document(c: sqlite3.Connection, doc_id: str) -> list[sqlite3.Row]:
    return c.execute(
        "SELECT * FROM jobs WHERE document_id = ? ORDER BY created_at DESC, rowid DESC", (doc_id,)
    ).fetchall()


def set_job(c: sqlite3.Connection, job_id: str, **fields) -> None:
    fields["updated_at"] = now()
    cols = ", ".join(f"{k} = ?" for k in fields)
    c.execute(f"UPDATE jobs SET {cols} WHERE id = ?", (*fields.values(), job_id))


@dataclass
class ChunkRec:
    id: str
    part_index: int
    seq: int
    status: str
    pieces: list[Piece]
    src_tokens: int
    result: list[dict] | None  # [{block_id, index, text, reasons, error}]
    kind: str = "normal"  # normal | retranslate
    options: dict | None = None  # 部分再翻訳のオプション

    @property
    def source(self) -> str:
        return "\n\n".join(p.source_text for p in self.pieces)

    @property
    def output(self) -> str:
        return "\n\n".join(r["text"] for r in self.result or [])


def load_chunks(c: sqlite3.Connection, job_id: str) -> list[ChunkRec]:
    rows = c.execute("SELECT * FROM chunks WHERE job_id = ? ORDER BY part_index, seq", (job_id,)).fetchall()
    return [
        ChunkRec(r["id"], r["part_index"], r["seq"], r["status"],
                 [piece_from_json(d) for d in json.loads(r["pieces_json"])], r["src_tokens_est"],
                 json.loads(r["result_json"]) if r["result_json"] else None,
                 r["kind"], json.loads(r["options_json"]) if r["options_json"] else None)
        for r in rows
    ]


def add_retranslate_chunks(c: sqlite3.Connection, job_id: str, groups: list[list[Chunk]],
                           ids: list[list[str]], options: dict) -> None:
    """部分再翻訳のチャンクを足す。連続するブロックのまとまりごとに、新しい区間にする。"""
    ts = now()
    start = (c.execute("SELECT COALESCE(MAX(part_index), -1) FROM chunks WHERE job_id = ?",
                       (job_id,)).fetchone()[0]) + 1
    added_tokens = 0
    for gi, (group, gids) in enumerate(zip(groups, ids)):
        for seq, (ch, cid) in enumerate(zip(group, gids)):
            added_tokens += ch.tokens
            c.execute(
                "INSERT INTO chunks (id, job_id, part_index, seq, block_ids_json, kind, status, src_tokens_est,"
                " pieces_json, options_json, updated_at) VALUES (?, ?, ?, ?, ?, 'retranslate', 'pending', ?, ?, ?, ?)",
                (cid, job_id, start + gi, seq, json.dumps(ch.block_ids), ch.tokens,
                 json.dumps([piece_to_json(p) for p in ch.pieces], ensure_ascii=False),
                 json.dumps(options, ensure_ascii=False), ts),
            )
    n = sum(len(g) for g in groups)
    c.execute("UPDATE jobs SET total_chunks = total_chunks + ?, total_tokens = total_tokens + ?, updated_at = ?"
              " WHERE id = ?", (n, added_tokens, ts, job_id))


# --- 手動修正 ---------------------------------------------------------------------

def edit_translation(c: sqlite3.Connection, job_id: str, block_id: str, text: str) -> sqlite3.Row | None:
    row = c.execute("SELECT * FROM translations WHERE job_id = ? AND block_id = ?", (job_id, block_id)).fetchone()
    if row is None:
        return None
    c.execute(
        "INSERT INTO edits (job_id, block_id, before_md, after_md, before_status, before_reason, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (job_id, block_id, row["text_md"], text, row["status"], row["review_reason"], now()),
    )
    c.execute(
        "UPDATE translations SET text_md = ?, status = 'edited', review_reason = NULL, updated_at = ?"
        " WHERE job_id = ? AND block_id = ?",
        (text, now(), job_id, block_id),
    )
    return c.execute("SELECT * FROM translations WHERE job_id = ? AND block_id = ?", (job_id, block_id)).fetchone()


def undo_edit(c: sqlite3.Connection, job_id: str, block_id: str) -> sqlite3.Row | None:
    """最後の手動修正を取り消し、その前の訳文と状態に戻す。"""
    e = c.execute("SELECT * FROM edits WHERE job_id = ? AND block_id = ? ORDER BY id DESC LIMIT 1",
                  (job_id, block_id)).fetchone()
    if e is None:
        return None
    c.execute(
        "UPDATE translations SET text_md = ?, status = ?, review_reason = ?, updated_at = ?"
        " WHERE job_id = ? AND block_id = ?",
        (e["before_md"], e["before_status"] or "done", e["before_reason"], now(), job_id, block_id),
    )
    c.execute("DELETE FROM edits WHERE id = ?", (e["id"],))
    return c.execute("SELECT * FROM translations WHERE job_id = ? AND block_id = ?", (job_id, block_id)).fetchone()


def edit_counts(c: sqlite3.Connection, job_id: str) -> dict[str, int]:
    return {r["block_id"]: r["n"] for r in c.execute(
        "SELECT block_id, COUNT(*) AS n FROM edits WHERE job_id = ? GROUP BY block_id", (job_id,))}


def set_chunk(c: sqlite3.Connection, chunk_id: str, **fields) -> None:
    fields["updated_at"] = now()
    cols = ", ".join(f"{k} = ?" for k in fields)
    c.execute(f"UPDATE chunks SET {cols} WHERE id = ?", (*fields.values(), chunk_id))


def upsert_translation(c: sqlite3.Connection, job_id: str, block_id: str, text: str, status: str,
                       reasons: list[str], chunk_id: str | None, overwrite_edited: bool = False) -> bool:
    row = c.execute("SELECT status FROM translations WHERE job_id = ? AND block_id = ?", (job_id, block_id)).fetchone()
    if row is not None and row["status"] == "edited" and not overwrite_edited:
        return False
    c.execute(
        "INSERT INTO translations (job_id, block_id, text_md, status, review_reason, chunk_id, updated_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(job_id, block_id) DO UPDATE SET text_md = excluded.text_md,"
        " status = excluded.status, review_reason = excluded.review_reason, chunk_id = excluded.chunk_id,"
        " updated_at = excluded.updated_at",
        (job_id, block_id, text, status, ",".join(reasons) or None, chunk_id, now()),
    )
    return True


def list_translations(c: sqlite3.Connection, job_id: str, doc_id: str, offset: int, limit: int,
                      status: str | None = None) -> list[sqlite3.Row]:
    sql = """
        SELECT b.id AS block_id, b.seq, b.section_index, b.type, b.source_md, b.translatable, b.attrs_json,
               t.text_md, t.status, t.review_reason,
               (SELECT COUNT(*) FROM edits e WHERE e.job_id = ? AND e.block_id = b.id) AS edit_count
        FROM blocks b LEFT JOIN translations t ON t.job_id = ? AND t.block_id = b.id
        WHERE b.document_id = ?"""
    params: list = [job_id, job_id, doc_id]
    if status == "review":
        sql += " AND t.status IN ('needs_review', 'error')"
    sql += " ORDER BY b.seq LIMIT ? OFFSET ?"
    return c.execute(sql, (*params, limit, offset)).fetchall()


def translation_map(c: sqlite3.Connection, job_id: str) -> dict[str, sqlite3.Row]:
    return {r["block_id"]: r for r in c.execute("SELECT * FROM translations WHERE job_id = ?", (job_id,))}


def recover_after_restart(c: sqlite3.Connection) -> list[str]:
    """再起動したとき：実行中だったジョブは一時停止に、実行中のチャンクは未実行に戻す。待っていたジョブを返す。"""
    c.execute("UPDATE chunks SET status = 'pending' WHERE status = 'running'")
    c.execute("UPDATE jobs SET status = 'paused', error_message = 'ツールが途中で終了したため一時停止しました。"
              "「再開」で続きから翻訳します' WHERE status = 'running'")
    return [r["id"] for r in c.execute("SELECT id FROM jobs WHERE status = 'queued' ORDER BY created_at")]
