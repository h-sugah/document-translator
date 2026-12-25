"""HTML の出力（基本設計書 5.13）。

- Markdown を HTML にし、nh3 で無害化してから、1ファイルで完結するテンプレート（埋め込み CSS）に入れる
- 見出しから目次を作る
- 文書の中の画像の参照（外部の URL など）は読み込まず、代替テキストを [図: …] として出す。
  取り込みのときに保存した図は、exporters/figures.py が無害化のあとで埋め込む
- ライト／ダーク（OS の設定に従い、ボタンで切り替えられる）
"""
from __future__ import annotations

import html as htmllib
from functools import lru_cache

import nh3
from markdown_it import MarkdownIt
from mdit_py_plugins.dollarmath import dollarmath_plugin
from mdit_py_plugins.footnote import footnote_plugin
from mdit_py_plugins.front_matter import front_matter_plugin

ALLOWED_TAGS = {
    "p", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "li", "blockquote", "pre", "code", "em", "strong",
    "a", "table", "thead", "tbody", "tr", "th", "td", "hr", "del", "s", "span", "div", "br", "sup", "sub",
    "section",
}
ALLOWED_ATTRS = {"*": {"id", "class"}, "a": {"href", "title"}, "ol": {"start"}}


def _image(self, tokens, idx, options, env):
    alt = htmllib.escape(tokens[idx].content or "")
    return f'<span class="figure">[図{": " + alt if alt else ""}]</span>'


@lru_cache(maxsize=1)
def renderer() -> MarkdownIt:
    md = (
        MarkdownIt("commonmark")
        .enable("table")
        .use(front_matter_plugin)
        .use(dollarmath_plugin)
        .use(footnote_plugin)
    )
    md.add_render_rule("image", _image)
    return md


class Headings:
    """見出しに id を振り、目次を作るための記録（文書全体で通し番号）。"""

    def __init__(self) -> None:
        self.items: list[tuple[int, str, str]] = []  # (レベル, id, 文字)

    def next_id(self) -> str:
        return f"h{len(self.items) + 1}"


def render_markdown(md_text: str, headings: Headings | None = None) -> str:
    md = renderer()
    tokens = md.parse(md_text)
    if headings is not None:
        for i, t in enumerate(tokens):
            if t.type == "heading_open":
                hid = headings.next_id()
                t.attrSet("id", hid)
                inline = tokens[i + 1]
                text = "".join(c.content for c in inline.children or [] if c.type in ("text", "code_inline"))
                headings.items.append((int(t.tag[1]), hid, text.strip() or "（見出し）"))
    return sanitize(md.renderer.render(tokens, md.options, {}))


def sanitize(html: str) -> str:
    return nh3.clean(html, tags=ALLOWED_TAGS, attributes=ALLOWED_ATTRS, url_schemes={"http", "https", "mailto"})


def toc_html(headings: Headings, max_level: int = 3) -> str:
    items = [(lvl, hid, text) for lvl, hid, text in headings.items if lvl <= max_level]
    if len(items) < 2:
        return ""
    top = min(lvl for lvl, _, _ in items)
    lis = "\n".join(
        f'<li class="l{lvl - top}"><a href="#{hid}">{htmllib.escape(text)}</a></li>' for lvl, hid, text in items
    )
    return f'<nav class="toc" aria-label="目次"><h2>目次</h2><ul>\n{lis}\n</ul></nav>'


