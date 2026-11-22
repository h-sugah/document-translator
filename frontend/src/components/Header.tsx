import { useState } from "react";
import { Link } from "react-router-dom";
import { useEngineStatus } from "../hooks/useEngineStatus";
import { currentTheme, toggleTheme, type Theme } from "../theme";
import type { EngineState } from "../api/types";
import styles from "./Header.module.css";

const DOT: Record<EngineState, string> = {
  ready: styles.ready,
  not_loaded: styles.warn,
  model_missing: styles.warn,
  unavailable: styles.error,
};

export function Header() {
  const { data, isError } = useEngineStatus();
  const [theme, setTheme] = useState<Theme>(currentTheme());

  const engine = data?.engine;
  const dotClass = engine ? DOT[engine.state] : isError ? styles.error : "";
  const text = isError
    ? "翻訳ツールのサーバーに接続できません"
    : engine
      ? engine.state === "ready"
        ? `${data?.app.engine_kind === "mlx" ? "MLX" : "LM Studio"} 接続中（${engine.model}）`
        : engine.message
      : "確認中…";

  return (
    <header className={styles.header}>
      <Link to="/" className={styles.brand}>
        📄 Document Translator
      </Link>
      <div className={styles.status} title={text} role="status">
        <span className={`${styles.dot} ${dotClass}`} aria-hidden />
        <span className={styles.statusText}>{text}</span>
      </div>
      <button
        type="button"
        className={styles.iconButton}
        onClick={() => setTheme(toggleTheme())}
        aria-label={theme === "dark" ? "ライトテーマにする" : "ダークテーマにする"}
        title={theme === "dark" ? "ライトテーマにする" : "ダークテーマにする"}
      >
        {theme === "dark" ? "☀" : "🌙"}
      </button>
      <Link to="/settings" className={styles.iconButton} aria-label="設定" title="設定">
        ⚙
      </Link>
    </header>
  );
}
