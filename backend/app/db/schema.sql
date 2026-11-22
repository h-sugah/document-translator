-- 基本設計書 4.2 のスキーマ（user_version = 1）
CREATE TABLE IF NOT EXISTS documents (
  id TEXT PRIMARY KEY,
  title TEXT NOT NULL,
  source_format TEXT NOT NULL,
  source_filename TEXT NOT NULL,
  stored_path TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'parsing',   -- parsing | ready | failed
  error_message TEXT,
  meta_json TEXT NOT NULL DEFAULT '{}',
  block_count INTEGER NOT NULL DEFAULT 0,
  token_estimate INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sections (
  document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
  idx INTEGER NOT NULL,
  title TEXT,
  PRIMARY KEY (document_id, idx)
);

CREATE TABLE IF NOT EXISTS blocks (
  document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
  id TEXT NOT NULL,
  seq INTEGER NOT NULL,
  section_index INTEGER NOT NULL,
  type TEXT NOT NULL,
  source_md TEXT NOT NULL,
  translatable INTEGER NOT NULL,
  sep_after TEXT NOT NULL,
  attrs_json TEXT NOT NULL DEFAULT '{}',
  PRIMARY KEY (document_id, id)
);
CREATE INDEX IF NOT EXISTS idx_blocks_seq ON blocks(document_id, seq);

CREATE TABLE IF NOT EXISTS jobs (
  id TEXT PRIMARY KEY,
  document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
  status TEXT NOT NULL,
  options_json TEXT NOT NULL,
  detected_form TEXT,
  model TEXT NOT NULL,
  total_chunks INTEGER NOT NULL DEFAULT 0,
  done_chunks INTEGER NOT NULL DEFAULT 0,
  total_tokens INTEGER NOT NULL DEFAULT 0,
  done_tokens INTEGER NOT NULL DEFAULT 0,
  error_message TEXT,
  created_at TEXT NOT NULL,
  started_at TEXT,
  finished_at TEXT,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS chunks (
  id TEXT PRIMARY KEY,
  job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
  part_index INTEGER NOT NULL,
  seq INTEGER NOT NULL,
  block_ids_json TEXT NOT NULL,
  kind TEXT NOT NULL,
  status TEXT NOT NULL,
  attempts INTEGER NOT NULL DEFAULT 0,
  src_tokens_est INTEGER NOT NULL,
  prompt_tokens INTEGER,
  completion_tokens INTEGER,
  duration_ms INTEGER,
  error_message TEXT,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_chunks_job ON chunks(job_id, part_index, seq);

CREATE TABLE IF NOT EXISTS translations (
  job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
  block_id TEXT NOT NULL,
  text_md TEXT,
  status TEXT NOT NULL,
  review_reason TEXT,
  chunk_id TEXT,
  updated_at TEXT NOT NULL,
  PRIMARY KEY (job_id, block_id)
);

CREATE TABLE IF NOT EXISTS edits (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
  block_id TEXT NOT NULL,
  before_md TEXT,
  after_md TEXT NOT NULL,
  created_at TEXT NOT NULL
);
