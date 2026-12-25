import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useVirtualizer } from "@tanstack/react-virtual";
import { api, withModelCheck } from "../api/client";
import type { Job, JobProgress, TranslationItem, TranslationUpdate } from "../api/types";
import { Figures, figuresOf, isFigureOnly } from "../components/Figures";
import { Markdown } from "../components/Markdown";
import { RetranslateDialog, type RetranslateRequest } from "../components/RetranslateDialog";
import { useServerEvents } from "../hooks/useServerEvents";
import { usePref } from "../hooks/usePref";
import { FORM_LABEL, JOB_STATUS_LABEL, formatDuration, reviewText } from "../format";
import styles from "./JobPage.module.css";

type Live = { chunkByBlock: Record<string, string>; firstBlock: Record<string, string>; text: Record<string, string> };
type Mode = "bilingual" | "translation" | "source";
const MODES = ["bilingual", "translation", "source"] as const;
const SIZES = ["s", "m", "l"] as const;
const SIZE_PX = { s: "13px", m: "15px", l: "17px" };
const REVIEW_STATUSES = new Set(["needs_review", "error"]);
const BUSY_TITLE = "翻訳中は使えません（終わるのを待つか、一時停止してください）";
const DOWNLOADS = [
  ["md", "Markdown（.md）"],
  ["txt", "テキスト（.txt）"],
  ["html", "HTML（.html）"],
] as const;

