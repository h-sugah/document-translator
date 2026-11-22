import type { DocStatus, JobStatus } from "./api/types";

export function formatDuration(sec: number | null | undefined): string {
  if (sec == null || !isFinite(sec)) return "—";
  if (sec < 60) return "1 分未満";
  const m = Math.round(sec / 60);
  if (m < 60) return `約 ${m} 分`;
  const h = Math.floor(m / 60);
  const rest = m % 60;
  return rest ? `約 ${h} 時間 ${rest} 分` : `約 ${h} 時間`;
}

export function formatDate(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  const now = new Date();
  const sameDay = d.toDateString() === now.toDateString();
  const hm = d.toLocaleTimeString("ja-JP", { hour: "2-digit", minute: "2-digit" });
  return sameDay ? hm : `${d.getMonth() + 1}/${d.getDate()} ${hm}`;
}

export const JOB_STATUS_LABEL: Record<JobStatus, string> = {
  queued: "実行待ち",
  running: "翻訳中",
  paused: "一時停止",
  completed: "完了",
  canceled: "中止",
  failed: "失敗",
};

export const DOC_STATUS_LABEL: Record<DocStatus, string> = {
  parsing: "解析中",
  ready: "未翻訳",
  failed: "読み込み失敗",
};

export const FORM_LABEL = { plain: "だ・である調", polite: "です・ます調" } as const;

export const REVIEW_LABEL: Record<string, string> = {
  empty: "訳文が空",
  too_short: "訳文が短すぎる",
  too_long: "訳文が長すぎる",
  untranslated: "訳されていない",
  mask_lost: "数式・URL などが消えた",
  loop: "同じ文のくり返し",
  context_exceeded: "長すぎて訳せない",
};

export function reviewText(reason: string | null): string {
  if (!reason) return "";
  return reason
    .split(",")
    .map((r) => REVIEW_LABEL[r] ?? r)
    .join("、");
}
