import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { useMutation, useQuery } from "@tanstack/react-query";
import { api } from "../api/client";
import type { Form, GlossaryEntry } from "../api/types";
import { Figures, figuresOf, isFigureOnly } from "../components/Figures";
import { JOB_STATUS_LABEL, formatDate, formatDuration } from "../format";
import { PRESETS, SOURCE_LANGS } from "../presets";
import styles from "./PreviewPage.module.css";

const FORMS: [Form, string][] = [
  ["auto", "自動でそろえる"],
  ["plain", "だ・である調"],
  ["polite", "です・ます調"],
  ["none", "指定しない"],
];

/** ② プレビュー（基本設計書 7.4）：構成の確認と翻訳オプション */
export function PreviewPage() {
  const { docId = "" } = useParams();
  const nav = useNavigate();
  const doc = useQuery({
    queryKey: ["document", docId],
    queryFn: () => api.getDocument(docId),
    refetchInterval: (q) => (q.state.data?.status === "parsing" ? 1000 : false),
  });
  // ヘッダーと同じ翻訳エンジンの状態（つながらないときは翻訳を始められないようにする）
  const health = useQuery({ queryKey: ["health"], queryFn: api.health, refetchInterval: 10_000 });
  const engine = health.data?.engine;
  const engineBlocked = engine?.state === "unavailable" || engine?.state === "model_missing";

  const [checked, setChecked] = useState<Set<number>>(new Set());
  const [viewing, setViewing] = useState<number | null>(null);
  const [preset, setPreset] = useState("technical");
  const [sourceLang, setSourceLang] = useState("");
  const [form, setForm] = useState<Form>("auto");
  const [context, setContext] = useState(PRESETS[0].context);
  const [history, setHistory] = useState(PRESETS[0].history_pairs);
  const [terms, setTerms] = useState<(GlossaryEntry & { count?: number })[]>([{ source: "", target: "" }]);
  const [termNote, setTermNote] = useState<string | null>(null);

  const sections = doc.data?.sections ?? [];
  useEffect(() => {
    if (doc.data?.status === "ready") {
      setChecked(new Set(sections.filter((s) => s.translatable_count > 0).map((s) => s.index)));
      setViewing((v) => v ?? sections[0]?.index ?? null);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [doc.data?.status, sections.length]);

  const blocks = useQuery({
    queryKey: ["blocks", docId, viewing],
    queryFn: () => api.getBlocks(docId, viewing ?? undefined, 80),
    enabled: viewing !== null && doc.data?.status === "ready",
  });

  const selectedTokens = useMemo(
    () => sections.filter((s) => checked.has(s.index)).reduce((a, s) => a + s.token_estimate, 0),
    [sections, checked],
  );
  const totalTokens = sections.reduce((a, s) => a + s.token_estimate, 0);
  const estimate = doc.data && totalTokens ? (doc.data.estimated_seconds * selectedTokens) / totalTokens : null;

  const start = useMutation({
    mutationFn: () => {
      const all = sections.filter((s) => s.translatable_count > 0).every((s) => checked.has(s.index));
      return api.createJob(
        docId,
        {
          source_lang: sourceLang || null,
          form,
          context: context.trim() || null,
          glossary: terms
            .filter((t) => t.source.trim() && t.target.trim())
            .map((t) => ({ source: t.source, target: t.target })),
          history_pairs: history,
          preset,
        },
        all ? null : Array.from(checked).sort((a, b) => a - b),
      );
    },
    onSuccess: (r) => nav(`/jobs/${r.id}`),
  });

  // 原文から用語を取り出し、訳語の案を付けて用語の欄に足す（翻訳の質の改善 A）
  const extract = useMutation({
    mutationFn: () => {
      const all = sections.filter((s) => s.translatable_count > 0).every((s) => checked.has(s.index));
      return api.extractTerms(
        docId,
        all ? null : Array.from(checked).sort((a, b) => a - b),
        context.trim() || null,
        sourceLang || null,
      );
    },
    onSuccess: (r) => {
      const kept = terms.filter((t) => t.source.trim());
      const have = new Set(kept.map((t) => t.source.trim().toLowerCase()));
      const added = r.items.filter((c) => !have.has(c.source.toLowerCase()));
      const next = [...kept, ...added.map((c) => ({ source: c.source, target: c.target, count: c.count }))];
      setTerms(next.length ? next : [{ source: "", target: "" }]);
      setTermNote(
        r.items.length === 0
          ? "何度も出てくる用語は見つかりませんでした。"
          : `用語を ${added.length} 件追加しました。訳語を確かめ、不要なものは × で消してから翻訳を開始してください。`,
      );
    },
  });

  if (doc.isLoading) return <div className="page muted">読み込み中…</div>;
  if (doc.isError || !doc.data) return <div className="page">文書が見つかりません。</div>;
  const d = doc.data;

  if (d.status === "parsing") return <div className="page">「{d.source_filename}」を解析しています…</div>;
  if (d.status === "failed")
    return (
      <div className="page">
        <p className={styles.error}>{d.error_message}</p>
        <Link to="/">← ホームに戻る</Link>
      </div>
    );

  function applyPreset(id: string) {
    const p = PRESETS.find((x) => x.id === id);
    setPreset(id);
    if (p) {
      setContext(p.context);
      setHistory(p.history_pairs);
    }
  }

  function toggle(i: number) {
    setChecked((prev) => {
      const next = new Set(prev);
      if (next.has(i)) next.delete(i);
      else next.add(i);
      return next;
    });
  }

  function setTerm(i: number, patch: Partial<GlossaryEntry>) {
    setTerms((ts) => ts.map((t, j) => (j === i ? { ...t, ...patch } : t)));
  }

  return (
    <div className="page">
      <div className={styles.top}>
        <Link to="/" className={styles.back}>
          ←
        </Link>
        <h1>{d.title}</h1>
        <span className="muted">
          {d.source_format.toUpperCase()}・{d.block_count} ブロック・約 {d.token_estimate.toLocaleString()} トークン
        </span>
      </div>

      <div className={styles.layout}>
        <section className={styles.panel}>
          <h2>構成（翻訳する範囲を選ぶ）</h2>
          <ul className={styles.sections}>
            {sections.map((s) => (
              <li key={s.index} className={viewing === s.index ? styles.selected : undefined}>
                <input
                  type="checkbox"
                  aria-label={`${s.title ?? `部分 ${s.index + 1}`} を翻訳する`}
                  checked={checked.has(s.index)}
                  disabled={s.translatable_count === 0}
                  onChange={() => toggle(s.index)}
                />
                <button type="button" className={styles.secTitle} onClick={() => setViewing(s.index)}>
                  {s.title ?? `（見出しなし ${s.index + 1}）`}
                </button>
                <span className={styles.secMeta}>
                  {s.pages ? `p.${s.pages[0]}-${s.pages[1]}・` : ""}
                  {s.translatable_count}/{s.block_count}
                </span>
              </li>
            ))}
          </ul>
          <h2>原文のプレビュー</h2>
          <div className={styles.preview}>
            {blocks.data?.blocks.map((b) => {
              const figures = figuresOf(b.attrs);
              if (b.attrs.in_figure) return null; // 図の中の文字は、画像と重なるので出さない
              return (
                <div key={b.id}>
                  {!(figures.length && isFigureOnly(b.source_md)) && (
                    <pre className={`${styles.previewBlock} ${b.translatable ? "" : styles.notTranslated}`}>{b.source_md}</pre>
                  )}
                  {figures.length > 0 && <Figures docId={docId} figures={figures} text={b.source_md} />}
                </div>
              );
            }) ?? <span className="muted">読み込み中…</span>}
          </div>
        </section>

        <aside className={styles.panel}>
          <h2>翻訳オプション</h2>
          <label className={styles.field}>
            <span>文書の種類</span>
            <select value={preset} onChange={(e) => applyPreset(e.target.value)}>
              {PRESETS.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.label}
                </option>
              ))}
            </select>
          </label>
          <label className={styles.field}>
            <span>原文の言語</span>
            <select value={sourceLang} onChange={(e) => setSourceLang(e.target.value)}>
              {SOURCE_LANGS.map(([v, l]) => (
                <option key={v} value={v}>
                  {l}
                </option>
              ))}
            </select>
          </label>
          <fieldset className={styles.field} style={{ border: "none", padding: 0, margin: "0 0 14px" }}>
            <span>文体</span>
            <div className={styles.radios}>
              {FORMS.map(([v, l]) => (
                <label key={v}>
                  <input type="radio" name="form" checked={form === v} onChange={() => setForm(v)} /> {l}
                </label>
              ))}
            </div>
          </fieldset>
          <label className={styles.field}>
            <span>文脈（分野、登場人物など）</span>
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
                  placeholder="attention"
                  title={t.count ? `原文に ${t.count} 回` : undefined}
                  onChange={(e) => setTerm(i, { source: e.target.value })}
                />
                <span>=</span>
                <input
                  type="text"
                  aria-label="訳語"
                  value={t.target}
                  placeholder="注意機構"
                  onChange={(e) => setTerm(i, { target: e.target.value })}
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
            <div className={styles.termActions}>
              <button type="button" onClick={() => setTerms((ts) => [...ts, { source: "", target: "" }])}>
                ＋ 用語を追加
              </button>
              <button
                type="button"
                disabled={!checked.size || extract.isPending || engineBlocked}
                aria-describedby="extract-help"
                onClick={() => extract.mutate()}
              >
                {extract.isPending ? "用語を抽出しています…" : "原文から用語を抽出"}
              </button>
              {terms.length > 3 && (
                <button
                  type="button"
                  onClick={() => {
                    setTerms([{ source: "", target: "" }]);
                    setTermNote(null);
                  }}
                >
                  すべて消す
                </button>
              )}
            </div>
            {termNote ? (
              <p className={`muted ${styles.termNote}`}>{termNote}</p>
            ) : (
              <p id="extract-help" className={`muted ${styles.termNote}`}>
                「原文から用語を抽出」：選んだ範囲で何度も出てくる語を取り出し、訳語の案を付けます。長い文書の訳語をそろえるのに役立ちます。
              </p>
            )}
            {extract.isError && <p className={styles.error}>{extract.error.message}</p>}
          </div>
          <details>
            <summary>詳細設定</summary>
            <label className={styles.field} style={{ marginTop: 8 }}>
              <span>対訳履歴の数（直前の何組をモデルに見せるか）</span>
              <input
                type="number"
                min={0}
                max={5}
                value={history}
                onChange={(e) => setHistory(Number(e.target.value))}
              />
            </label>
          </details>

          <p className={styles.estimate}>
            所要時間の目安：<strong>{formatDuration(estimate)}</strong>
            <span className="muted">（{d.parallel} 件並列）</span>
          </p>
          {engineBlocked && engine && (
            <p className={styles.error}>
              {engine.message}
              {engine.state === "model_missing" && "（設定画面でモデル名を確認してください）"}
            </p>
          )}
          <button
            type="button"
            className={`primary ${styles.start}`}
            disabled={!checked.size || start.isPending || engineBlocked}
            onClick={() => start.mutate()}
          >
            {start.isPending ? "準備中…" : "翻訳を開始"}
          </button>
          {start.isError && <p className={styles.error}>{start.error.message}</p>}

          {d.jobs.length > 0 && (
            <div className={styles.jobs}>
              <div className="muted">これまでの翻訳</div>
              {d.jobs.map((j) => (
                <div key={j.id}>
                  <Link to={`/jobs/${j.id}`}>
                    {formatDate(j.created_at)}・{JOB_STATUS_LABEL[j.status]}（{j.done_chunks}/{j.total_chunks}）
                  </Link>
                </div>
              ))}
            </div>
          )}
        </aside>
      </div>
    </div>
  );
}
