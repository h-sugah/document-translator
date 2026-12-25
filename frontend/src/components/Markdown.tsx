import { memo, useMemo } from "react";
import MarkdownIt from "markdown-it";
import DOMPurify from "dompurify";

/**
 * Markdown を整形して表示する（基本設計書 10 章：表示の前に無害化する）。
 * - 文書に含まれる HTML は、上付き・下付き・改行など、ごく一部のタグだけを残す（DOMPurify で制限）
 * - 文書の中の画像の参照（外部の URL など）は読み込まず、代替テキストを [図: …] として表示する
 *   （取り込みのときに保存した図は Figures.tsx が表示する）
 * - リンクは新しいタブで開く
 */
const md = new MarkdownIt({ html: true, linkify: true, typographer: false });

const ALLOWED_TAGS = [
  "p", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "li", "blockquote", "pre", "code", "em", "strong",
  "a", "table", "thead", "tbody", "tr", "th", "td", "hr", "del", "s", "span", "br", "sup", "sub",
];
const ALLOWED_ATTR = ["href", "target", "rel", "class", "title", "start"];

md.renderer.rules.image = (tokens, idx) => {
  const alt = tokens[idx].content;
  return `<span class="md-figure">[図${alt ? `: ${md.utils.escapeHtml(alt)}` : ""}]</span>`;
};

const linkOpen = md.renderer.rules.link_open ?? ((t, i, o, _e, self) => self.renderToken(t, i, o));
md.renderer.rules.link_open = (tokens, idx, options, env, self) => {
  tokens[idx].attrSet("target", "_blank");
  tokens[idx].attrSet("rel", "noopener noreferrer");
  return linkOpen(tokens, idx, options, env, self);
};

export function renderMarkdown(source: string): string {
  return DOMPurify.sanitize(md.render(source), { ALLOWED_TAGS, ALLOWED_ATTR, ALLOWED_URI_REGEXP: /^(?:https?:|mailto:|#)/i });
}

export const Markdown = memo(function Markdown({ source, className }: { source: string; className?: string }) {
  const html = useMemo(() => renderMarkdown(source), [source]);
  return <div className={`md ${className ?? ""}`} dangerouslySetInnerHTML={{ __html: html }} />;
});
