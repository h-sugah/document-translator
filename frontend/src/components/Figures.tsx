import { useState } from "react";

/** 元の文書から取り出した図（基本設計書 5.15）。width・height は、読み込む前に場所を空けておくために使う。 */
export interface FigureRef {
  name: string;
  width?: number;
  height?: number;
}

export function figuresOf(attrs: Record<string, unknown>): FigureRef[] {
  return Array.isArray(attrs.figures) ? (attrs.figures as FigureRef[]) : [];
}

/** 「[図]」「[図: 代替テキスト]」だけのブロックか（文の中に図があるブロックは、文の後ろに図を出す） */
export function isFigureOnly(source: string): boolean {
  return /^\s*(\[図(?:[:：][^[\]]*)?\]\s*)+$/.test(source);
}

function Figure({ docId, figure, alt }: { docId: string; figure: FigureRef; alt: string }) {
  const [failed, setFailed] = useState(false);
  if (failed) return <span className="md-figure">[図{alt ? `: ${alt}` : ""}]</span>;
  return (
    <img
      src={`/api/documents/${encodeURIComponent(docId)}/figures/${encodeURIComponent(figure.name)}`}
      width={figure.width}
      height={figure.height}
      alt={alt || "図"}
      onError={() => setFailed(true)}
    />
  );
}

export function Figures({ docId, figures, text }: { docId: string; figures: FigureRef[]; text: string }) {
  const alt = [...text.matchAll(/\[図[:：]\s*([^[\]]*)\]/g)].map((m) => m[1].trim()).join(" ");
  return (
    <div className="figures">
      {figures.map((f, i) => (
        <Figure key={`${f.name}-${i}`} docId={docId} figure={f} alt={alt} />
      ))}
    </div>
  );
}
