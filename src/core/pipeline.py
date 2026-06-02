"""
パイプライン全体のオーケストレーション。

入出力:
    入力: PDF ファイルパス
    出力: <name>_ja.md, <name>_ja.pdf, <name>_figures/

ステージ:
    1. PDF Parse  (pdf_parser.extract_blocks)
    2. Figure Detect+Crop (figure_extractor.extract_all)
    3. Translate (translator.translate_texts)
    4. MD Build  (markdown_builder.build_markdown)
    5. PDF Render (pdf_renderer.render_pdf)
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import fitz  # type: ignore

from .pdf_parser import extract_blocks, extract_metadata, Block, PaperMeta
from .figure_extractor import (
    extract_all as crop_all_figures,
    extract_tables_and_code,
    CroppedFigure,
    CroppedRegion,
)
from .translator import DeepLTranslator, StubTranslator, ClaudeTranslator, GoogleFreeTranslator
from .markdown_builder import build_markdown, TranslatedBlock
from .pdf_renderer import render_pdf


ProgressCallback = Callable[[str, int, int], None]
# (stage_label, done, total)


@dataclass
class PipelineResult:
    md_path: Path
    pdf_path: Path
    figures_dir: Path
    figure_count: int
    blocks_translated: int


# ============================================================
# 補助
# ============================================================

def _stage(progress: ProgressCallback | None, label: str, done: int = 0, total: int = 1):
    if progress:
        progress(label, done, total)


# ============================================================
# パイプライン本体
# ============================================================

def translate_paper(
    pdf_path: Path,
    output_dir: Path,
    api_key: str | None,
    progress_callback: ProgressCallback | None = None,
    skip_pdf_render: bool = False,
    stub_translate: bool = False,
    translation_cache: Path | None = None,
    claude_api_key: str | None = None,
    use_google: bool = False,
) -> PipelineResult:
    """
    PDF論文を翻訳して MD + PDF + 図 を出力する。

    Returns:
        PipelineResult
    """
    pdf_path = Path(pdf_path)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    base_name = pdf_path.stem
    md_path = output_dir / f"{base_name}_ja.md"
    pdf_out_path = output_dir / f"{base_name}_ja.pdf"
    figures_dir_name = f"{base_name}_figures"
    figures_dir = output_dir / figures_dir_name

    doc = fitz.open(str(pdf_path))

    # ── ステージ1a: 図抽出 ──
    _stage(progress_callback, "図抽出中…")

    def fig_progress(i, total, label):
        _stage(progress_callback, f"図抽出: {label}", i, total)

    figures = crop_all_figures(doc, figures_dir, progress_callback=fig_progress)

    # ── ステージ1b: 表とコードを画像として抽出 ──
    _stage(progress_callback, "表・コード画像化中…")

    def reg_progress(i, total, label):
        _stage(progress_callback, f"領域抽出: {label}")

    regions = extract_tables_and_code(doc, figures_dir, progress_callback=reg_progress)

    # すべての画像化領域マップを構築（pdf_parser に渡してテキスト除外に使う）
    figure_regions: dict[int, list[tuple[float, float]]] = {}
    for f in figures:
        figure_regions.setdefault(f.ref.page_index, []).append(
            (f.top_pt, f.bottom_pt)
        )
    for r in regions:
        figure_regions.setdefault(r.page_index, []).append(
            (r.top_pt, r.bottom_pt)
        )

    # ── ステージ2: PDF解析（画像化領域のテキストを除外しつつ） ──
    _stage(progress_callback, "PDF解析中…")
    blocks = extract_blocks(doc, figure_regions=figure_regions)
    meta = extract_metadata(doc, blocks)
    doc.close()

    # ── ステージ3: 翻訳 ──
    if stub_translate:
        translator = StubTranslator(prefix="[JA] ")
    elif use_google:
        translator = GoogleFreeTranslator()
    elif claude_api_key:
        translator = ClaudeTranslator(api_key=claude_api_key)
    else:
        if not api_key:
            raise ValueError("DeepL APIキーが必要です（--api-key / --claude-key / --google / --stub）")
        translator = DeepLTranslator(api_key)

    # 翻訳対象テキストを収集
    # paragraph / heading / caption の text を翻訳。reference は英語のまま出力、table は画像。
    translatable_kinds = ("paragraph", "heading", "caption")
    translatable_blocks = [b for b in blocks if b.kind in translatable_kinds]
    texts_to_translate = [b.text for b in translatable_blocks]

    # 論文タイトルも翻訳
    title_en = meta.title
    if title_en:
        texts_to_translate.insert(0, title_en)

    _stage(progress_callback, f"翻訳開始 ({len(texts_to_translate)}件)", 0, len(texts_to_translate))

    # ── キャッシュ確認 ──
    cache_path = Path(translation_cache) if translation_cache else None
    if cache_path and cache_path.exists() and not stub_translate:
        try:
            with open(cache_path, encoding="utf-8") as f:
                cached = json.load(f)
            if cached.get("source_texts") == texts_to_translate:
                _stage(progress_callback, "翻訳: キャッシュから読み込み")
                translated_all = cached["translated_texts"]
            else:
                _stage(progress_callback, "翻訳: キャッシュ不一致 → DeepL 再翻訳")
                cache_path = cache_path  # 上書き保存
                cached = None
                def tr_progress(done, total, label):
                    _stage(progress_callback, f"翻訳: {label}", done, total)
                translated_all = translator.translate_texts(texts_to_translate, progress_callback=tr_progress)
                with open(cache_path, "w", encoding="utf-8") as f:
                    json.dump({"source_texts": texts_to_translate, "translated_texts": translated_all}, f, ensure_ascii=False, indent=2)
        except Exception as e:
            _stage(progress_callback, f"翻訳: キャッシュ読み込み失敗 ({e}) → DeepL")
            def tr_progress(done, total, label):
                _stage(progress_callback, f"翻訳: {label}", done, total)
            translated_all = translator.translate_texts(texts_to_translate, progress_callback=tr_progress)
    else:
        def tr_progress(done, total, label):
            _stage(progress_callback, f"翻訳: {label}", done, total)
        translated_all = translator.translate_texts(texts_to_translate, progress_callback=tr_progress)
        # キャッシュ保存（DeepL 実翻訳のみ、stub 不可）
        if cache_path and not stub_translate:
            with open(cache_path, "w", encoding="utf-8") as f:
                json.dump({"source_texts": texts_to_translate, "translated_texts": translated_all}, f, ensure_ascii=False, indent=2)

    # タイトル翻訳を分離
    if title_en:
        title_ja = translated_all[0]
        translated_block_texts = translated_all[1:]
    else:
        title_ja = ""
        translated_block_texts = translated_all

    # 翻訳済みテキストを元ブロックにマッピング
    translation_map = dict(zip(
        (id(b) for b in translatable_blocks),
        translated_block_texts,
    ))

    # 全ブロックを TranslatedBlock として保持（tableなど翻訳しないブロックは原文text）
    translated_blocks: list[TranslatedBlock] = [
        TranslatedBlock(
            original=b,
            translated_text=translation_map.get(id(b), b.text),
        )
        for b in blocks
    ]

    # キャプション日本語訳マップ作成（図番号 → 翻訳済みキャプション）
    figure_captions_ja: dict[int, str] = {}
    for tb in translated_blocks:
        if tb.original.kind == "caption":
            m = re.match(r"^\s*(?:Fig\.?|Figure)\s+(\d+)", tb.original.text, re.IGNORECASE)
            if m:
                fig_num = int(m.group(1))
                figure_captions_ja[fig_num] = tb.translated_text

    # ── ステージ4: MD生成 ──
    _stage(progress_callback, "Markdown生成中…")
    build_markdown(
        translated_blocks=translated_blocks,
        figures=figures,
        figure_captions_ja=figure_captions_ja,
        meta=meta,
        title_ja=title_ja or meta.title,
        output_md_path=md_path,
        pdf_source_path=pdf_path,
        figures_dir_name=figures_dir_name,
        regions=regions,
    )

    # ── ステージ5: PDF生成 ──
    if not skip_pdf_render:
        _stage(progress_callback, "PDF組版中…")
        try:
            render_pdf(
                md_path=md_path,
                output_pdf_path=pdf_out_path,
                meta=meta,
                title_ja=title_ja or meta.title,
            )
        except FileNotFoundError as e:
            # pandoc/wkhtmltopdf がない場合はMDのみで完了
            _stage(progress_callback, f"PDF生成スキップ: {e}")
            pdf_out_path = None  # type: ignore

    _stage(progress_callback, "完了", 1, 1)

    return PipelineResult(
        md_path=md_path,
        pdf_path=pdf_out_path if pdf_out_path else md_path,
        figures_dir=figures_dir,
        figure_count=len(figures),
        blocks_translated=len(translated_blocks),
    )


# ============================================================
# CLI エントリポイント
# ============================================================

def _cli_progress(label: str, done: int, total: int):
    if total > 0:
        pct = done * 100 // total if total else 0
        print(f"[{pct:3d}%] {label}")
    else:
        print(f"     {label}")


def main():
    import argparse
    import os
    import sys
    sys.stdout.reconfigure(encoding='utf-8')

    parser = argparse.ArgumentParser(description="英語論文PDFを日本語に翻訳")
    parser.add_argument("pdf", type=Path, help="入力PDFファイル")
    parser.add_argument("output_dir", type=Path, help="出力ディレクトリ")
    parser.add_argument("--api-key", type=str, default=None, help="DeepL APIキー（未指定なら環境変数 DEEPL_API_KEY を使用）")
    parser.add_argument("--no-pdf", action="store_true", help="PDF生成をスキップ（MDのみ）")
    parser.add_argument("--stub", action="store_true", help="DeepLを呼ばずスタブ翻訳でパイプライン構造を検証")
    parser.add_argument("--claude-key", type=str, default=None,
                        help="Anthropic API キー（DeepL代替）。未指定なら環境変数 ANTHROPIC_API_KEY を使用")
    parser.add_argument("--google", action="store_true",
                        help="Google翻訳を使用（無料・APIキー不要）")
    parser.add_argument("--cache", type=Path, default=None,
                        help="翻訳キャッシュJSONファイル。初回: DeepL翻訳結果を保存。次回以降: 同じ入力なら再利用。")
    args = parser.parse_args()

    api_key = args.api_key or os.environ.get("DEEPL_API_KEY")
    claude_key = args.claude_key or os.environ.get("ANTHROPIC_API_KEY")
    if not api_key and not claude_key and not args.stub and not args.google:
        print("エラー: APIキーが必要です（--api-key / --claude-key / --google または --stub）",
              file=sys.stderr)
        sys.exit(1)

    result = translate_paper(
        pdf_path=args.pdf,
        output_dir=args.output_dir,
        api_key=api_key,
        progress_callback=_cli_progress,
        skip_pdf_render=args.no_pdf,
        stub_translate=args.stub,
        translation_cache=args.cache,
        claude_api_key=claude_key,
        use_google=args.google,
    )

    print(f"\n=== 完了 ===")
    print(f"  Markdown: {result.md_path}")
    if not args.no_pdf:
        print(f"  PDF:      {result.pdf_path}")
    print(f"  図:       {result.figures_dir} ({result.figure_count}枚)")
    print(f"  翻訳済みブロック数: {result.blocks_translated}")


if __name__ == "__main__":
    main()
