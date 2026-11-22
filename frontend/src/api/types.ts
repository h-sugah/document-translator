export type EngineState = "ready" | "not_loaded" | "model_missing" | "unavailable";

export interface EngineInfo {
  state: EngineState;
  model: string;
  context_length: number;
  parallel: number;
  message: string;
  available_models: string[];
}

export type EngineKind = "lmstudio" | "mlx";

export interface Health {
  app: {
    version: string;
    db_schema: number;
    data_dir: string;
    db_ok: boolean;
    db_message: string;
    backup_dir: string;
    last_backup: string | null;
    /** この PC で使う翻訳エンジン（Windows：LM Studio の GGUF 版／macOS：MLX 版） */
    engine_kind: EngineKind;
  };
  engine: EngineInfo;
}

export type Form = "auto" | "plain" | "polite" | "none";

export interface Settings {
  server: { host: string; port: number };
  lmstudio: {
    base_url: string;
    api_token: string;
    model: string;
    connect_timeout_sec: number;
    idle_timeout_sec: number;
    first_load_timeout_sec: number;
  };
  mlx: {
    models_dir: string;
    model: string;
    python: string;
    port: number;
    context_length: number;
    parallel: number;
    connect_timeout_sec: number;
    idle_timeout_sec: number;
    load_timeout_sec: number;
  };
  translation: {
    target_lang: string;
    chunk_tokens: number;
    parallel: number | "auto";
    history_pairs: number;
    max_retries: number;
    max_chunk_attempts: number;
    default_form: Form;
    ascii_spacing: AsciiSpacing;
    fallback_context_length: number;
    fallback_parallel: number;
  };
  pdf: { remove_header_footer: boolean; translate_references: boolean; section_pages: number };
  export: { newline: "lf" | "crlf" };
  limits: { max_upload_mb: number; epub_max_entries: number; epub_max_uncompressed_mb: number };
  logging: { log_text: boolean };
}

export interface ApiErrorBody {
  error?: { code: string; message: string; detail?: unknown };
  detail?: unknown; // FastAPI の入力検証エラー
}

export type DocStatus = "parsing" | "ready" | "failed";
export type JobStatus = "queued" | "running" | "paused" | "completed" | "canceled" | "failed";

export interface DocumentSummary {
  id: string;
  title: string;
  source_format: string;
  source_filename: string;
  status: DocStatus;
  error_message: string | null;
  block_count: number;
  token_estimate: number;
  created_at: string;
  job_id: string | null;
  job_status: JobStatus | null;
  done_chunks: number | null;
  total_chunks: number | null;
  job_updated_at: string | null;
  job_error: string | null;
  review_count: number | null;
}

export interface SectionSummary {
  index: number;
  title: string | null;
  block_count: number;
  translatable_count: number;
  token_estimate: number;
  pages: [number, number] | null;
}

export interface DocumentDetail {
  id: string;
  title: string;
  source_format: string;
  source_filename: string;
  status: DocStatus;
  error_message: string | null;
  block_count: number;
  token_estimate: number;
  estimated_seconds: number;
  parallel: number;
  created_at: string;
  sections: SectionSummary[];
  jobs: { id: string; status: JobStatus; created_at: string; done_chunks: number; total_chunks: number }[];
}

export interface BlockItem {
  id: string;
  seq: number;
  section_index: number;
  type: string;
  source_md: string;
  translatable: boolean;
  attrs: Record<string, unknown>;
}

/** 英数字と日本語の間の空白：入れない／英字の前後に入れる／そろえない */
export type AsciiSpacing = "remove" | "insert" | "keep";

export interface GlossaryEntry {
  source: string;
  target: string;
}

/** 原文から取り出した用語の候補（翻訳の質の改善 A） */
export interface TermCandidate extends GlossaryEntry {
  count: number;
  kind: "acronym" | "name" | "hyphen" | "phrase" | "noun";
}

export interface JobOptions {
  source_lang: string | null;
  form: Form;
  context: string | null;
  glossary: GlossaryEntry[];
  history_pairs: number;
  preset: string | null;
}

export interface Job {
  id: string;
  document_id: string;
  document_title: string | null;
  status: JobStatus;
  options: JobOptions & { target_lang: string };
  detected_form: "plain" | "polite" | null;
  model: string;
  total_chunks: number;
  done_chunks: number;
  total_tokens: number;
  done_tokens: number;
  error_message: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  updated_at: string;
}

export type TranslationStatus = "pending" | "done" | "needs_review" | "error" | "edited" | "skipped";

export interface TranslationItem {
  block_id: string;
  seq: number;
  section_index: number;
  type: string;
  source_md: string;
  translatable: boolean;
  attrs: Record<string, unknown>;
  text_md: string | null;
  status: TranslationStatus | null;
  review_reason: string | null;
  edit_count: number;
}

export interface TranslationUpdate {
  block_id: string;
  text_md: string | null;
  status: TranslationStatus;
  review_reason: string | null;
  edit_count?: number;
}

export interface RetranslateOptions {
  form?: Form;
  context?: string;
  glossary?: GlossaryEntry[];
}

export interface JobProgress {
  done_chunks: number;
  total_chunks: number;
  done_tokens: number;
  total_tokens: number;
  tokens_per_sec: number | null;
  eta_seconds: number | null;
}
