"""
PDFテキストを構造化抽出するモジュール。

戦略:
1. pymupdfの page.get_text("dict") でフォント情報付きでブロック取得
2. ページヘッダー・フッターを除外
3. 各ブロックを以下のいずれかに分類:
   - heading (見出し): 番号付き or フォントサイズ大 or 太字短行
   - caption (図表キャプション): "Fig./Figure" or "Table" で始まる
   - paragraph (本文)
   - reference (参考文献エントリ)
4. 段落単位で結合（同じx位置・連続行）

出力: list[Block] (ドキュメント順)
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

import fitz  # type: ignore


BlockKind = Literal["heading", "paragraph", "caption", "reference", "list_item", "table"]


@dataclass
class Block:
    kind: BlockKind
    text: str
    page: int                     # 0-indexed
    font_size: float = 0.0
    bbox: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)
    level: int = 0                # heading のレベル (1=h1, 2=h2, ...)
    section_number: str = ""      # "1", "2.1", "A.1" など
    table_data: list[list[str]] | None = None  # tableブロックの場合のセル配列
    col: int = 0                  # カラム番号 (0=左/全幅, 1=右列)


# ============================================================
# 正規表現パターン
# ============================================================

# 見出し番号: "1." "2.3" "A.1" "1.2.3" など
NUMBERED_HEADING_RE = re.compile(
    r"^\s*(?P<num>(?:[A-Z]\.?\d*|\d+)(?:\.\d+)*\.?)\s+(?P<title>[A-Z].{2,80})\s*$"
)

# キャプション (図表): figure_extractor と同じ厳しいパターン
# "Fig. 1 X" / "Fig 1: X" / "Figure 1: X" のみ。本文中の "Figure 1 shows..." は除外
CAPTION_RE = re.compile(
    r"^\s*(?:"
    r"Fig\.?\s+\d+\s*(?:[\.:]\s*|\s+[A-Z(])"            # "Fig. 1 X" / "Fig 1: X" / "Fig 1 (A)..."
    r"|"
    r"Figure\s+\d+\s*(?:[\.:]\s*|\s+[A-Z(])"             # "Figure 1: X" / "FIGURE 1 Title" / "Figure 3 (A)..."
    r"|"
    r"Table\s+\d+\s*(?:[\.:]\s*|\s+[A-Z(])"
    r")",
    re.IGNORECASE
)

# 参考文献エントリ: "Smith, J. (2020)..." "Smith J, Doe K (2020)..."
REFERENCE_RE = re.compile(
    r"^\s*([A-Z][a-zé-]+(?:,?\s+(?:[A-Z]\.?\s*)+)+(?:,\s*[A-Z][a-zé-]+(?:,?\s+(?:[A-Z]\.?\s*)+)+)*)"
    r"\s*[,\.]?\s*\(?\d{4}\)?",
)

# 参考文献開始パターン: "Author, F." / "Author, F. M." / "Author A," など
# 行頭で「大文字始まりの姓 + カンマ + イニシャル」
REF_ENTRY_START_RE = re.compile(
    r"(?<![A-Za-z])([A-Z][a-zé\-']+(?:,?\s+[A-Z]\.?){1,4}(?:,\s+(?:&\s+)?[A-Z][a-zé\-']+(?:,?\s+[A-Z]\.?){1,4})*)\s*[,\.]?\s*\(?\d{4}[a-z]?\)?\."
)

# ヘッダー/フッター除外用キーワード
HEADER_FOOTER_KEYWORDS = [
    r"\bdoi:\s*\d+\.\d+",
    r"^\s*\d{1,3}\s*$",              # ページ番号のみ（1〜3桁）
    r"Behav\s+Res",
    r"Behavior\s+Research\s+Methods",
    r"Published\s+online",
    r"Springerlink\.com",
    r"©\s+The\s+Author",
    r"^\s*\([cC]\)\s+\d{4}",         # コピーライト年
]

# 連絡先・所属の正規表現（本文から除外）
CONTACT_INFO_RE = re.compile(
    r"^\s*("
    r"[\w\.\-]+@[\w\.\-]+\.[a-zA-Z]+"             # メールアドレス
    r"|"
    r"^\d+\s+[A-Z][a-zA-Z\s,]+(?:Department|University|Institute|Laboratory)"  # 所属
    r")",
    re.MULTILINE
)


# ============================================================
# ヘルパー
# ============================================================

def _detect_column_boundary(text_blocks: list[dict], page_width: float) -> float | None:
    """
    テキストブロックのx0分布から2段組の境界x座標を推定。
    複数回出現するx0クラスターのみ考慮し、孤立したブロック（ページ番号等）を除外。
    Returns:
        境界x座標。1段組または検出失敗時は None。
    """
    from collections import Counter

    # x0を10pt単位でグループ化してカウント
    x0_rounded = [
        round(b.get("bbox", [0, 0, 0, 0])[0] / 10) * 10
        for b in text_blocks
    ]
    counts = Counter(x0_rounded)

    # 2回以上出現するx0のみ残す（孤立ブロックを除外）
    frequent_x0s = sorted(x0 for x0, cnt in counts.items() if cnt >= 2)
    if len(frequent_x0s) < 2:
        frequent_x0s = sorted(counts.keys())  # フォールバック: 全x0を使う
    if len(frequent_x0s) < 2:
        return None

    # 最大ギャップを探す
    gaps = [
        (frequent_x0s[i + 1] - frequent_x0s[i],
         (frequent_x0s[i] + frequent_x0s[i + 1]) / 2.0)
        for i in range(len(frequent_x0s) - 1)
    ]
    max_gap_size, boundary = max(gaps)

    # ギャップが100pt以上 かつ境界が15-85%の範囲にあれば2段組
    if max_gap_size >= 100 and 0.15 * page_width < boundary < 0.85 * page_width:
        return boundary
    return None


def _sort_column_aware(blocks_raw: list[dict], page_width: float) -> list[dict]:
    """
    2段組レイアウトを考慮したブロック並び替え。
    - カラム境界を自動検出して (カラム番号, y) でソート
      → 左カラム全体を先に、右カラム全体を後にする
    - 1段組の場合: y順のみ
    """
    text_blocks = [b for b in blocks_raw if b.get("type", 0) == 0]
    if not text_blocks:
        return sorted(blocks_raw, key=lambda b: b.get("bbox", [0, 0, 0, 0])[1])

    # ヘッダー/フッター領域（上下5%）を除いたブロックでカラム検出
    all_ys = [b.get("bbox", [0, 0, 0, 0])[3] for b in text_blocks]
    page_h_approx = max(all_ys) if all_ys else 1.0
    main_blocks = [
        b for b in text_blocks
        if b.get("bbox", [0, 0, 0, 0])[1] > page_h_approx * 0.05
        and b.get("bbox", [0, 0, 0, 0])[3] < page_h_approx * 0.97
    ]

    boundary = _detect_column_boundary(main_blocks or text_blocks, page_width)

    if boundary is None:
        # 1段組: y順
        return sorted(blocks_raw, key=lambda b: b.get("bbox", [0, 0, 0, 0])[1])

    def col_key(b: dict) -> tuple[int, float]:
        bbox = b.get("bbox", [0, 0, 0, 0])
        x0, y0 = bbox[0], bbox[1]
        col = 0 if x0 < boundary else 1
        return (col, y0)

    return sorted(blocks_raw, key=col_key)


def _is_rotated_watermark(text: str) -> bool:
    """
    縦書き著作権表示など、文字が1つずつスペース区切りになったテキストを検出。
    例: 'ª 2 0 2 4 B Y E A M E R I C A N ...'
    """
    t = text.strip()
    if len(t) < 20:
        return False
    # 文字列の半分以上が "X " パターン（1文字+スペース）なら縦書き候補
    spaced = sum(1 for i in range(0, len(t) - 1, 2) if t[i] != ' ' and (i + 1 >= len(t) or t[i + 1] == ' '))
    ratio = spaced / max(1, len(t) // 2)
    return ratio > 0.6


def is_header_or_footer(text: str, y0: float, page_height: float) -> bool:
    """ページヘッダー・フッターらしいか判定"""
    t = text.strip()
    if not t:
        return True
    # 上下5%
    if y0 < page_height * 0.05 or y0 > page_height * 0.95:
        return True
    # 極端に短い（10文字未満）かつ英数字主体の単独行は除外
    if len(t) < 10 and not re.search(r"[一-龯ぁ-んァ-ンA-Z]{3,}", t):
        return True
    for pat in HEADER_FOOTER_KEYWORDS:
        if re.search(pat, t):
            return True
    # メールアドレスのみのブロック
    if CONTACT_INFO_RE.match(t):
        return True
    return False


def get_block_font_info(block: dict) -> tuple[float, bool, str]:
    """blockのspanからフォントサイズ・太字判定・テキストを取得"""
    sizes = []
    is_bold = False
    parts = []
    for line in block.get("lines", []):
        for span in line.get("spans", []):
            sizes.append(span.get("size", 0.0))
            font_name = span.get("font", "").lower()
            if "bold" in font_name or "black" in font_name:
                is_bold = True
            parts.append(span.get("text", ""))
        parts.append("\n")
    text = "".join(parts).strip()
    avg_size = sum(sizes) / len(sizes) if sizes else 0.0
    return avg_size, is_bold, text


# ============================================================
# 見出し判定
# ============================================================

def classify_block(
    text: str,
    font_size: float,
    is_bold: bool,
    body_font_size: float,
    bbox: tuple[float, float, float, float],
) -> tuple[BlockKind, int, str]:
    """
    ブロックを分類して (kind, level, section_number) を返す
    """
    t = text.strip()
    if not t:
        return "paragraph", 0, ""

    # キャプション
    if CAPTION_RE.match(t):
        return "caption", 0, ""

    # 番号付き見出し ("1. Introduction" など)
    m = NUMBERED_HEADING_RE.match(t)
    if m:
        num = m.group("num").rstrip(".")
        # レベル: ドットの数 + 1
        level = num.count(".") + 1
        # 短くて1行ならヘディング扱い
        if len(t) < 100 and "\n" not in t:
            return "heading", level, num

    # フォントサイズで見出し判定 (本文より明らかに大きい)
    # 図のパネルラベル ("A", "B", "C") を除外: 3文字以上必須
    if font_size >= body_font_size * 1.15 and 4 <= len(t) < 100 and "\n" not in t:
        if is_bold or t[0].isupper():
            return "heading", 2, ""

    # 太字短文 → 小見出し（4文字以上）
    if is_bold and 4 <= len(t) < 80 and "\n" not in t and font_size <= body_font_size * 1.1:
        if not t.endswith((".", ",", ";")):
            return "heading", 3, ""

    return "paragraph", 0, ""


# ============================================================
# メイン抽出
# ============================================================

def extract_blocks(
    doc: fitz.Document,
    figure_regions: dict[int, list[tuple[float, float]]] | None = None,
) -> list[Block]:
    """
    PDFから構造化ブロックを抽出。
    figure_regions: {page_idx: [(top_y_pt, bottom_y_pt), ...]}
                    指定された範囲のブロックは図内ラベルとして除外される。
    """
    figure_regions = figure_regions or {}

    def is_in_figure_region(page_idx: int, bbox: tuple) -> bool:
        regions = figure_regions.get(page_idx, [])
        # ブロック中心 y がいずれかの図領域内にあるか
        block_top = bbox[1]
        block_bottom = bbox[3]
        for top, bottom in regions:
            # ブロックが図領域内に完全に or 大部分含まれる
            if block_top >= top - 2 and block_bottom <= bottom + 2:
                return True
            # ブロックの50%以上が図領域内にある
            overlap = max(0, min(block_bottom, bottom) - max(block_top, top))
            block_h = max(1, block_bottom - block_top)
            if overlap / block_h > 0.5:
                return True
        return False

    # まず本文フォントサイズ(中央値)を推定
    all_sizes: list[float] = []
    page_data: list[tuple[int, float, float, list[dict]]] = []
    for pg_idx in range(len(doc)):
        page = doc[pg_idx]
        page_h = page.rect.height
        page_w = page.rect.width
        tdict = page.get_text("dict")
        blocks_raw = tdict.get("blocks", [])
        page_data.append((pg_idx, page_h, page_w, blocks_raw))
        for blk in blocks_raw:
            if blk.get("type", 0) != 0:
                continue
            for line in blk.get("lines", []):
                for span in line.get("spans", []):
                    all_sizes.append(span.get("size", 0.0))
    if not all_sizes:
        return []
    all_sizes.sort()
    body_font_size = all_sizes[len(all_sizes) // 2]  # 中央値

    # ブロック分類
    result: list[Block] = []
    in_references = False

    for pg_idx, page_h, page_w, blocks_raw in page_data:
        # カラムを考慮した並び替え（2段組対応）
        sorted_blocks = _sort_column_aware(blocks_raw, page_w)

        # このページのカラム境界を取得（col フィールドに保存するため）
        text_blocks_raw = [b for b in blocks_raw if b.get("type", 0) == 0]
        col_boundary = _detect_column_boundary(text_blocks_raw, page_w)

        for blk in sorted_blocks:
            if blk.get("type", 0) != 0:
                continue
            bbox = tuple(blk.get("bbox", (0, 0, 0, 0)))
            font_size, is_bold, text = get_block_font_info(blk)
            if not text:
                continue
            if is_header_or_footer(text, bbox[1], page_h):
                continue
            # 縦書き著作権ウォーターマーク除外
            if _is_rotated_watermark(text):
                continue

            # 図内のラベル・軸ラベル・凡例などを除外
            if is_in_figure_region(pg_idx, bbox):
                continue

            # カラム番号を決定
            if col_boundary is not None:
                blk_col = 0 if bbox[0] < col_boundary else 1
            else:
                blk_col = 0

            kind, level, section_num = classify_block(
                text, font_size, is_bold, body_font_size, bbox
            )

            # 参考文献セクション検出
            t_clean = text.strip()
            # スペース区切り "R E F E R E N C E S" も正規化して検出
            t_nospace = re.sub(r"\s+", "", t_clean).upper()
            is_references_heading = (
                kind == "heading"
                and (
                    re.match(r"^(References|Bibliography|参考文献)\s*$", t_clean, re.IGNORECASE)
                    or t_nospace in ("REFERENCES", "BIBLIOGRAPHY")
                )
            )
            if is_references_heading:
                in_references = True
                # スペース区切りを正規化して出力
                display_text = "References" if t_nospace == "REFERENCES" else ("Bibliography" if t_nospace == "BIBLIOGRAPHY" else t_clean)
                result.append(Block(
                    kind="heading",
                    text=display_text,
                    page=pg_idx,
                    font_size=font_size,
                    bbox=bbox,
                    level=1,
                    section_number="",
                    col=blk_col,
                ))
                continue

            if in_references and kind in ("paragraph", "heading"):
                # 参考文献セクション内は見出し誤検出（"5. Kirkfeldt RE..."等）も含めて reference に
                kind = "reference"

            result.append(Block(
                kind=kind,
                text=text,
                page=pg_idx,
                font_size=font_size,
                bbox=bbox,
                level=level,
                section_number=section_num,
                col=blk_col,
            ))

    # 表は figure_extractor.extract_tables_and_code() で画像化するため、
    # ここでは MD テーブル化しない（無効化）

    # 参考文献ブロックを統合・再分割
    result = merge_references(result)

    # 隣接する paragraph ブロックを段落単位に統合（翻訳品質向上）
    result = merge_paragraph_blocks(result)

    return result


# ============================================================
# 表の検出 (Table N キャプション後の表データブロックを統合)
# ============================================================

TABLE_CAPTION_RE = re.compile(r"^\s*Table\s+(\d+)\s*[\.:]?\s*", re.IGNORECASE)


def _looks_like_table_row(block: dict) -> tuple[bool, list[str]]:
    """
    text block が表の1行に見えるか判定し、見える場合はセル配列を返す。
    判定基準:
      - lines が複数 (3行以上)
      - 各 line が短い (cell 1個分)
      - 数値・記号を含む
    """
    lines = []
    for ln in block.get("lines", []):
        spans = ln.get("spans", [])
        cell = "".join(span.get("text", "") for span in spans).strip()
        if cell:
            lines.append(cell)
    if len(lines) < 2:
        return False, []
    # 各セルが短い (平均20字以下)
    avg_len = sum(len(c) for c in lines) / len(lines)
    if avg_len > 25:
        return False, []
    return True, lines


def detect_tables(doc: fitz.Document, blocks: list[Block]) -> list[Block]:
    """
    "Table N" キャプションの直後にある表データを検出し、
    table ブロックとして blocks に挿入する（既存ブロックは温存）。
    """
    # ページごとの caption と raw blocks
    page_data: dict[int, list[dict]] = {}
    for pg_idx in range(len(doc)):
        page = doc[pg_idx]
        tdict = page.get_text("dict")
        page_data[pg_idx] = sorted(
            [b for b in tdict.get("blocks", []) if b.get("type", 0) == 0],
            key=lambda b: b.get("bbox", [0, 0, 0, 0])[1]
        )

    # caption block のインデックス
    caption_blocks_idx = []
    for i, b in enumerate(blocks):
        if b.kind == "caption":
            m = TABLE_CAPTION_RE.match(b.text)
            if m:
                caption_blocks_idx.append((i, int(m.group(1)), b))

    if not caption_blocks_idx:
        return blocks

    # 既に table として処理した行ブロックの bbox を記録
    table_bboxes: list[tuple[int, tuple]] = []  # (page, bbox)

    new_blocks = list(blocks)
    inserted = 0

    for idx_in_blocks, tnum, cap_block in caption_blocks_idx:
        # キャプションのページと位置
        cap_page = cap_block.page
        cap_y = cap_block.bbox[1]
        page_blocks = page_data.get(cap_page, [])

        # キャプション直下から始まる連続表行を検出
        table_rows: list[list[str]] = []
        consumed_bboxes = []
        for blk in page_blocks:
            bbox = blk.get("bbox", (0, 0, 0, 0))
            if bbox[1] < cap_y - 5:  # キャプションより上はスキップ
                continue
            # キャプション自身は除外
            if abs(bbox[1] - cap_y) < 3:
                continue
            is_row, cells = _looks_like_table_row(blk)
            if is_row:
                table_rows.append(cells)
                consumed_bboxes.append(bbox)
            else:
                # 表行でない要素が現れたら終了
                if table_rows:
                    break

        if len(table_rows) < 2:
            continue

        # 表ブロックを生成
        first_bbox = consumed_bboxes[0] if consumed_bboxes else cap_block.bbox
        last_bbox = consumed_bboxes[-1] if consumed_bboxes else cap_block.bbox
        merged_bbox = (
            min(b[0] for b in consumed_bboxes),
            first_bbox[1],
            max(b[2] for b in consumed_bboxes),
            last_bbox[3],
        )
        table_block = Block(
            kind="table",
            text=f"Table {tnum}",
            page=cap_page,
            font_size=cap_block.font_size,
            bbox=merged_bbox,
            level=0,
            section_number=str(tnum),
            table_data=table_rows,
        )

        # キャプションの直後に挿入
        new_blocks.insert(idx_in_blocks + 1 + inserted, table_block)
        inserted += 1

        # 表行のbbox記録
        for bb in consumed_bboxes:
            table_bboxes.append((cap_page, bb))

    # 表行に含まれていた段落ブロックを削除
    def is_in_table_region(b: Block) -> bool:
        for page, bbox in table_bboxes:
            if b.page != page:
                continue
            # bbox内に含まれる場合
            if (b.bbox[1] >= bbox[1] - 2 and b.bbox[3] <= bbox[3] + 2
                    and b.bbox[0] >= bbox[0] - 5 and b.bbox[2] <= bbox[2] + 5):
                return True
        return False

    final_blocks = [
        b for b in new_blocks
        if b.kind == "table" or not is_in_table_region(b)
    ]

    return final_blocks


# ============================================================
# 参考文献マージ
# ============================================================

def merge_paragraph_blocks(blocks: list[Block]) -> list[Block]:
    """
    隣接する paragraph ブロックを段落単位に統合。
    pymupdf が 1行=1ブロックで返す場合に翻訳品質を改善。

    マージ条件（全て満たす場合）:
    - 同じページ・同じカラム (col)
    - 両方 paragraph
    - y ギャップ（底端→上端）が 10pt 以内
    """
    if not blocks:
        return blocks

    result: list[Block] = []
    i = 0
    while i < len(blocks):
        b = blocks[i]
        if b.kind != "paragraph":
            result.append(b)
            i += 1
            continue

        merged_parts: list[str] = [b.text.strip()]
        merged_bbox = list(b.bbox)   # [x0, y0, x1, y1]
        j = i + 1

        while j < len(blocks):
            nb = blocks[j]
            if (nb.kind != "paragraph"
                    or nb.page != b.page
                    or nb.col != b.col):
                break
            gap = nb.bbox[1] - merged_bbox[3]   # 次ブロック上端 - 現ブロック下端
            if gap > 10:
                break
            merged_parts.append(nb.text.strip())
            merged_bbox[2] = max(merged_bbox[2], nb.bbox[2])
            merged_bbox[3] = nb.bbox[3]
            j += 1

        # ハイフン改行結合 → 改行をスペースに変換
        combined = "\n".join(merged_parts)
        combined = re.sub(r"(\w)-\n(\w)", r"\1\2", combined)
        combined = re.sub(r"\n", " ", combined)
        combined = re.sub(r" {2,}", " ", combined)

        result.append(Block(
            kind=b.kind,
            text=combined,
            page=b.page,
            font_size=b.font_size,
            bbox=tuple(merged_bbox),
            level=b.level,
            section_number=b.section_number,
            col=b.col,
        ))
        i = j

    return result


def merge_references(blocks: list[Block]) -> list[Block]:
    """
    references ブロック群を統合して再分割する。
    優先順位:
      1. 番号付き参考文献 "N. Author..." パターン（JACC等）
      2. 著者-年パターン "Smith J, Doe K (2024)."（APA形式等）
    """
    ref_indices = [i for i, b in enumerate(blocks) if b.kind == "reference"]
    if not ref_indices:
        return blocks

    # 全 reference ブロックのテキストを結合
    ref_texts = []
    for i in ref_indices:
        t = blocks[i].text.strip()
        t = re.sub(r"(\w)-\n(\w)", r"\1\2", t)
        t = re.sub(r"\s+", " ", t)
        if t:
            ref_texts.append(t)
    combined = " ".join(ref_texts)

    # ── 方法1: 番号付き参考文献 "N. Author..." で分割 ──
    # 先頭 or スペース後に 1-3桁数字 + ". " + 大文字 が来るパターン
    numbered_split = re.split(r'(?:(?<=\s)|^)(\d{1,3})\.\s+(?=[A-Za-z])', combined)
    # re.split with group returns: [before_first, num1, text1, num2, text2, ...]
    entries: list[str] = []
    if len(numbered_split) >= 3:
        # 番号付きエントリが見つかった
        # numbered_split[0] は先頭の不要テキスト（空か数字なし部分）
        i = 1
        while i + 1 < len(numbered_split):
            num = numbered_split[i]
            text = numbered_split[i + 1].strip()
            if text:
                # 末尾の ". <次の番号>" を除去（分割残り）
                text = re.sub(r'\s+\d{1,3}\.\s*$', '', text).strip()
                entry = f"{num}. {text}"
                if len(entry) > 15:
                    entries.append(entry)
            i += 2

    # ── 方法2: 著者-年パターン（エントリが見つからない場合のフォールバック） ──
    if not entries:
        matches = list(REF_ENTRY_START_RE.finditer(combined))
        if not matches:
            return blocks
        for i, m in enumerate(matches):
            start = m.start()
            end = matches[i + 1].start() if i + 1 < len(matches) else len(combined)
            entry = combined[start:end].strip().rstrip(".") + "."
            if len(entry) > 30:
                entries.append(entry)

    if not entries:
        return blocks

    # 元のリストから参考文献ブロックを削除し、新規エントリで置換
    first_ref_idx = ref_indices[0]
    last_ref_idx = ref_indices[-1]
    template = blocks[first_ref_idx]

    new_ref_blocks = [
        Block(
            kind="reference",
            text=e,
            page=template.page,
            font_size=template.font_size,
            bbox=template.bbox,
            level=0,
            section_number="",
        )
        for e in entries
    ]

    return blocks[:first_ref_idx] + new_ref_blocks + blocks[last_ref_idx + 1:]


# ============================================================
# メタデータ抽出
# ============================================================

@dataclass
class PaperMeta:
    title: str = ""
    authors: list[str] = field(default_factory=list)
    journal: str = ""
    doi: str = ""
    year: str = ""
    abstract: str = ""


def extract_metadata(doc: fitz.Document, blocks: list[Block]) -> PaperMeta:
    """PDFから論文メタデータを推定"""
    meta = PaperMeta()

    # 1ページ目の最大フォントブロックをタイトルと推定
    page1_blocks = [b for b in blocks if b.page == 0]
    if page1_blocks:
        # フォントサイズで降順ソート
        by_size = sorted(page1_blocks, key=lambda b: b.font_size, reverse=True)
        if by_size:
            title_candidates = [b for b in by_size if b.font_size >= by_size[0].font_size * 0.95]
            # 最も上にあるものを選ぶ
            title_candidates.sort(key=lambda b: b.bbox[1])
            if title_candidates:
                meta.title = title_candidates[0].text.replace("\n", " ").strip()

    # DOIを探す
    full_text = "\n".join(b.text for b in blocks[:30])
    doi_match = re.search(r"doi:?\s*(10\.\d+/[A-Za-z0-9.\-_/]+)", full_text, re.IGNORECASE)
    if doi_match:
        meta.doi = doi_match.group(1)

    # Abstract抽出
    for i, b in enumerate(blocks):
        if re.match(r"^\s*Abstract\s*$", b.text, re.IGNORECASE):
            # 次の段落
            for nb in blocks[i+1:i+5]:
                if nb.kind == "paragraph" and len(nb.text) > 100:
                    meta.abstract = nb.text
                    break
            break

    # 年 — 最初の年ではなく最大値を採用（"2012年 初植込み" → 2024 出版年を優先）
    year_candidates = re.findall(r"\b((?:19|20)\d{2})\b", full_text)
    if year_candidates:
        meta.year = max(year_candidates, key=int)

    return meta


# ============================================================
# CLI
# ============================================================

if __name__ == "__main__":
    import sys
    sys.stdout.reconfigure(encoding='utf-8')

    if len(sys.argv) < 2:
        print("Usage: python -m src.core.pdf_parser <pdf_path>")
        sys.exit(1)

    doc = fitz.open(sys.argv[1])
    blocks = extract_blocks(doc)
    meta = extract_metadata(doc, blocks)

    print(f"=== Metadata ===")
    print(f"Title: {meta.title}")
    print(f"DOI: {meta.doi}")
    print(f"Year: {meta.year}")
    print(f"Abstract: {meta.abstract[:200]}...")

    print(f"\n=== Blocks ({len(blocks)} total) ===")
    counts = {}
    for b in blocks:
        counts[b.kind] = counts.get(b.kind, 0) + 1
    for k, v in counts.items():
        print(f"  {k}: {v}")

    print(f"\n=== Headings ===")
    for b in blocks:
        if b.kind == "heading":
            marker = "#" * b.level
            print(f"  p{b.page+1} {marker} [{b.section_number}] {b.text[:80]}")

    doc.close()
