"""
PDFから図を自動検出してトリミング保存するモジュール。

戦略:
1. 全ページから "Fig. N" / "Figure N" キャプションを正規表現で検索 → 図ページマップを自動生成
2. 各図ページで:
   a. ピクセル行解析で図コンテンツの下端（キャプション直前）を検出
   b. テキストブロック解析で本文テキストの終端を検出 → 図の上端を決定
3. 高解像度で図領域だけをトリミングしてPNG保存

既存資産 (C:/Users/Yoshiharu/Downloads/crop_figures_v2.py) からの移植 + 自動Fig.検出を追加。
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import fitz  # type: ignore

# --- 定数 ---
SCAN_SCALE = 1.5            # 行解析用解像度（軽量）
OUTPUT_SCALE = 2.5          # 最終出力解像度（高品質）
WHITE_THRESH = 245          # この値以上のRGB = 白ピクセル
WHITE_ROW_RATIO = 0.92      # この割合以上が白 = 空白行

# 図キャプションのパターン:
# - "Fig. 1 Example of..."  ← 標準
# - "Fig 1 Example of..."   ← まれにピリオドなし
# - "Figure 1: Example..."  ← コロン区切り（明らかにキャプション）
# - "Figure 1. Example..."  ← ピリオド区切り
# 本文中の "Figure 2 summarizes..." のような参照は除外する
CAPTION_RE = re.compile(
    r"^\s*(?:"
    r"Fig\.?\s+(\d+)\s*(?:[\.:]\s*|\s+[A-Z(])"        # "Fig. 1 X..." / "Fig 1: X" / "Fig 1 (A)..."
    r"|"
    r"Figure\s+(\d+)\s*(?:[\.:]\s*|\s+[A-Z(])"         # "Figure 1: X" / "FIGURE 1 Title" / "Figure 3 (A)..."
    r")",
    re.IGNORECASE
)


@dataclass
class FigureRef:
    """検出された図の情報"""
    number: int          # 図番号 (1, 2, 3, ...)
    page_index: int      # 0-indexed
    caption_y: float     # キャプション行の y0 (pt)
    caption_text: str    # キャプション本文
    caption_x0: float = 0.0   # キャプションブロックの x0 (カラム判定用)


@dataclass
class CroppedFigure:
    """トリミング結果"""
    ref: FigureRef
    file_path: Path
    width: int
    height: int
    top_pt: float
    bottom_pt: float


@dataclass
class CroppedRegion:
    """汎用領域トリミング結果（表・コード等）"""
    kind: str               # "table" or "code"
    number: int             # 1, 2, 3...
    page_index: int
    file_path: Path
    width: int
    height: int
    top_pt: float
    bottom_pt: float
    x0_pt: float = 0.0
    x1_pt: float = 0.0
    caption_text: str = ""  # tableの場合のキャプション原文


# ============================================================
# 1. 図ページの自動検出
# ============================================================

def detect_figure_pages(doc: fitz.Document) -> list[FigureRef]:
    """
    全ページをスキャンして "Fig. N" / "Figure N" キャプションを検出。
    同じ番号が複数ページにある場合は最初に出現したものを採用。
    """
    seen_numbers: dict[int, FigureRef] = {}
    for pg_idx in range(len(doc)):
        page = doc[pg_idx]
        blocks = page.get_text("blocks")
        for b in blocks:
            x0, y0, x1, y1, text, bno, btype = b
            if btype != 0:
                continue
            t = text.strip().replace('\n', ' ')
            m = CAPTION_RE.match(t)
            if not m:
                continue
            # マッチした方のグループから番号を取得
            num_str = m.group(1) or m.group(2)
            num = int(num_str)
            # ページ上部のヘッダー領域は無視（ページ番号がFig扱いされる防止）
            if y0 < 60:
                continue
            if num in seen_numbers:
                continue
            seen_numbers[num] = FigureRef(
                number=num,
                page_index=pg_idx,
                caption_y=y0,
                caption_text=t,
                caption_x0=x0,
            )
    # 番号順にソート
    return [seen_numbers[n] for n in sorted(seen_numbers.keys())]


# ============================================================
# 2. ピクセル行解析（既存 crop_figures_v2.py から移植）
# ============================================================

def pix_to_rows(pix: fitz.Pixmap) -> list[float]:
    """pixmap の各行における白ピクセル比率を返す"""
    samples = pix.samples
    n = pix.n
    w = pix.width
    h = pix.height
    ratios: list[float] = []
    for y in range(h):
        white_count = 0
        base = y * w * n
        for x in range(w):
            off = base + x * n
            r = samples[off]
            g = samples[off + 1]
            b = samples[off + 2]
            if r >= WHITE_THRESH and g >= WHITE_THRESH and b >= WHITE_THRESH:
                white_count += 1
        ratios.append(white_count / w)
    return ratios


def find_fig_bottom_px(ratios: list[float], header_rows: int, caption_row_approx: int) -> int:
    """キャプション行の直前にある図コンテンツ下端 (ピクセル行) を返す"""
    n = len(ratios)
    search_end = min(caption_row_approx, n - 1)
    fig_end = search_end
    for i in range(search_end - 1, header_rows, -1):
        if ratios[i] < WHITE_ROW_RATIO:
            fig_end = min(n - 1, i + 2)
            break
    return fig_end


# ============================================================
# 3. テキストブロック解析（本文テキスト終端の検出）
# ============================================================

def find_body_text_bottom(page: fitz.Page, header_y1_pt: float, caption_y_pt: float) -> float | None:
    """
    ヘッダー〜キャプション間にある「本文テキスト」の最下端 y 座標 (pt) を返す。
    なければ None。
    判定: 平均行長 >= 25文字 かつ 行数 >= 2、または平均行長 >= 40 の単一行ブロック。
    """
    blocks = page.get_text("blocks")
    body_y1_list: list[float] = []
    for b in blocks:
        x0, y0, x1, y1, text, bno, btype = b
        if btype != 0:
            continue
        if y0 <= header_y1_pt or y0 >= caption_y_pt - 10:
            continue
        t = text.strip()
        lines = [l.strip() for l in t.split('\n') if l.strip()]
        if not lines:
            continue
        avg_len = sum(len(l) for l in lines) / len(lines)
        num_lines = len(lines)
        if (avg_len >= 25 and num_lines >= 2) or avg_len >= 40:
            body_y1_list.append(y1)
    return max(body_y1_list) if body_y1_list else None


def find_body_text_top(
    page: fitz.Page,
    after_y_pt: float,
    x0_min: float = 0.0,
    x0_max: float | None = None,
) -> float | None:
    """
    after_y_pt 以降に現れる「本文テキスト」の最初の y0 座標 (pt) を返す。
    JACC スタイル（キャプション上端・図が中央・本文が下半分）の図クロップに使用。

    x0_min / x0_max: 対象カラムのx範囲（2段組での誤検出防止）
    """
    if x0_max is None:
        x0_max = page.rect.width
    blocks = page.get_text("blocks")
    candidates: list[float] = []
    for b in blocks:
        x0, y0, x1, y1, text, bno, btype = b
        if btype != 0:
            continue
        if y0 <= after_y_pt:
            continue
        # 同じカラム内のブロックのみ
        if x0 < x0_min or x0 > x0_max:
            continue
        t = text.strip()
        lines = [l.strip() for l in t.split('\n') if l.strip()]
        if not lines:
            continue
        avg_len = sum(len(l) for l in lines) / len(lines)
        num_lines = len(lines)
        if (avg_len >= 25 and num_lines >= 2) or avg_len >= 40:
            candidates.append(y0)
    return min(candidates) if candidates else None


def get_header_y(page: fitz.Page) -> float:
    """ページヘッダー（雑誌名・ページ番号）の y 終端を返す"""
    blocks = page.get_text("blocks")
    sorted_b = sorted(blocks, key=lambda x: x[1])
    if sorted_b:
        return sorted_b[0][3]
    return 50.0


# ============================================================
# 4. メイン: 図を抽出して保存
# ============================================================

def crop_figure(
    page: fitz.Page,
    ref: FigureRef,
    output_path: Path,
    scan_scale: float = SCAN_SCALE,
    output_scale: float = OUTPUT_SCALE,
) -> CroppedFigure:
    """1つの図ページから図領域をトリミングして保存"""
    header_y1_pt = get_header_y(page)
    caption_y_pt = ref.caption_y
    page_h = page.rect.height

    # ── キャプション位置でレイアウトを判定 ──
    # JACC スタイル: キャプション/タイトルがページ上部25%以内
    #   → 図はキャプション直下〜本文テキスト開始前まで
    # 従来スタイル: キャプションがページ中〜下部
    #   → 図はヘッダー直後〜キャプション直前まで
    if caption_y_pt < page_h * 0.25:
        # ── JACC スタイル（キャプション上端・図が中央・本文下半分） ──
        # キャプションの x0 を使って同カラムのみ検索
        cap_x0 = ref.caption_x0
        page_w = page.rect.width
        # キャプションが左カラム (x0 < 半幅) か右カラムかで検索範囲を決定
        # col_x_max: cap_x0 + 200pt で左カラム内に収める（右カラム x0≈260 を除外）
        if cap_x0 < page_w / 2:
            col_x_min = 0.0
            col_x_max = cap_x0 + 200   # 左カラム幅の上限
        else:
            col_x_min = cap_x0 - 30
            col_x_max = page_w

        fig_top_pt = caption_y_pt          # キャプション行から始める
        body_start = find_body_text_top(page, caption_y_pt + 20,
                                        x0_min=col_x_min, x0_max=col_x_max)
        if body_start is not None:
            fig_bottom_pt = body_start - 5
        else:
            # 本文が見つからない → ページ下端80%までを図とみなす
            fig_bottom_pt = page_h * 0.80
    else:
        # ── 従来スタイル（キャプション下端・図が上） ──
        body_bottom = find_body_text_bottom(page, header_y1_pt, caption_y_pt)
        if body_bottom is not None:
            fig_top_pt = body_bottom + 5
        else:
            fig_top_pt = header_y1_pt + 2

        # 図の下端: まずPDF構造上の IMAGE ブロック bbox を優先使用。
        # 白スペースを挟む2段構成図でもピクセル解析より正確。
        blocks_dict = page.get_text("dict")["blocks"]
        image_bottoms: list[float] = []
        for b in blocks_dict:
            if b.get("type") == 1:  # image block
                bbox = b.get("bbox", (0, 0, 0, 0))
                # fig_top_pt〜caption_y_pt の間にある画像のみ対象
                if bbox[1] >= fig_top_pt - 10 and bbox[3] <= caption_y_pt + 5:
                    image_bottoms.append(bbox[3])

        if image_bottoms:
            fig_bottom_pt = max(image_bottoms)
        else:
            # フォールバック: ピクセル行解析
            mat_scan = fitz.Matrix(scan_scale, scan_scale)
            pix_scan = page.get_pixmap(matrix=mat_scan, colorspace=fitz.csRGB)

            header_row_px = int(header_y1_pt * scan_scale) + 5
            caption_row_px = int(caption_y_pt * scan_scale) - 5

            ratios = pix_to_rows(pix_scan)
            fig_end_px = find_fig_bottom_px(ratios, header_row_px, caption_row_px)
            fig_bottom_pt = fig_end_px / scan_scale

        # 安全装置: 不正な範囲をチェック
        if fig_bottom_pt - fig_top_pt < 20:
            fig_top_pt = header_y1_pt + 2
            fig_bottom_pt = caption_y_pt - 4

    # 高解像度トリミング
    # JACC スタイルの場合は x 方向もカラム範囲に制限
    if caption_y_pt < page_h * 0.25:
        clip_x0 = col_x_min
        clip_x1 = col_x_max
    else:
        clip_x0 = page.rect.x0
        clip_x1 = page.rect.x1
    clip = fitz.Rect(clip_x0, fig_top_pt, clip_x1, fig_bottom_pt)
    mat_out = fitz.Matrix(output_scale, output_scale)
    pix_out = page.get_pixmap(matrix=mat_out, clip=clip, colorspace=fitz.csRGB)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    # pymupdf 1.24+ で日本語パスやスラッシュ混在時に失敗する場合があるため、posixに正規化
    pix_out.save(str(output_path.resolve()))

    return CroppedFigure(
        ref=ref,
        file_path=output_path,
        width=pix_out.width,
        height=pix_out.height,
        top_pt=fig_top_pt,
        bottom_pt=fig_bottom_pt,
    )


def extract_all(
    doc: fitz.Document,
    output_dir: Path,
    progress_callback=None,
) -> list[CroppedFigure]:
    """
    PDF内の全図を自動検出してトリミング保存。
    progress_callback: callable(done: int, total: int, label: str) -> None
    """
    figure_refs = detect_figure_pages(doc)
    if not figure_refs:
        return []

    output_dir.mkdir(parents=True, exist_ok=True)
    results: list[CroppedFigure] = []

    for i, ref in enumerate(figure_refs):
        filename = f"fig{ref.number}_page{ref.page_index + 1}.png"
        out_path = output_dir / filename
        page = doc[ref.page_index]
        cropped = crop_figure(page, ref, out_path)
        results.append(cropped)
        if progress_callback:
            progress_callback(i + 1, len(figure_refs), f"図{ref.number} (p.{ref.page_index + 1})")

    return results


# ============================================================
# 汎用領域 → PNG （表・コード用）
# ============================================================

# コードブロック判定用フォント名キーワード
CODE_FONT_KEYWORDS = ("courier", "cour", "mono", "consol", "typewriter", "lucida")


def _is_code_font(font_name: str) -> bool:
    fn = (font_name or "").lower()
    return any(k in fn for k in CODE_FONT_KEYWORDS)


def detect_code_regions(doc: fitz.Document) -> list[dict]:
    """
    コードブロック領域を検出。
    monospace フォントのブロックを連続するものをまとめる。
    Returns: list of {page_index, top_pt, bottom_pt, x0, x1}
    """
    regions: list[dict] = []
    for pg_idx in range(len(doc)):
        page = doc[pg_idx]
        tdict = page.get_text("dict")
        blocks_raw = sorted(
            [b for b in tdict.get("blocks", []) if b.get("type", 0) == 0],
            key=lambda b: b.get("bbox", [0, 0, 0, 0])[1]
        )
        # 各 blockがcodeかどうか判定
        code_blocks: list[tuple] = []  # (bbox, is_code)
        for blk in blocks_raw:
            spans = []
            for line in blk.get("lines", []):
                spans.extend(line.get("spans", []))
            if not spans:
                continue
            # 80%以上がコードフォントならコードブロック
            code_spans = sum(1 for s in spans if _is_code_font(s.get("font", "")))
            if code_spans / len(spans) >= 0.8:
                code_blocks.append(blk.get("bbox", (0, 0, 0, 0)))

        # 連続するコードブロックをまとめる
        if not code_blocks:
            continue
        merged: list[list[float]] = []
        for bbox in code_blocks:
            x0, y0, x1, y1 = bbox
            if merged and (y0 - merged[-1][3]) < 15:  # 15pt以内なら連結
                merged[-1][0] = min(merged[-1][0], x0)
                merged[-1][1] = min(merged[-1][1], y0)
                merged[-1][2] = max(merged[-1][2], x1)
                merged[-1][3] = max(merged[-1][3], y1)
            else:
                merged.append([x0, y0, x1, y1])

        for x0, y0, x1, y1 in merged:
            # 小さすぎる断片は無視（高さ30pt未満）
            if y1 - y0 < 30:
                continue
            regions.append({
                "page_index": pg_idx,
                "top_pt": y0,
                "bottom_pt": y1,
                "x0": x0,
                "x1": x1,
            })

    return regions


def detect_table_regions(doc: fitz.Document) -> list[dict]:
    """
    表領域を検出（"Table N" キャプション + 直下の表データブロック）。
    Returns: list of {page_index, top_pt, bottom_pt, x0, x1, number, caption_text}
    """
    table_caption_re = re.compile(r"^\s*Table\s+(\d+)", re.IGNORECASE)
    regions: list[dict] = []

    for pg_idx in range(len(doc)):
        page = doc[pg_idx]
        tdict = page.get_text("dict")
        blocks_raw = sorted(
            [b for b in tdict.get("blocks", []) if b.get("type", 0) == 0],
            key=lambda b: b.get("bbox", [0, 0, 0, 0])[1]
        )

        for i, cap_blk in enumerate(blocks_raw):
            spans_text = []
            for line in cap_blk.get("lines", []):
                spans_text.append("".join(s.get("text", "") for s in line.get("spans", [])))
            cap_text = " ".join(spans_text).strip()
            m = table_caption_re.match(cap_text)
            if not m:
                continue

            tnum = int(m.group(1))
            cap_bbox = cap_blk.get("bbox", (0, 0, 0, 0))

            # ── 表範囲を探索 ──
            # キャプション以降を走査し、次のTable/Figureキャプションまたは
            # 明らかな本文段落（長文1行・幅広ブロック）が来たら終了。
            table_bboxes = [cap_bbox]
            next_caption_re = re.compile(r"^\s*(Table|Figure|Fig\.?)\s+\d+", re.IGNORECASE)
            page_w = page.rect.width

            for j in range(i + 1, len(blocks_raw)):
                blk = blocks_raw[j]
                bbox = blk.get("bbox", (0, 0, 0, 0))
                if bbox[1] < cap_bbox[3] - 2:
                    continue

                blk_lines = []
                for line in blk.get("lines", []):
                    cell = "".join(s.get("text", "") for s in line.get("spans", [])).strip()
                    if cell:
                        blk_lines.append(cell)
                blk_text = " ".join(blk_lines).strip()

                # 次の表/図のキャプション → 終了
                if next_caption_re.match(blk_text):
                    break

                # 長い1行 + ブロック幅がページ幅の60%超 → 本文段落 → 終了
                if (len(blk_lines) == 1
                        and len(blk_text) > 120
                        and (bbox[2] - bbox[0]) > page_w * 0.6):
                    break

                table_bboxes.append(bbox)

            if len(table_bboxes) < 2:
                continue

            # 表全体の bounding box（x1 はページ端まで広げて Rationale 列等を包含）
            x0 = min(b[0] for b in table_bboxes)
            y0 = min(b[1] for b in table_bboxes)
            x1 = page.rect.x1
            y1 = max(b[3] for b in table_bboxes)

            regions.append({
                "page_index": pg_idx,
                "top_pt": y0,
                "bottom_pt": y1,
                "x0": x0,
                "x1": x1,
                "number": tnum,
                "caption_text": cap_text,
            })

    return regions


def crop_region_to_png(
    page: fitz.Page,
    top_pt: float,
    bottom_pt: float,
    output_path: Path,
    x0_pt: float | None = None,
    x1_pt: float | None = None,
    margin_pt: float = 4,
    output_scale: float = OUTPUT_SCALE,
) -> tuple[int, int]:
    """指定領域をPNG保存。(width, height)を返す"""
    x0 = (x0_pt - margin_pt) if x0_pt is not None else page.rect.x0
    x1 = (x1_pt + margin_pt) if x1_pt is not None else page.rect.x1
    x0 = max(page.rect.x0, x0)
    x1 = min(page.rect.x1, x1)
    clip = fitz.Rect(x0, max(0, top_pt - margin_pt), x1, bottom_pt + margin_pt)
    mat = fitz.Matrix(output_scale, output_scale)
    pix = page.get_pixmap(matrix=mat, clip=clip, colorspace=fitz.csRGB)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    pix.save(str(output_path.resolve()))
    return pix.width, pix.height


def extract_tables_and_code(
    doc: fitz.Document,
    output_dir: Path,
    progress_callback=None,
) -> list[CroppedRegion]:
    """表とコードを画像として抽出"""
    output_dir.mkdir(parents=True, exist_ok=True)
    results: list[CroppedRegion] = []

    # 表
    table_regs = detect_table_regions(doc)
    for tr in table_regs:
        page = doc[tr["page_index"]]
        filename = f"table{tr['number']}_page{tr['page_index'] + 1}.png"
        out_path = output_dir / filename
        w, h = crop_region_to_png(
            page, tr["top_pt"], tr["bottom_pt"], out_path,
            x0_pt=tr["x0"], x1_pt=tr["x1"],
        )
        results.append(CroppedRegion(
            kind="table",
            number=tr["number"],
            page_index=tr["page_index"],
            file_path=out_path,
            width=w, height=h,
            top_pt=tr["top_pt"], bottom_pt=tr["bottom_pt"],
            x0_pt=tr["x0"], x1_pt=tr["x1"],
            caption_text=tr["caption_text"],
        ))
        if progress_callback:
            progress_callback(len(results), 0, f"表{tr['number']} (p.{tr['page_index']+1})")

    # コード
    code_regs = detect_code_regions(doc)
    for i, cr in enumerate(code_regs, start=1):
        page = doc[cr["page_index"]]
        filename = f"code{i}_page{cr['page_index'] + 1}.png"
        out_path = output_dir / filename
        w, h = crop_region_to_png(
            page, cr["top_pt"], cr["bottom_pt"], out_path,
            x0_pt=cr["x0"], x1_pt=cr["x1"],
        )
        results.append(CroppedRegion(
            kind="code",
            number=i,
            page_index=cr["page_index"],
            file_path=out_path,
            width=w, height=h,
            top_pt=cr["top_pt"], bottom_pt=cr["bottom_pt"],
            x0_pt=cr["x0"], x1_pt=cr["x1"],
        ))
        if progress_callback:
            progress_callback(len(results), 0, f"コード{i} (p.{cr['page_index']+1})")

    return results


# ============================================================
# CLI エントリポイント（単独実行用）
# ============================================================
if __name__ == "__main__":
    import sys
    sys.stdout.reconfigure(encoding='utf-8')

    if len(sys.argv) < 3:
        print("Usage: python -m src.core.figure_extractor <pdf_path> <output_dir>")
        sys.exit(1)

    pdf_path = Path(sys.argv[1])
    out_dir = Path(sys.argv[2])

    doc = fitz.open(str(pdf_path))
    print(f"Pages: {len(doc)}")

    refs = detect_figure_pages(doc)
    print(f"Detected {len(refs)} figures:")
    for r in refs:
        print(f"  Fig.{r.number} on page {r.page_index + 1}: {r.caption_text[:60]}")

    def progress(i, total, label):
        print(f"  [{i}/{total}] {label}")

    results = extract_all(doc, out_dir, progress_callback=progress)
    print(f"\nSaved {len(results)} figures to {out_dir}")
    doc.close()
