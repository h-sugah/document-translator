import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../api/client";
import type { AsciiSpacing, EngineInfo, Form, Health, Settings } from "../api/types";
import styles from "./SettingsPage.module.css";

const FORM_LABEL: Record<Form, string> = {
  auto: "自動でそろえる",
  plain: "だ・である調",
  polite: "です・ます調",
  none: "指定しない",
};

/** ⑥ 設定（基本設計書 7.6） */
export function SettingsPage() {
  const qc = useQueryClient();
  const { data, isLoading, error } = useQuery({ queryKey: ["settings"], queryFn: api.getSettings });
  const [draft, setDraft] = useState<Settings | null>(null);
  const [test, setTest] = useState<EngineInfo | null>(null);

  useEffect(() => {
    if (data) setDraft(structuredClone(data));
  }, [data]);

  const save = useMutation({
    mutationFn: api.putSettings,
    onSuccess: (saved) => {
      qc.setQueryData(["settings"], saved);
      qc.invalidateQueries({ queryKey: ["health"] });
    },
  });
  const testConn = useMutation({ mutationFn: api.testConnection, onSuccess: setTest });

  if (isLoading || !draft) return <div className="page muted">読み込み中…</div>;
  if (error) return <div className="page">設定を読み込めませんでした。</div>;

  /** draft の一部を書き換える */
  function set<K extends keyof Settings>(group: K, patch: Partial<Settings[K]>) {
    setDraft((d) => (d ? { ...d, [group]: { ...d[group], ...patch } } : d));
    save.reset();
  }

  const health = qc.getQueryData<Health>(["health"]);
  const models = test?.available_models.length
    ? test.available_models
    : (health?.engine.available_models ?? []);
  const parallelAuto = draft.translation.parallel === "auto";
  // Windows は LM Studio（GGUF 版）、macOS は MLX 版。設定ファイルは共有するが、画面にはこの PC の分だけ出す
  const isMlx = health?.app.engine_kind === "mlx";
  const engineName = isMlx ? "MLX" : "LM Studio";
  const engineGroup = isMlx ? "mlx" : "lmstudio";
  const mlxModels = models.includes(draft.mlx.model) ? models : [draft.mlx.model, ...models];
  const testResult = test && (
    <span className={test.state === "ready" ? styles.ok : test.state === "unavailable" ? styles.error : styles.warn}>
      {test.state === "ready"
        ? isMlx
          ? `接続できました（1件の上限 ${test.context_length.toLocaleString()} トークン、同時に ${test.parallel} 件）`
          : `接続できました（コンテキスト長 ${test.context_length.toLocaleString()}、並列数 ${test.parallel}。` +
            `コンテキスト長は並列の処理全体で分け合うので、1件あたり約 ${Math.floor(
              test.context_length / Math.max(test.parallel, 1),
            ).toLocaleString()} トークン）`
        : isMlx && test.state === "not_loaded"
          ? `モデルが見つかりました。${test.message}`
          : test.message}
    </span>
  );

  return (
    <div className="page">
      <h1>設定</h1>
      <form
        className={styles.form}
        onSubmit={(e) => {
          e.preventDefault();
          save.mutate(draft);
        }}
      >
        {isMlx && (
          <fieldset className={styles.group}>
            <legend>MLX（PLaMo 3 Translate の MLX 版）</legend>
            <label className={styles.row}>
              <span>モデル</span>
              <select value={draft.mlx.model} onChange={(e) => set("mlx", { model: e.target.value })}>
                {mlxModels.map((m) => (
                  <option key={m} value={m}>
                    {m}
                    {models.includes(m) ? "" : "（見つかりません）"}
                  </option>
                ))}
              </select>
            </label>
            <label className={styles.row}>
              <span>モデルを探すフォルダー</span>
              <input
                type="text"
                value={draft.mlx.models_dir}
                onChange={(e) => set("mlx", { models_dir: e.target.value })}
              />
            </label>
            <label className={styles.row}>
              <span>1件の上限（トークン）</span>
              <input
                type="number"
                min={2048}
                max={32768}
                step={1024}
                value={draft.mlx.context_length}
                onChange={(e) => set("mlx", { context_length: Number(e.target.value) })}
              />
            </label>
            <label className={styles.row}>
              <span>同時に訳す数</span>
              <input
                type="number"
                min={1}
                max={16}
                value={draft.mlx.parallel}
                onChange={(e) => set("mlx", { parallel: Number(e.target.value) })}
              />
            </label>
            <label className={styles.row}>
              <span>ポート</span>
              <input
                type="number"
                min={1024}
                max={65535}
                value={draft.mlx.port}
                onChange={(e) => set("mlx", { port: Number(e.target.value) })}
              />
            </label>
            <div className={styles.actions}>
              <button type="button" onClick={() => testConn.mutate(draft)} disabled={testConn.isPending}>
                {testConn.isPending ? "確認中…" : "モデルを確認"}
              </button>
              {testResult}
              {testConn.isError && <span className={styles.error}>{testConn.error.message}</span>}
            </div>
            <p className="muted">
              モデルや上の値を変えて保存すると、次の翻訳で MLX のサーバーを起動し直します（モデルの読み込みに数十秒かかります）。
              PLaMo 3 Translate の MLX 版は、LM Studio でダウンロードしたものを使えます（LM Studio では読み込めないため、このツールが動かします）。
            </p>
          </fieldset>
        )}

        <fieldset className={styles.group} hidden={isMlx}>
          <legend>LM Studio</legend>
          <label className={styles.row}>
            <span>URL</span>
            <input
              type="text"
              value={draft.lmstudio.base_url}
              onChange={(e) => set("lmstudio", { base_url: e.target.value })}
            />
          </label>
          <label className={styles.row}>
            <span>API トークン（任意）</span>
            <input
              type="password"
              autoComplete="off"
              value={draft.lmstudio.api_token}
              onChange={(e) => set("lmstudio", { api_token: e.target.value })}
            />
          </label>
          <label className={styles.row}>
            <span>モデル</span>
            <input
              type="text"
              list="model-list"
              value={draft.lmstudio.model}
              onChange={(e) => set("lmstudio", { model: e.target.value })}
            />
            <datalist id="model-list">
              {models.map((m) => (
                <option key={m} value={m} />
              ))}
            </datalist>
          </label>
          <div className={styles.actions}>
            <button type="button" onClick={() => testConn.mutate(draft)} disabled={testConn.isPending}>
              {testConn.isPending ? "確認中…" : "接続テスト"}
            </button>
            {testResult}
            {testConn.isError && <span className={styles.error}>{testConn.error.message}</span>}
          </div>
        </fieldset>

        <fieldset className={styles.group}>
          <legend>翻訳</legend>
          <label className={styles.row}>
            <span>チャンクの大きさ（トークン）</span>
            <input
              type="number"
              min={100}
              max={16000}
              value={draft.translation.chunk_tokens}
              onChange={(e) => set("translation", { chunk_tokens: Number(e.target.value) })}
            />
          </label>
          <div className={styles.row}>
            <span>並列数</span>
            <div className={styles.inline}>
              <label>
                <input
                  type="checkbox"
                  checked={parallelAuto}
                  onChange={(e) =>
                    set("translation", { parallel: e.target.checked ? "auto" : draft.translation.fallback_parallel })
                  }
                />{" "}
                {engineName} に合わせる
              </label>
              {!parallelAuto && (
                <input
                  type="number"
                  min={1}
                  max={16}
                  aria-label="並列数"
                  value={draft.translation.parallel as number}
                  onChange={(e) => set("translation", { parallel: Number(e.target.value) })}
                />
              )}
            </div>
          </div>
          <label className={styles.row}>
            <span>対訳履歴の数</span>
            <input
              type="number"
              min={0}
              max={5}
              value={draft.translation.history_pairs}
              onChange={(e) => set("translation", { history_pairs: Number(e.target.value) })}
            />
          </label>
          <label className={styles.row}>
            <span>文体の初期値</span>
            <select
              value={draft.translation.default_form}
              onChange={(e) => set("translation", { default_form: e.target.value as Form })}
            >
              {(Object.keys(FORM_LABEL) as Form[]).map((f) => (
                <option key={f} value={f}>
                  {FORM_LABEL[f]}
                </option>
              ))}
            </select>
          </label>
          <label className={styles.row}>
            <span>英数字と日本語の間の空白</span>
            <select
              value={draft.translation.ascii_spacing}
              onChange={(e) => set("translation", { ascii_spacing: e.target.value as AsciiSpacing })}
            >
              <option value="remove">入れない（Pythonで）</option>
              <option value="insert">英字の前後に入れる（Python で）</option>
              <option value="keep">そろえない（モデルの出力のまま）</option>
            </select>
          </label>
          <label className={styles.row}>
            <span>応答を待つ時間（秒）</span>
            <input
              type="number"
              min={10}
              max={3600}
              value={draft[engineGroup].idle_timeout_sec}
              onChange={(e) => set(engineGroup, { idle_timeout_sec: Number(e.target.value) })}
            />
          </label>
          <label className={styles.row}>
            <span>やり直しの回数</span>
            <input
              type="number"
              min={0}
              max={10}
              value={draft.translation.max_retries}
              onChange={(e) => set("translation", { max_retries: Number(e.target.value) })}
            />
          </label>
        </fieldset>

        <fieldset className={styles.group}>
          <legend>PDF</legend>
          <label className={styles.row}>
            <span>ヘッダー・フッターを除く</span>
            <input
              type="checkbox"
              checked={draft.pdf.remove_header_footer}
              onChange={(e) => set("pdf", { remove_header_footer: e.target.checked })}
            />
          </label>
          <label className={styles.row}>
            <span>参考文献を訳す（初期値）</span>
            <input
              type="checkbox"
              checked={draft.pdf.translate_references}
              onChange={(e) => set("pdf", { translate_references: e.target.checked })}
            />
          </label>
        </fieldset>

        <fieldset className={styles.group}>
          <legend>出力とログ</legend>
          <label className={styles.row}>
            <span>改行コード</span>
            <select
              value={draft.export.newline}
              onChange={(e) => set("export", { newline: e.target.value as "lf" | "crlf" })}
            >
              <option value="lf">LF</option>
              <option value="crlf">CRLF</option>
            </select>
          </label>
          <label className={styles.row}>
            <span>原文・訳文をログに出す</span>
            <input
              type="checkbox"
              checked={draft.logging.log_text}
              onChange={(e) => set("logging", { log_text: e.target.checked })}
            />
          </label>
        </fieldset>

        <div className={styles.actions}>
          <button type="submit" className="primary" disabled={save.isPending}>
            {save.isPending ? "保存中…" : "保存"}
          </button>
          {save.isSuccess && <span className={styles.ok}>保存しました</span>}
          {save.isError && <span className={styles.error}>{save.error.message}</span>}
        </div>
      </form>
      {health && (
        <p className="muted">
          データとログの保存場所：<code>{health.app.data_dir.replace(/[\\/]data$/, "")}</code>
          <br />
          データベースのバックアップ：<code>{health.app.backup_dir}</code>
          {health.app.last_backup ? `（最新：${health.app.last_backup}、直近 5 日分を保存）` : ""}
        </p>
      )}
      <p className="muted" hidden={isMlx}>
        大きな文書を速く訳すには、LM Studio でモデルを読み込むときのコンテキスト長を、「1件 約 4,000〜5,500 トークン × 並列数」を目安に増やしてください（例：並列 4 なら 16,384 以上）。足りないときは、ツールが自動で同時に訳す量を減らします。
      </p>
    </div>
  );
}