function headingText(it: TranslationItem): string {
  const src = (it.text_md || it.source_md).split("\n")[0];
  let text = src.replace(/^#{1,6}\s+/, "").replace(/\s+#+\s*$/, "").trim();
  // 見出し全体を囲む太字・斜体の記号（PDF から取り出した見出しに多い）を除く
  for (let m = text.match(/^(\*\*|__|\*|_)(.+)\1$/); m; m = text.match(/^(\*\*|__|\*|_)(.+)\1$/)) text = m[2].trim();
  return text || "（見出し）";
}

/** ③④ 翻訳・結果（基本設計書 7.5）。翻訳の途中から読め、訳文の手直しと部分再翻訳ができる。 */
export function JobPage() {
  const { jobId = "" } = useParams();
  const qc = useQueryClient();
  const job = useQuery({ queryKey: ["job", jobId], queryFn: () => api.getJob(jobId) });
  const items = useQuery({ queryKey: ["translations", jobId], queryFn: () => api.getTranslations(jobId) });
  const [progress, setProgress] = useState<JobProgress | null>(null);
  const [live, setLive] = useState<Live>({ chunkByBlock: {}, firstBlock: {}, text: {} });
  const [pausedError, setPausedError] = useState<string | null>(null);
  const [mode, setMode] = usePref<Mode>("view-mode", "bilingual", MODES);
  const [size, setSize] = usePref("reader-size", "m", SIZES);
  const [rendered, setRendered] = usePref("rendered", "on", ["on", "off"] as const);
  const [tocOpen, setTocOpen] = useState(false);
  const [flash, setFlash] = useState<string | null>(null);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [anchor, setAnchor] = useState<number | null>(null);
  const [editing, setEditing] = useState<{ id: string; text: string } | null>(null);
  const [dialogIds, setDialogIds] = useState<string[] | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [retrying, setRetrying] = useState<{ attempt: number; max: number; message: string; wait: number } | null>(null);
  const health = useQuery({ queryKey: ["health"], queryFn: api.health, refetchInterval: 10_000 });
  const [splitPref, setSplitPref] = usePref("export-split", "off", ["on", "off"] as const);
  const split = splitPref === "on";
  const menu = useRef<HTMLDetailsElement>(null);

  // --- サーバーからのイベント ---------------------------------------------------
  const patchItems = (updates: TranslationUpdate[]) =>
    qc.setQueryData<{ items: TranslationItem[] }>(["translations", jobId], (old) => {
      if (!old) return old;
      const map = new Map(updates.map((u) => [u.block_id, u]));
      return {
        items: old.items.map((it) => {
          const u = map.get(it.block_id);
          return u
            ? {
                ...it,
                text_md: u.text_md,
                status: u.status,
                review_reason: u.review_reason,
                edit_count: u.edit_count ?? (u.status === "edited" ? it.edit_count : 0),
              }
            : it;
        }),
      };
    });

  useServerEvents(jobId ? `/api/jobs/${jobId}/events` : null, {
    "job.status": (d) => {
      qc.setQueryData<Job>(["job", jobId], (old) =>
        old ? { ...old, status: d.status, error_message: d.error_message ?? old.error_message } : old,
      );
      if (d.status === "running") setPausedError(null);
      else {
        setRetrying(null);
        qc.invalidateQueries({ queryKey: ["job", jobId] });
      }
    },
    "job.retrying": (d) => setRetrying({ attempt: d.attempt, max: d.max, message: d.message, wait: d.wait_seconds }),
    "job.progress": (d: JobProgress) => {
      setProgress(d);
      qc.setQueryData<Job>(["job", jobId], (old) =>
        old ? { ...old, done_chunks: d.done_chunks, done_tokens: d.done_tokens } : old,
      );
    },
    "style.detected": (d) =>
      qc.setQueryData<Job>(["job", jobId], (old) => (old ? { ...old, detected_form: d.form } : old)),
    "chunk.started": (d: { chunk_id: string; block_ids: string[] }) =>
      setLive((l) => {
        const chunkByBlock = { ...l.chunkByBlock };
        d.block_ids.forEach((b) => (chunkByBlock[b] = d.chunk_id));
        return {
          chunkByBlock,
          firstBlock: { ...l.firstBlock, [d.chunk_id]: d.block_ids[0] },
          text: { ...l.text, [d.chunk_id]: "" },
        };
      }),
    "chunk.delta": (d: { chunk_id: string; text: string }) =>
      setLive((l) => ({ ...l, text: { ...l.text, [d.chunk_id]: (l.text[d.chunk_id] ?? "") + d.text } })),
    "chunk.completed": (d) => {
      setRetrying(null);
      if (d.translations.length) patchItems(d.translations);
      setLive((l) => {
        const text = { ...l.text };
        delete text[d.chunk_id];
        return { ...l, text };
      });
    },
    "translation.updated": (d: TranslationUpdate) => patchItems([d]),
    "job.paused_by_error": (d) => setPausedError(d.message),
  });

  const control = useMutation({
    mutationFn: (action: "pause" | "resume" | "cancel") =>
      action === "pause"
        ? api.pauseJob(jobId)
        : action === "resume"
          ? withModelCheck((allow) => api.resumeJob(jobId, allow))
          : api.cancelJob(jobId),
    onSettled: () => qc.invalidateQueries({ queryKey: ["job", jobId] }),
  });

  const retranslate = useMutation({
    mutationFn: ({ ids, r }: { ids: string[]; r: RetranslateRequest }) =>
      withModelCheck((allow) =>
        api.retranslate(jobId, ids, r.overwriteEdited, { form: r.form, context: r.context, glossary: r.glossary }, allow),
      ),
    onSuccess: (res) => {
      if (res === null) return; // モデルが違うため、利用者が取りやめた
      setDialogIds(null);
      setSelected(new Set());
      qc.invalidateQueries({ queryKey: ["job", jobId] });
    },
  });

  const edit = useMutation({
    mutationFn: ({ id, text }: { id: string; text: string }) => api.editTranslation(jobId, id, text),
    onSuccess: (u) => {
      patchItems([u]);
      setEditing(null);
      setActionError(null);
    },
    onError: (e: Error) => setActionError(e.message),
  });

  const undo = useMutation({
    mutationFn: (id: string) => api.undoTranslation(jobId, id),
    onSuccess: (u) => {
      patchItems([u]);
      setActionError(null);
    },
    onError: (e: Error) => setActionError(e.message),
  });

  // --- 一覧・目次・要確認 --------------------------------------------------------
  const list = useMemo(() => {
    const all = items.data?.items ?? [];
    // 図を画像で出すときは、図の中から取り出した文字を重ねて出さない（「整形して表示」を外すと出る）
    return rendered === "on" ? all.filter((it) => !it.attrs.in_figure) : all;
  }, [items.data, rendered]);
  const headings = useMemo(
    () => list.flatMap((it, i) => (it.type === "heading" ? [{ index: i, item: it }] : [])),
    [list],
  );
  const reviewIdx = useMemo(
    () => list.flatMap((it, i) => (it.status && REVIEW_STATUSES.has(it.status) ? [i] : [])),
    [list],
  );
  const sectionCount = useMemo(() => new Set(list.map((it) => it.section_index)).size, [list]);

  const scroller = useRef<HTMLDivElement>(null);
  const virt = useVirtualizer({
    count: list.length,
    getScrollElement: () => scroller.current,
    estimateSize: () => 72,
    overscan: 8,
    getItemKey: (i) => list[i]?.block_id ?? i,
  });

  useEffect(() => {
    virt.measure();
  }, [mode, size, rendered, virt]);

  const range = virt.getVirtualItems();
  const topIndex = range.length ? range[0].index : 0;
  const currentHeading = headings.reduce<number | null>((acc, h) => (h.index <= topIndex + 1 ? h.index : acc), null);

  function jump(index: number, highlight = false) {
    virt.scrollToIndex(index, { align: "start" });
    if (highlight) {
      const id = list[index]?.block_id ?? null;
      setFlash(id);
      window.setTimeout(() => setFlash((f) => (f === id ? null : f)), 1700);
    }
    setTocOpen(false);
  }

  function jumpReview(dir: 1 | -1) {
    if (!reviewIdx.length) return;
    const target =
      dir === 1
        ? reviewIdx.find((i) => i > topIndex) ?? reviewIdx[0]
        : [...reviewIdx].reverse().find((i) => i < topIndex) ?? reviewIdx[reviewIdx.length - 1];
    jump(target, true);
  }

  /** 行の選択。Shift を押しながらで範囲を選ぶ。翻訳するブロックだけが対象。 */
  function toggleSelect(index: number, shift: boolean) {
    setSelected((prev) => {
      const next = new Set(prev);
      if (shift && anchor !== null) {
        const [a, b] = anchor < index ? [anchor, index] : [index, anchor];
        for (let i = a; i <= b; i++) if (list[i]?.translatable) next.add(list[i].block_id);
      } else {
        const id = list[index].block_id;
        if (next.has(id)) next.delete(id);
        else next.add(id);
      }
      return next;
    });
    setAnchor(index);
  }

  // --- 表示 -------------------------------------------------------------------
  if (job.isLoading) return <div className="page muted">読み込み中…</div>;
  if (job.isError || !job.data) return <div className="page">翻訳ジョブが見つかりません。</div>;
  const j = job.data;
  // ジョブを始めたときと、今の設定のモデルが違うか（2026-11-21）
  const currentModel = health.data?.engine.model;
  const modelDiffers = !!currentModel && j.done_chunks > 0 && j.model !== currentModel && j.status !== "running";
  const total = progress?.total_tokens ?? j.total_tokens;
  const done = progress?.done_tokens ?? j.done_tokens;
  const pct = total ? Math.min(100, Math.round((done / total) * 100)) : 0;
  const active = j.status === "running" || j.status === "queued";
  const error = pausedError ?? (j.status === "paused" || j.status === "failed" ? j.error_message : null);
  const byId = new Map(list.map((it) => [it.block_id, it]));
  const editedInDialog = (dialogIds ?? []).filter((id) => byId.get(id)?.status === "edited").length;

  const show = (text: string, dim = false) =>
    rendered === "on" ? (
      <Markdown source={text} className={dim ? styles.dim : undefined} />
    ) : (
      <pre className={`${styles.raw} ${dim ? styles.dim : ""}`}>{text}</pre>
    );

  /** 図のあるブロックは、図だけなら画像に置き換え、文の中に図があれば文の後ろに画像を出す */
  const showBlock = (it: TranslationItem, text: string, dim = false) => {
    const figures = rendered === "on" ? figuresOf(it.attrs) : [];
    if (!figures.length) return show(text, dim);
    return (
      <>
        {!isFigureOnly(it.source_md) && show(text, dim)}
        <Figures docId={j.document_id} figures={figures} text={text} />
      </>
    );
  };
  /** 画像だけを横いっぱいに出す行（訳す文字がない図） */
  const isPlainFigure = (it: TranslationItem) =>
    rendered === "on" && !it.translatable && figuresOf(it.attrs).length > 0 && isFigureOnly(it.source_md);

  function translationBody(it: TranslationItem) {
    if (!it.translatable) return mode === "translation" ? showBlock(it, it.source_md) : <span className={styles.dim}>（翻訳しない）</span>;
    if (editing?.id === it.block_id) {
      return (
        <div className={styles.editor}>
          <textarea
            autoFocus
            value={editing.text}
            rows={Math.min(20, Math.max(3, editing.text.split("\n").length + 1))}
            onChange={(e) => setEditing({ id: it.block_id, text: e.target.value })}
            onKeyDown={(e) => {
              if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {
                e.preventDefault();
                edit.mutate({ id: it.block_id, text: editing.text });
              } else if (e.key === "Escape") {
                setEditing(null);
              }
            }}
          />
          <div className={styles.editorActions}>
            <span className="muted">Ctrl＋Enter で保存、Esc で取り消し</span>
            <button type="button" onClick={() => setEditing(null)}>
              取り消し
            </button>
            <button
              type="button"
              className="primary"
              disabled={edit.isPending || !editing.text.trim()}
              onClick={() => edit.mutate({ id: it.block_id, text: editing.text })}
            >
              保存
            </button>
          </div>
        </div>
      );
    }
    const chunk = live.chunkByBlock[it.block_id];
    if (active && chunk !== undefined && live.text[chunk] !== undefined) {
      // 受け取り中の訳文は、同じチャンクの先頭のブロックにまとめて出す（翻訳し直している最中も、古い訳文の代わりに出す）
      return (
        <pre className={`${styles.raw} ${styles.streaming}`}>
          {live.firstBlock[chunk] === it.block_id ? live.text[chunk] : ""}
        </pre>
      );
    }
    if (it.text_md) {
      const cls = it.status === "needs_review" ? styles.review : it.status === "error" ? styles.err : "";
      return (
        <div className={cls}>
          {it.review_reason && (
            <span className={`${styles.reason} ${it.status === "error" ? styles.errReason : ""}`}>
              ⚠ {reviewText(it.review_reason)}
            </span>
          )}
          {it.status === "edited" && <span className={styles.editedMark}>✎ 編集済み</span>}
          {mode === "translation" ? showBlock(it, it.text_md) : show(it.text_md)}
        </div>
      );
    }
    if (it.status === "error") {
      return <span className={`${styles.reason} ${styles.errReason}`}>⚠ 翻訳できませんでした（{reviewText(it.review_reason)}）</span>;
    }
    if (it.status === "pending") return <span className={styles.pending}>{active ? "待機中" : "未翻訳"}</span>;
    // 翻訳の範囲外：訳文だけの表示では、流れが分かるように原文を薄く出す
    return mode === "translation" ? showBlock(it, it.source_md, true) : <span className={styles.dim}>（範囲外）</span>;
  }

  function rowActions(it: TranslationItem, index: number) {
    if (!it.translatable || editing?.id === it.block_id || !it.status) return null;
    const isSel = selected.has(it.block_id);
    return (
      <div className={`${styles.rowActions} ${isSel || selected.size ? styles.rowActionsOn : ""}`}>
        <label className={styles.selectBox} title="選ぶ（Shift で範囲を選ぶ）">
          <input
            type="checkbox"
            checked={isSel}
            onChange={() => undefined}
            onClick={(e) => toggleSelect(index, e.shiftKey)}
            aria-label="このブロックを選ぶ"
          />
        </label>
        {it.text_md && (
          <button
            type="button"
            disabled={active}
            title={active ? BUSY_TITLE : "訳文を直す"}
            onClick={() => setEditing({ id: it.block_id, text: it.text_md ?? "" })}
          >
            ✎ 編集
          </button>
        )}
        <button
          type="button"
          disabled={active}
          title={active ? BUSY_TITLE : "このブロックを翻訳し直す"}
          onClick={() => {
            retranslate.reset();
            setDialogIds([it.block_id]);
          }}
        >
          ↻ 翻訳し直す
        </button>
        {it.edit_count > 0 && (
          <button
            type="button"
            disabled={active || undo.isPending}
            title={active ? BUSY_TITLE : "最後の修正を取り消す"}
            onClick={() => undo.mutate(it.block_id)}
          >
            ↶ 元に戻す
          </button>
        )}
      </div>
    );
  }

  return (
    <div className={styles.root} style={{ ["--reader-size" as string]: SIZE_PX[size] }}>
      <div className={styles.head}>
        <div className={styles.titleRow}>
          <Link to={`/documents/${j.document_id}`} className={styles.back} title="文書のプレビューへ">
            ←
          </Link>
          <h1 title={j.document_title ?? undefined}>{j.document_title}</h1>
          <span className={styles.status}>{JOB_STATUS_LABEL[j.status]}</span>
          {j.detected_form && (
            <span className="muted">
              文体：{FORM_LABEL[j.detected_form]}
              {j.options.form === "auto" ? "（自動）" : ""}
            </span>
          )}
          <div className={styles.actions}>
            {active && (
              <button type="button" onClick={() => control.mutate("pause")} disabled={control.isPending}>
                ⏸ 一時停止
              </button>
            )}
            {(j.status === "paused" || j.status === "failed") && (
              <button type="button" className="primary" onClick={() => control.mutate("resume")} disabled={control.isPending}>
                ▶ 再開
              </button>
            )}
            {(active || j.status === "paused") && (
              <button
                type="button"
                onClick={() => confirm("翻訳を中止します。ここまでの訳文は残ります。よろしいですか？") && control.mutate("cancel")}
                disabled={control.isPending}
              >
                ⏹ 中止
              </button>
            )}
            <details className={styles.menu} ref={menu}>
              <summary>⬇ ダウンロード</summary>
              <div className={styles.menuList}>
                <div className={styles.menuGroup}>訳文</div>
                {DOWNLOADS.map(([fmt, label]) => (
                  <a
                    key={fmt}
                    href={api.exportUrl(jobId, fmt, false, split)}
                    download
                    onClick={() => menu.current?.removeAttribute("open")}
                  >
                    {label}
                  </a>
                ))}
                <div className={styles.menuGroup}>対訳（原文と訳文）</div>
                {DOWNLOADS.filter(([fmt]) => fmt !== "txt").map(([fmt, label]) => (
                  <a
                    key={fmt}
                    href={api.exportUrl(jobId, fmt, true, split)}
                    download
                    onClick={() => menu.current?.removeAttribute("open")}
                  >
                    対訳 {label}
                  </a>
                ))}
                {sectionCount > 1 && (
                  <label className={styles.menuCheck}>
                    <input type="checkbox" checked={split} onChange={(e) => setSplitPref(e.target.checked ? "on" : "off")} />
                    章ごとに分けて ZIP にする（{sectionCount} 章）
                  </label>
                )}
              </div>
            </details>
          </div>
        </div>
        <div className={styles.progressRow}>
          <div className={styles.progress} role="progressbar" aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100}>
            <div className={styles.progressFill} style={{ width: `${pct}%` }} />
          </div>
          <span>
            {pct}%（{j.done_chunks}/{j.total_chunks} チャンク）
          </span>
          {active && progress?.eta_seconds != null && <span>残り {formatDuration(progress.eta_seconds)}</span>}
          {active && progress?.tokens_per_sec != null && <span className="muted">{progress.tokens_per_sec} tok/s</span>}
        </div>
        {modelDiffers && (
          <div className={styles.warnBox}>
            このジョブは「{j.model}」で訳しましたが、今の設定のモデルは「{currentModel}」です。
            再開や部分再翻訳をすると「{currentModel}」の訳文が混ざり、訳語や文体がそろわなくなることがあります。
            同じモデルで続けるには、設定画面でモデル名を「{j.model}」に戻してください。
          </div>
        )}
        {active && retrying && (
          <div className={styles.warnBox}>
            {retrying.message}。{retrying.wait} 秒後にやり直します（{retrying.attempt}/{retrying.max} 回目）
          </div>
        )}
        {error && (
          <div className={styles.errorBox}>
            {error}
            {(j.status === "paused" || j.status === "failed") && (
              <>
                {health.data?.engine.state === "ready" && /LM Studio|MLX/.test(error) && (
                  <span className={styles.okText}>
                    {" "}
                    → {health.data.app.engine_kind === "mlx" ? "MLX のサーバー" : "LM Studio "}に接続できるようになりました。
                  </span>
                )}
                <button
                  type="button"
                  className="primary"
                  style={{ marginLeft: 8, padding: "1px 12px" }}
                  onClick={() => control.mutate("resume")}
                  disabled={control.isPending}
                >
                  ▶ 再開
                </button>
              </>
            )}
          </div>
        )}
        {actionError && (
          <div className={styles.errorBox}>
            {actionError}{" "}
            <button type="button" onClick={() => setActionError(null)} style={{ padding: "0 8px" }}>
              閉じる
            </button>
          </div>
        )}
      </div>

      <div className={styles.toolbar}>
        <div className={styles.seg} role="group" aria-label="表示">
          {(
            [
              ["bilingual", "対訳"],
              ["translation", "訳文のみ"],
              ["source", "原文のみ"],
            ] as const
          ).map(([m, l]) => (
            <button key={m} type="button" aria-pressed={mode === m} onClick={() => setMode(m)}>
              {l}
            </button>
          ))}
        </div>
        <label className={styles.toolGroup}>
          <input type="checkbox" checked={rendered === "on"} onChange={(e) => setRendered(e.target.checked ? "on" : "off")} />
          整形して表示
        </label>
        <div className={styles.seg} role="group" aria-label="文字の大きさ">
          {(
            [
              ["s", "小"],
              ["m", "中"],
              ["l", "大"],
            ] as const
          ).map(([s, l]) => (
            <button key={s} type="button" aria-pressed={size === s} onClick={() => setSize(s)} title={`文字：${l}`}>
              {l}
            </button>
          ))}
        </div>
        {reviewIdx.length > 0 && (
          <span className={`${styles.toolGroup} ${styles.reviewNav}`}>
            <span className={styles.warnText}>⚠ 要確認 {reviewIdx.length}</span>
            <button type="button" onClick={() => jumpReview(-1)} aria-label="前の要確認へ">
              ↑
            </button>
            <button type="button" onClick={() => jumpReview(1)} aria-label="次の要確認へ">
              ↓
            </button>
          </span>
        )}
        {headings.length > 0 && (
          <button type="button" className={styles.toolGroup} onClick={() => setTocOpen((o) => !o)} style={{ padding: "2px 10px" }}>
            ☰ 目次
          </button>
        )}
        {selected.size > 0 && (
          <span className={`${styles.toolGroup} ${styles.selection}`}>
            選択中 {selected.size}
            <button
              type="button"
              className="primary"
              disabled={active}
              title={active ? BUSY_TITLE : undefined}
              onClick={() => {
                retranslate.reset();
                setDialogIds(list.filter((it) => selected.has(it.block_id)).map((it) => it.block_id));
              }}
            >
              ↻ まとめて翻訳し直す
            </button>
            <button type="button" onClick={() => setSelected(new Set())}>
              選択を解除
            </button>
          </span>
        )}
      </div>

      <div className={`${styles.body} ${headings.length ? "" : styles.bodyNoToc} ${tocOpen ? styles.tocOpen : ""}`}>
        {headings.length > 0 && (
          <nav className={styles.toc} aria-label="目次">
            {headings.map((h) => {
              const level = Number(h.item.attrs.level ?? 1);
              return (
                <button
                  key={h.item.block_id}
                  type="button"
                  className={currentHeading === h.index ? styles.current : undefined}
                  style={{ paddingLeft: 12 + (level - 1) * 12 }}
                  onClick={() => jump(h.index)}
                  title={headingText(h.item)}
                >
                  {headingText(h.item)}
                </button>
              );
            })}
          </nav>
        )}

        <div ref={scroller} className={`${styles.scroller} ${mode === "bilingual" ? "" : styles.single}`}>
          {mode === "bilingual" && (
            <div className={styles.colHead}>
              <span>原文</span>
              <span>訳文</span>
            </div>
          )}
          {items.isLoading ? (
            <p className="muted" style={{ padding: 20 }}>
              読み込み中…
            </p>
          ) : (
            <div style={{ height: virt.getTotalSize(), position: "relative" }}>
              {range.map((v) => {
                const it = list[v.index];
                const cls = [
                  styles.row,
                  flash === it.block_id ? styles.flash : "",
                  selected.has(it.block_id) ? styles.selected : "",
                ].join(" ");
                return (
                  <div
                    key={v.key}
                    data-index={v.index}
                    ref={virt.measureElement}
                    className={cls}
                    style={{ transform: `translateY(${v.start}px)` }}
                  >
                    {isPlainFigure(it) ? (
                      showBlock(it, it.source_md)
                    ) : mode === "bilingual" ? (
                      <div className={styles.pair}>
                        <div>{showBlock(it, it.source_md, !it.translatable)}</div>
                        <div className={styles.tcell}>
                          {rowActions(it, v.index)}
                          {translationBody(it)}
                        </div>
                      </div>
                    ) : (
                      <div className={`${styles.inner} ${mode === "translation" ? styles.tcell : ""}`}>
                        {mode === "source" ? (
                          showBlock(it, it.source_md, !it.translatable)
                        ) : (
                          <>
                            {rowActions(it, v.index)}
                            {translationBody(it)}
                          </>
                        )}
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </div>
      </div>

      {dialogIds && (
        <RetranslateDialog
          job={j}
          count={dialogIds.length}
          editedCount={editedInDialog}
          busy={retranslate.isPending}
          error={retranslate.error?.message ?? null}
          onClose={() => setDialogIds(null)}
          onSubmit={(r) => retranslate.mutate({ ids: dialogIds, r })}
        />
      )}
    </div>
  );
}
