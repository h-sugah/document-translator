"""コマンドラインでの翻訳（開発・確認用）。

使い方（backend フォルダーで）:
    .venv\\Scripts\\python.exe -m app.cli translate 文書.md [--out 出力.md] [--form auto|plain|polite|none]
                                                      [--context "..."] [--term "dashboard=管理画面" ...] [--fake]
"""
from __future__ import annotations

import argparse
import asyncio
import sys
import uuid
from pathlib import Path

from app.config import load_settings
from app.exporters.markdown import export_markdown
from app.parsers import ParseError, parse_file
from app.translation.document import Progress, translate_document
from app.translation.engines.base import EngineError, GlossaryEntry
from app.translation.engines.fake import FakeEngine
from app.translation.engines.factory import make_engine
from app.translation.translator import TranslationOptions


async def _translate(args: argparse.Namespace) -> int:
    settings = load_settings()
    src = Path(args.file)
    try:
        doc = parse_file(src, str(uuid.uuid4()), src.name)
    except ParseError as e:
        print(f"読み込めませんでした: {e.message}", file=sys.stderr)
        return 1

    engine = FakeEngine() if args.fake else make_engine(settings)
    info = await engine.info()
    if info.state == "unavailable":
        print(info.message, file=sys.stderr)
        return 1
    n = sum(1 for _, b in doc.iter_blocks() if b.translatable)
    print(f"{doc.title}: {doc.block_count} ブロック（翻訳するもの {n}）／モデル {info.model}（{info.state}）")

    glossary = []
    for t in args.term or []:
        if "=" in t:
            s, g = t.split("=", 1)
            glossary.append(GlossaryEntry(source=s.strip(), target=g.strip()))
    opts = TranslationOptions(
        form=args.form or settings.translation.default_form,
        context=args.context,
        glossary=glossary,
        history_pairs=settings.translation.history_pairs,
        ascii_spacing=settings.translation.ascii_spacing,
    )

    def progress(p: Progress) -> None:
        r = p.result
        flags = sorted({x for pr in r.pieces for x in pr.reasons})
        print(
            f"  [{p.done}/{p.total}] {len(r.pieces)} かたまり・{r.duration:.1f} 秒・リクエスト {r.requests} 回"
            + (f"・要確認 {flags}" if flags else "")
        )

    try:
        result = await translate_document(
            doc, engine, opts, settings.translation.chunk_tokens, on_progress=progress
        )
    except EngineError as e:
        print(f"翻訳を中断しました: {e.message}", file=sys.stderr)
        return 1
    finally:
        await engine.aclose()

    out = Path(args.out) if args.out else src.with_name(f"{src.stem}_ja.md")
    out.write_text(export_markdown(doc, result.blocks), encoding="utf-8")
    review = [b for b in result.blocks.values() if b.status != "done"]
    tps = result.completion_tokens / result.duration if result.duration and result.completion_tokens else 0
    print(
        f"完了: {result.duration:.1f} 秒／チャンク {result.chunks}／リクエスト {result.requests}"
        + (f"／{tps:.1f} tok/s" if tps else "")
        + f"／文体 {result.form or '指定なし'}"
    )
    for b in review:
        print(f"  要確認 {b.block_id}: {', '.join(b.reasons)}")
    print(f"出力: {out}")
    return 0


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    ap = argparse.ArgumentParser(prog="python -m app.cli")
    sub = ap.add_subparsers(dest="cmd", required=True)
    t = sub.add_parser("translate", help="文書を翻訳して Markdown で保存する")
    t.add_argument("file")
    t.add_argument("--out")
    t.add_argument("--form", choices=["auto", "plain", "polite", "none"])
    t.add_argument("--context")
    t.add_argument("--term", action="append", help="用語（原語=訳語）。何度でも指定できる")
    t.add_argument("--fake", action="store_true", help="LM Studio／MLX の代わりにテスト用エンジンを使う")
    args = ap.parse_args()
    sys.exit(asyncio.run(_translate(args)))


if __name__ == "__main__":
    main()
