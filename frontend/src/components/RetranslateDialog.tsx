import { useEffect, useRef, useState } from "react";
import type { Form, GlossaryEntry, Job } from "../api/types";
import styles from "./RetranslateDialog.module.css";

export interface RetranslateRequest {
  form?: Form;
  context?: string;
  glossary?: GlossaryEntry[];
  overwriteEdited: boolean;
}

const FORMS: [Form | "", string][] = [
  ["", "最初の翻訳と同じ"],
  ["plain", "だ・である調"],
  ["polite", "です・ます調"],
  ["none", "指定しない"],
];

/** 部分再翻訳のオプション（基本設計書 5.12）。初期値は最初の翻訳のオプション。 */
export function RetranslateDialog({
  job,
  count,
  editedCount,
  busy,
  error,
  onSubmit,
  onClose,
}: {
  job: Job;
  count: number;
  editedCount: number;
  busy: boolean;
  error: string | null;
  onSubmit: (r: RetranslateRequest) => void;
  onClose: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [form, setForm] = useState<Form | "">("");
  const [context, setContext] = useState(job.options.context ?? "");
  const [terms, setTerms] = useState<GlossaryEntry[]>(
    job.options.glossary.length ? job.options.glossary : [{ source: "", target: "" }],
  );
  const [overwrite, setOverwrite] = useState(false);

  useEffect(() => {
    dialog.current?.showModal();
  }, []);

  const target = count - (overwrite ? 0 : editedCount);

  return (
    <dialog ref={dialog} className={styles.dialog} onClose={onClose} onCancel={onClose}>
      <form
        method="dialog"
        onSubmit={(e) => {
          e.preventDefault();
          onSubmit({
            form: form || undefined,
            context: context !== (job.options.context ?? "") ? context : undefined,
            glossary: JSON.stringify(terms) !== JSON.stringify(job.options.glossary) ? terms : undefined,
            overwriteEdited: overwrite,
          });
        }}
      >
        <h2>翻訳し直す（{count} ブロック）</h2>
        <label className={styles.field}>
          <span>文体</span>
          <select value={form} onChange={(e) => setForm(e.target.value as Form | "")}>
            {FORMS.map(([v, l]) => (
              <option key={v} value={v}>
                {l}
                {v === "" && job.detected_form ? `（${job.detected_form === "plain" ? "だ・である調" : "です・ます調"}）` : ""}
              </option>
            ))}
          </select>
        </label>
        <label className={styles.field}>
          <span>文脈</span>
          <textarea value={context} onChange={(e) => setContext(e.target.value)} />
        </label>
        <div className={styles.field}>
          <span>用語（原語 = 訳語）</span>
          {terms.map((t, i) => (
            <div key={i} className={styles.term}>
              <input
                type="text"
                aria-label="原語"
                value={t.source}
                onChange={(e) => setTerms((ts) => ts.map((x, j) => (j === i ? { ...x, source: e.target.value } : x)))}
              />
              <span>=</span>
              <input
                type="text"
                aria-label="訳語"
                value={t.target}
                onChange={(e) => setTerms((ts) => ts.map((x, j) => (j === i ? { ...x, target: e.target.value } : x)))}
              />
              <button
                type="button"
                aria-label="この用語を削除"
                onClick={() => setTerms((ts) => (ts.length > 1 ? ts.filter((_, j) => j !== i) : [{ source: "", target: "" }]))}
              >
                ×
              </button>
            </div>
          ))}
          <button type="button" onClick={() => setTerms((ts) => [...ts, { source: "", target: "" }])}>
            ＋ 用語を追加
          </button>
        </div>
        {editedCount > 0 && (
          <label className={styles.check}>
            <input type="checkbox" checked={overwrite} onChange={(e) => setOverwrite(e.target.checked)} />
            手で直したブロック（{editedCount} 個）も翻訳し直す
          </label>
        )}
        {error && <p className={styles.error}>{error}</p>}
        <div className={styles.actions}>
          <button type="button" onClick={onClose}>
            キャンセル
          </button>
          <button type="submit" className="primary" disabled={busy || target <= 0}>
            {busy ? "準備中…" : `${target} ブロックを翻訳し直す`}
          </button>
        </div>
      </form>
    </dialog>
  );
}
