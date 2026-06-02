"""
翻訳済みブロック + 図参照を結合して Markdown ファイルを生成。
"""
from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass
from pathlib import Path

from .pdf_parser import Block, PaperMeta
from .figure_extractor import CroppedFigure, CroppedRegion
from .section_detector import format_bilingual_heading


@dataclass
class TranslatedBlock:
    """翻訳済みブロック"""
    original: Block
    translated_text: str


def _clean_text(text: str) -> str:
    """テキスト整形: 連続スペース・改行を整える"""
    t = text.strip()
    # 連続スペースを1個に
    t = re.sub(r"[ \t]+", " ", t)
    # ハイフン改行 ("calibra-\ntion") を結合
    t = re.sub(r"(\w)-\n(\w)", r"\1\2", t)
    # 単一改行 → スペース（狭いカラムでの折り返し行を繋げる）
    # ただし "- " で終わる行（ハイフン連結済み）はそのまま
    t = re.sub(r"(?<!-)\n(?!\n)", " ", t)
    # 複数連続スペースを1個に（上記置換後の後処理）
    t = re.sub(r" {2,}", " ", t)
    # 連続空行を1つにまとめる
    t = re.sub(r"\n{2,}", "\n\n", t)
    return t


def _strip_figure_prefix(text: str) -> str:
    """翻訳されたキャプションから '図N' '図 N' 'Fig. N' などの先頭を削る"""
    return re.sub(
        r"^\s*(?:図\s*\d+|Fig\.?\s*\d+|Figure\s+\d+|表\s*\d+|Table\s+\d+)[\.:、。]?\s*",
        "",
        text,
    )


def _figure_md(fig: CroppedFigure, figures_dir_name: str, caption_ja: str = "") -> str:
    """図参照のMD断片を生成（pandoc の implicit_figures による重複キャプション防止のためalt空）"""
    rel_path = f"{figures_dir_name}/{fig.file_path.name}"
    caption_body = _strip_figure_prefix(caption_ja).strip()
    caption = f"**図{fig.ref.number}** {caption_body}" if caption_body else f"**図{fig.ref.number}**"
    return f"![]({rel_path})\n\n{caption}\n"


