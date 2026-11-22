import type {
  ApiErrorBody,
  BlockItem,
  DocumentDetail,
  DocumentSummary,
  EngineInfo,
  Health,
  Job,
  JobOptions,
  RetranslateOptions,
  Settings,
  TermCandidate,
  TranslationItem,
  TranslationUpdate,
} from "./types";

export class ApiError extends Error {
  constructor(public status: number, message: string, public body?: ApiErrorBody) {
    super(message);
  }
}

async function handle<T>(res: Response): Promise<T> {
  if (!res.ok) {
    let parsed: ApiErrorBody | undefined;
    try {
      parsed = (await res.json()) as ApiErrorBody;
    } catch {
      parsed = undefined;
    }
    const message =
      parsed?.error?.message ??
      (res.status === 422 ? "入力内容に誤りがあります" : `エラーが発生しました（${res.status}）`);
    throw new ApiError(res.status, message, parsed);
  }
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  const res = await fetch(path, {
    method,
    headers: body === undefined ? undefined : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  return handle<T>(res);
}

export const api = {
  health: () => request<Health>("GET", "/api/health"),
  getSettings: () => request<Settings>("GET", "/api/settings"),
  putSettings: (s: Settings) => request<Settings>("PUT", "/api/settings", s),
  testConnection: (s: Settings) => request<EngineInfo>("POST", "/api/settings/test-connection", s),

  uploadDocument: async (file: File) => {
    const fd = new FormData();
    fd.append("file", file);
    return handle<{ id: string; status: string }>(await fetch("/api/documents", { method: "POST", body: fd }));
  },
  pasteText: (text: string, title?: string) =>
    request<{ id: string; status: string }>("POST", "/api/documents", { text, title }),
  listDocuments: () => request<{ documents: DocumentSummary[] }>("GET", "/api/documents"),
  getDocument: (id: string) => request<DocumentDetail>("GET", `/api/documents/${id}`),
  getBlocks: (id: string, section?: number, limit = 200) =>
    request<{ blocks: BlockItem[] }>(
      "GET",
      `/api/documents/${id}/blocks?limit=${limit}${section === undefined ? "" : `&section=${section}`}`,
    ),
  deleteDocument: (id: string) => request<void>("DELETE", `/api/documents/${id}`),
  extractTerms: (id: string, sections: number[] | null, context: string | null, sourceLang: string | null) =>
    request<{ items: TermCandidate[] }>("POST", `/api/documents/${id}/terms`, {
      sections,
      context,
      source_lang: sourceLang,
    }),

  createJob: (documentId: string, options: JobOptions, sections: number[] | null) =>
    request<{ id: string; status: string; total_chunks: number; estimated_seconds: number }>("POST", "/api/jobs", {
      document_id: documentId,
      range: sections ? { sections } : null,
      options,
    }),
  getJob: (id: string) => request<Job>("GET", `/api/jobs/${id}`),
  getTranslations: (id: string) =>
    request<{ items: TranslationItem[] }>("GET", `/api/jobs/${id}/translations?limit=50000`),
  pauseJob: (id: string) => request<{ ok: boolean }>("POST", `/api/jobs/${id}/pause`),
  resumeJob: (id: string, allowModelChange = false) =>
    request<{ ok: boolean }>(
      "POST",
      `/api/jobs/${id}/resume`,
      allowModelChange ? { allow_model_change: true } : undefined,
    ),
  cancelJob: (id: string) => request<{ ok: boolean }>("POST", `/api/jobs/${id}/cancel`),
  exportUrl: (id: string, format: "md" | "txt" | "html" = "md", bilingual = false, split = false) =>
    `/api/jobs/${id}/export?format=${format}${bilingual ? "&bilingual=true" : ""}${split ? "&split=true" : ""}`,
  retranslate: (
    id: string,
    blockIds: string[],
    overwriteEdited: boolean,
    options: RetranslateOptions,
    allowModelChange = false,
  ) =>
    request<{ chunks: number; blocks: number }>("POST", `/api/jobs/${id}/retranslate`, {
      block_ids: blockIds,
      overwrite_edited: overwriteEdited,
      options,
      allow_model_change: allowModelChange,
    }),
  editTranslation: (id: string, blockId: string, text: string) =>
    request<TranslationUpdate>("PATCH", `/api/jobs/${id}/translations/${blockId}`, { text_md: text }),
  undoTranslation: (id: string, blockId: string) =>
    request<TranslationUpdate>("POST", `/api/jobs/${id}/translations/${blockId}/undo`),
};

/**
 * ジョブを始めたときとモデルが違う（MODEL_CHANGED）と言われたら、利用者に確かめてから続ける。
 * 続けないときは null を返す。
 */
export async function withModelCheck<T>(run: (allowModelChange: boolean) => Promise<T>): Promise<T | null> {
  try {
    return await run(false);
  } catch (e) {
    if (e instanceof ApiError && e.body?.error?.code === "MODEL_CHANGED") {
      return confirm(`${e.message}

このまま続けますか？`) ? run(true) : null;
    }
    throw e;
  }
}