_CSS = """
:root { --bg:#fff; --surface:#f6f7f9; --text:#1f2328; --muted:#59636e; --border:#d8dee4; --accent:#3b6ea8;
  color-scheme: light; }
@media (prefers-color-scheme: dark) { :root:not([data-theme="light"]) { --bg:#1e2024; --surface:#26292e;
  --text:#e6e8eb; --muted:#9aa1a9; --border:#3a3f45; --accent:#7aa7d9; color-scheme: dark; } }
:root[data-theme="dark"] { --bg:#1e2024; --surface:#26292e; --text:#e6e8eb; --muted:#9aa1a9; --border:#3a3f45;
  --accent:#7aa7d9; color-scheme: dark; }
* { box-sizing: border-box; }
body { margin:0; background:var(--bg); color:var(--text); line-height:1.8; font-size:16px;
  font-family:"Yu Gothic UI","Meiryo",system-ui,-apple-system,"Segoe UI",sans-serif; }
main { max-width:var(--width,820px); margin:0 auto; padding:32px 20px 64px; }
a { color:var(--accent); }
h1,h2,h3,h4,h5,h6 { line-height:1.4; margin:1.4em 0 .5em; }
.doc-title { margin-top:0; font-size:1.8em; }
p { margin:0 0 .9em; }
blockquote { margin:0 0 .9em; padding:.2em 0 .2em 1em; border-left:3px solid var(--border); color:var(--muted); }
code { font-family:"Cascadia Mono",Consolas,monospace; font-size:.9em; background:var(--surface);
  padding:.1em .35em; border-radius:4px; }
pre { background:var(--surface); padding:12px 14px; border-radius:6px; overflow-x:auto; }
pre code { background:none; padding:0; }
table { border-collapse:collapse; margin:0 0 1em; display:block; overflow-x:auto; }
th,td { border:1px solid var(--border); padding:4px 10px; text-align:left; }
th { background:var(--surface); }
hr { border:none; border-top:1px solid var(--border); margin:1.5em 0; }
.figure, .math { color:var(--muted); }
.figures { margin:0 0 .9em; text-align:center; }
.figures img { max-width:100%; height:auto; background:#fff; border-radius:4px; }
.math.block { display:block; font-family:"Cambria Math",serif; padding:.4em 0; white-space:pre-wrap; }
.toc { background:var(--surface); border-radius:8px; padding:12px 20px; margin:0 0 2em; font-size:.95em; }
.toc h2 { margin:0 0 .4em; font-size:1em; }
.toc ul { list-style:none; margin:0; padding:0; }
.toc .l1 { padding-left:1.2em; } .toc .l2 { padding-left:2.4em; }
.theme { position:fixed; top:12px; right:12px; border:1px solid var(--border); background:var(--bg);
  color:var(--text); border-radius:6px; padding:4px 10px; cursor:pointer; }
.meta { color:var(--muted); font-size:.85em; margin-bottom:1.5em; }
/* 対訳 */
.pair { display:grid; grid-template-columns:minmax(0,1fr) minmax(0,1fr); gap:28px; padding:10px 0;
  border-bottom:1px solid var(--border); }
.pair.single { grid-template-columns:minmax(0,1fr); }
.pair > div > :last-child { margin-bottom:0; }
.pair .src { color:var(--muted); }
.cols { display:grid; grid-template-columns:minmax(0,1fr) minmax(0,1fr); gap:28px; color:var(--muted);
  font-size:.85em; border-bottom:1px solid var(--border); padding-bottom:4px; }
@media (max-width:760px) { .pair, .cols { grid-template-columns:minmax(0,1fr); gap:6px; } .cols { display:none; } }
@media print { .theme, .toc { display:none; } body { font-size:11pt; } }
"""

_SCRIPT = (
    "<script>document.querySelector('.theme').addEventListener('click',function(){"
    "var r=document.documentElement,d=r.dataset.theme||(matchMedia('(prefers-color-scheme: dark)').matches?'dark':'light');"
    "r.dataset.theme=d==='dark'?'light':'dark';});</script>"
)


def page(title: str, body: str, toc: str = "", wide: bool = False, meta: str = "") -> str:
    t = htmllib.escape(title)
    style = ' style="--width:1200px"' if wide else ""
    meta_html = f'<div class="meta">{htmllib.escape(meta)}</div>' if meta else ""
    return (
        "<!doctype html>\n<html lang=\"ja\">\n<head>\n<meta charset=\"utf-8\">\n"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n"
        f"<title>{t}</title>\n<style>{_CSS}</style>\n</head>\n<body>\n"
        "<button class=\"theme\" type=\"button\" aria-label=\"ライト／ダークの切り替え\">☀/🌙</button>\n"
        f"<main{style}>\n<h1 class=\"doc-title\">{t}</h1>\n{meta_html}{toc}\n{body}\n</main>\n{_SCRIPT}\n</body>\n</html>\n"
    )


def export_html(title: str, markdown: str, meta: str = "") -> str:
    """訳文の Markdown（export_markdown の結果）を1つの HTML にする。"""
    heads = Headings()
    body = render_markdown(markdown, heads)
    return page(title, body, toc_html(heads), meta=meta)