def _normalize_table_rows(data: list[list[str]]) -> list[list[str]]:
    """
    PDFから抽出した表行は、実際の表行が複数の論理行に折りたたまれている
    ことが多い（ヘッダー4列なのにデータ行が12列）。
    中央値の列数を「真の列数」とみなして、長い行を分割し、短い行は埋める。
    """
    if not data:
        return []

    # まず末尾の空セルを削る
    cleaned = []
    for row in data:
        trimmed = list(row)
        while trimmed and not (trimmed[-1] or "").strip():
            trimmed.pop()
        if trimmed:
            cleaned.append(trimmed)
    if not cleaned:
        return []

    # 列数の決定:
    # ヘッダー行 (cleaned[0]) が中央値の60%未満なら、ヘッダーが「真の列数」
    # （階層ヘッダーで本体行に複数の論理行が結合されているパターン）
    lengths = sorted(len(r) for r in cleaned)
    median_cols = lengths[len(lengths) // 2]
    header_cols = len(cleaned[0])
    if header_cols >= 2 and header_cols < median_cols * 0.6:
        median_cols = header_cols
    if median_cols < 2:
        return []

    # 長い行は median_cols 単位で分割、短い行はパディング
    result: list[list[str]] = []
    for row in cleaned:
        if len(row) > median_cols * 1.4:
            # 長すぎる → 分割
            for i in range(0, len(row), median_cols):
                chunk = row[i:i + median_cols]
                if any((c or "").strip() for c in chunk):
                    chunk = chunk + [""] * (median_cols - len(chunk))
                    result.append(chunk)
        else:
            # パディング or トリム
            row = row[:median_cols] + [""] * (median_cols - len(row))
            result.append(row)

    return result


def _table_to_md(data: list[list[str]]) -> str:
    """2D配列からMarkdownテーブル文字列を生成"""
    normalized_rows = _normalize_table_rows(data)
    if not normalized_rows:
        return ""
    cols = len(normalized_rows[0])
    if cols < 2:
        return ""
    # セル内のパイプ・改行をエスケープ
    cleaned = [
        [(cell or "").replace("|", "\\|").replace("\n", " ").strip() for cell in row]
        for row in normalized_rows
    ]
    header = cleaned[0]
    body = cleaned[1:]
    md_lines = []
    md_lines.append("| " + " | ".join(header) + " |")
    md_lines.append("|" + "|".join(["---"] * cols) + "|")
    for row in body:
        md_lines.append("| " + " | ".join(row) + " |")
    return "\n".join(md_lines)


def build_markdown(
    translated_blocks: list[TranslatedBlock],
    figures: list[CroppedFigure],
    figure_captions_ja: dict[int, str],
    meta: PaperMeta,
    title_ja: str,
    output_md_path: Path,
    pdf_source_path: Path,
    figures_dir_name: str,
    regions: list[CroppedRegion] | None = None,
) -> Path:
    """
    翻訳済みブロックと図参照を結合してMDファイルを生成。

    Parameters:
        translated_blocks: 翻訳済みブロックのリスト
        figures: 抽出済み図リスト
        figure_captions_ja: {図番号: 日本語キャプション}
        meta: 論文メタデータ
        title_ja: 日本語タイトル
        output_md_path: 出力先MD
        pdf_source_path: 元PDFパス
        figures_dir_name: 図フォルダ名（相対参照用）
    """
    lines: list[str] = []
    _ref_counter = [0]  # 参考文献フォールバック連番カウンタ（リストでクロージャ共有）

    # ── ヘッダー（タイトル + メタ） ──
    lines.append(f"# {title_ja}")
    lines.append("")
    if meta.title and meta.title.lower() != title_ja.lower():
        lines.append(f"*{meta.title}*")
        lines.append("")
    if meta.authors:
        lines.append(f"**著者：** {' · '.join(meta.authors)}")
    if meta.journal or meta.year:
        bits = []
        if meta.journal:
            bits.append(f"**掲載誌：** {meta.journal}")
        if meta.year:
            bits.append(f"({meta.year})")
        lines.append(" ".join(bits))
    if meta.doi:
        lines.append(f"**DOI：** {meta.doi}")
    lines.append("")
    lines.append("---")
    lines.append("")

    # 図を「キャプションが現れた直後に挿入する」ためのインデックス
    fig_by_caption_page: dict[int, list[CroppedFigure]] = {}
    for f in figures:
        fig_by_caption_page.setdefault(f.ref.page_index, []).append(f)
    inserted_fig_numbers: set[int] = set()

    # 領域（表・コード）を (page, col, y) 順に並べてブロックと合流
    # 領域は col=0 として扱い、左カラムテキストと同じ順序ゾーンに挿入する
    region_items = []
    for r in regions or []:
        region_items.append({
            "sort": (r.page_index, 0, r.top_pt),
            "kind": "region",
            "data": r,
        })

    block_items = []
    for tb in translated_blocks:
        block_items.append({
            # col フィールドを使って2段組の読み順を保持（左カラム全体→右カラム全体）
            "sort": (tb.original.page, tb.original.col, tb.original.bbox[1]),
            "kind": "block",
            "data": tb,
        })

    # 統合してソート
    merged = sorted(region_items + block_items, key=lambda x: x["sort"])

    # ── 走査 ──
    for item in merged:
        if item["kind"] == "region":
            r: CroppedRegion = item["data"]
            rel_path = f"{figures_dir_name}/{r.file_path.name}"
            if r.kind == "table":
                lines.append("")
                lines.append(f"![]({rel_path})")
                lines.append("")
                lines.append(f"**表{r.number}**")
                lines.append("")
            elif r.kind == "code":
                lines.append("")
                lines.append(f"![]({rel_path})")
                lines.append("")
            continue

        # blockの場合
        tb: TranslatedBlock = item["data"]
        b = tb.original
        text = _clean_text(tb.translated_text or b.text)
        if not text:
            continue

        if b.kind == "heading":
            heading_line = format_bilingual_heading(
                en_text=b.text,
                ja_text=text,
                level=b.level if b.level >= 1 else 2,
                section_number=b.section_number,
            )
            lines.append("")
            lines.append(heading_line)
            lines.append("")

        elif b.kind == "caption":
            # 図キャプション
            m_fig = re.match(r"^\s*(?:Fig\.?|Figure)\s+(\d+)", b.text, re.IGNORECASE)
            m_tbl = re.match(r"^\s*Table\s+(\d+)", b.text, re.IGNORECASE)
            if m_fig:
                fig_num = int(m_fig.group(1))
                fig = next(
                    (f for f in figures if f.ref.number == fig_num),
                    None
                )
                if fig and fig_num not in inserted_fig_numbers:
                    lines.append("")
                    lines.append(_figure_md(fig, figures_dir_name, text))
                    lines.append("")
                    inserted_fig_numbers.add(fig_num)
                # 既に挿入済みのfig captionは重複出力しない（無視）
            elif m_tbl:
                # 表は画像化済みなのでキャプション原文は出力しない
                # （画像内にすでに表れているため重複防止）
                pass
            else:
                # その他のキャプション
                lines.append("")
                lines.append(f"**{text}**")
                lines.append("")

        elif b.kind == "table":
            # 表データを Markdown テーブルとして出力
            data = b.table_data or []
            if data:
                md_table = _table_to_md(data)
                if md_table:
                    lines.append("")
                    lines.append(md_table)
                    lines.append("")

        elif b.kind == "reference":
            # 番号付きリスト形式で出力
            # 既に "N. Author..." 形式ならそのまま、そうでなければカウンタで番号付け
            m_num = re.match(r'^(\d+)\.\s+', text)
            if m_num:
                ref_n = m_num.group(1)
                ref_body = text[m_num.end():]
                lines.append(f'<a id="ref{ref_n}"></a>**{ref_n}.** {ref_body}')
            else:
                # フォールバック: 連番で出力
                _ref_counter[0] += 1
                n = _ref_counter[0]
                lines.append(f'<a id="ref{n}"></a>**{n}.** {text}')

        else:  # paragraph
            lines.append("")
            lines.append(text)
            lines.append("")

    # ── 未挿入の図を末尾にまとめて追加 ──
    leftover_figs = [f for f in figures if f.ref.number not in inserted_fig_numbers]
    if leftover_figs:
        lines.append("")
        lines.append("## 図一覧")
        lines.append("")
        for fig in sorted(leftover_figs, key=lambda f: f.ref.number):
            caption_ja = figure_captions_ja.get(fig.ref.number, "")
            lines.append(_figure_md(fig, figures_dir_name, caption_ja))
            lines.append("")

    # ── フッター ──
    lines.append("")
    lines.append("---")
    lines.append("")
    today = dt.date.today().isoformat()
    lines.append(f"*原文ファイル: `{pdf_source_path.name}`* **翻訳日:** {today}")
    lines.append("")

    # 連続空行を1つにまとめる
    content = "\n".join(lines)
    content = re.sub(r"\n{3,}", "\n\n", content)

    output_md_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_md_path, "w", encoding="utf-8") as f:
        f.write(content)

    return output_md_path
