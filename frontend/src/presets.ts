/** 文書の種類のプリセット（基本設計書 8.2） */
export interface Preset {
  id: string;
  label: string;
  history_pairs: number;
  context: string;
}

export const PRESETS: Preset[] = [
  { id: "technical", label: "技術文書・マニュアル", history_pairs: 1, context: "ソフトウェアの技術文書。" },
  { id: "paper", label: "論文", history_pairs: 1, context: "学術論文。分野：" },
  { id: "novel", label: "書籍（小説）", history_pairs: 2, context: "小説。主な登場人物：" },
  { id: "general", label: "書籍（一般書）", history_pairs: 2, context: "一般向けの書籍。" },
  { id: "business", label: "ビジネス文書", history_pairs: 1, context: "ビジネス文書。" },
];

export const SOURCE_LANGS: [string, string][] = [
  ["", "自動"],
  ["en", "英語"],
  ["zh-hans", "中国語（簡体字）"],
  ["zh-hant", "中国語（繁体字）"],
  ["ko", "韓国語"],
  ["fr", "フランス語"],
  ["de", "ドイツ語"],
  ["es", "スペイン語"],
  ["it", "イタリア語"],
  ["pt", "ポルトガル語"],
  ["ru", "ロシア語"],
  ["vi", "ベトナム語"],
  ["th", "タイ語"],
  ["id", "インドネシア語"],
  ["ar", "アラビア語"],
  ["hi", "ヒンディー語"],
];
