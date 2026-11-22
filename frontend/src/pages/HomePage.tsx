import { useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../api/client";
import type { DocumentSummary } from "../api/types";
import { useServerEvents } from "../hooks/useServerEvents";
import { DOC_STATUS_LABEL, JOB_STATUS_LABEL, formatDate } from "../format";
import styles from "./HomePage.module.css";

const ACCEPT = ".pdf,.md,.markdown,.epub,.txt";

function statusCell(d: DocumentSummary) {
  if (d.status !== "ready" || !d.job_status) {
    return <span className={d.status === "failed" ? styles.error : undefined}>{DOC_STATUS_LABEL[d.status]}</span>;
  }
  const pct = d.total_chunks ? Math.round(((d.done_chunks ?? 0) / d.total_chunks) * 100) : 0;
  return (
    <>
      {d.job_status === "running" || d.job_status === "paused" || d.job_status === "queued" ? (
        <>
          <span className={styles.bar} aria-hidden>
            <span className={styles.barFill} style={{ width: `${pct}%` }} />
          </span>
          {JOB_STATUS_LABEL[d.job_status]} {pct}%
        </>
      ) : (
        JOB_STATUS_LABEL[d.job_status]
      )}
      {d.job_status === "paused" && d.job_error && (
        <span className={styles.error} title={d.job_error}>
          {" "}
          ⚠ 要対応
        </span>
      )}
      {!!d.review_count && <span className={styles.warn} title="要確認のブロック">⚠{d.review_count}</span>}
    </>
  );
}

/** ① ホーム（基本設計書 7.3）：取り込みと文書の一覧 */
export function HomePage() {
  const nav = useNavigate();
  const qc = useQueryClient();
  const input = useRef<HTMLInputElement>(null);
  const [dragging, setDragging] = useState(false);
  const [paste, setPaste] = useState("");
  const [message, setMessage] = useState<{ text: string; error?: boolean } | null>(null);

  const docs = useQuery({
    queryKey: ["documents"],
    queryFn: api.listDocuments,
    refetchInterval: (q) =>
      q.state.data?.documents.some(
        (d) => d.status === "parsing" || d.job_status === "running" || d.job_status === "queued",
      )
        ? 3000
        : false,
  });

  const refresh = () => qc.invalidateQueries({ queryKey: ["documents"] });
  useServerEvents("/api/events", {
    "document.parsed": refresh,
    "document.failed": refresh,
    "job.status": refresh,
  });

  const upload = useMutation({
    mutationFn: async (files: File[]) => Promise.all(files.map((f) => api.uploadDocument(f))),
    onSuccess: (res) => {
      refresh();
      if (res.length === 1) nav(`/documents/${res[0].id}`);
      else setMessage({ text: `${res.length} 件のファイルを取り込みました` });
    },
    onError: (e: Error) => setMessage({ text: e.message, error: true }),
  });

  const pasteMut = useMutation({
    mutationFn: () => api.pasteText(paste),
    onSuccess: (r) => nav(`/documents/${r.id}`),
    onError: (e: Error) => setMessage({ text: e.message, error: true }),
  });

  const del = useMutation({ mutationFn: api.deleteDocument, onSuccess: refresh });
  const health = useQuery({ queryKey: ["health"], queryFn: api.health, refetchInterval: 10_000 });
  const app = health.data?.app;

  function onFiles(list: FileList | null) {
    if (!list || !list.length) return;
    setMessage(null);
    upload.mutate(Array.from(list));
  }

  return (
    <div className="page">
      {app && !app.db_ok && (
        <div className={styles.dbError} role="alert">
          <strong>データベースに異常が見つかりました。</strong>（{app.db_message}）
          <br />
          ツールを終了し、<code>{app.data_dir}</code> の <code>app.db</code> を、バックアップ（
          <code>{app.backup_dir}</code>
          {app.last_backup ? ` の ${app.last_backup}` : ""}）と入れ替えてください。バックアップがない場合は、
          <code>app.db</code> を別の場所に移すと、次の起動で新しく作られます。
        </div>
      )}
      <div
        className={`${styles.drop} ${dragging ? styles.dropActive : ""}`}
        onDragOver={(e) => {
          e.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(e) => {
          e.preventDefault();
          setDragging(false);
          onFiles(e.dataTransfer.files);
        }}
      >
        <p className={styles.dropTitle}>ここにファイルをドロップ（PDF / Markdown / EPUB / TXT）</p>
        <button type="button" onClick={() => input.current?.click()} disabled={upload.isPending}>
          {upload.isPending ? "取り込み中…" : "ファイルを選ぶ"}
        </button>
        <input
          ref={input}
          className={styles.hiddenInput}
          type="file"
          accept={ACCEPT}
          multiple
          onChange={(e) => {
            onFiles(e.target.files);
            e.target.value = "";
          }}
        />
      </div>

      <details className={styles.paste}>
        <summary>テキストを貼り付けて翻訳</summary>
        <textarea
          value={paste}
          onChange={(e) => setPaste(e.target.value)}
          placeholder="翻訳したい文章（Markdown も可）を貼り付けてください"
        />
        <button
          type="button"
          className="primary"
          disabled={!paste.trim() || pasteMut.isPending}
          onClick={() => pasteMut.mutate()}
        >
          次へ
        </button>
      </details>

      {message && <p className={`${styles.message} ${message.error ? styles.error : ""}`}>{message.text}</p>}

      <h2 className={styles.heading}>文書</h2>
      {docs.isLoading ? (
        <p className="muted">読み込み中…</p>
      ) : !docs.data?.documents.length ? (
        <p className="muted">まだ文書はありません。</p>
      ) : (
        <div className={styles.tableWrap}>
          <table className={styles.table}>
            <thead>
              <tr>
                <th>名前</th>
                <th>形式</th>
                <th>状態</th>
                <th>更新日時</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {docs.data.documents.map((d) => (
                <tr
                  key={d.id}
                  onClick={() => nav(d.job_id ? `/jobs/${d.job_id}` : `/documents/${d.id}`)}
                  title={d.error_message ?? d.job_error ?? undefined}
                >
                  <td className={styles.name}>
                    {d.title}
                    {d.source_filename && d.source_filename !== d.title && (
                      <div className={styles.filename}>{d.source_filename}</div>
                    )}
                  </td>
                  <td>{d.source_format.toUpperCase()}</td>
                  <td>{statusCell(d)}</td>
                  <td>{formatDate(d.job_updated_at ?? d.created_at)}</td>
                  <td>
                    <button
                      type="button"
                      className={styles.del}
                      onClick={(e) => {
                        e.stopPropagation();
                        if (confirm(`「${d.title}」と、その翻訳結果を削除します。よろしいですか？`)) del.mutate(d.id);
                      }}
                    >
                      削除
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
