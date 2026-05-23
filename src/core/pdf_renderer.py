"""
Markdown → HTML → PDF レンダリングモジュール。
pandoc + wkhtmltopdf を使用。バイナリは同梱 (bundle/) または PATH から探す。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

from .pdf_parser import PaperMeta


# ============================================================
# バイナリ探索
# ============================================================

def _bundle_root() -> Path:
    """PyInstaller同梱時を考慮した bundle/ ディレクトリパス"""
    if getattr(sys, "frozen", False):
        # PyInstaller 実行時
        base = Path(getattr(sys, "_MEIPASS", "."))
        return base / "bundle"
    # 開発時: プロジェクトルートの bundle/
    return Path(__file__).resolve().parents[2] / "bundle"


def find_pandoc() -> str:
    """pandoc 実行ファイルパスを返す"""
    bundle = _bundle_root() / "pandoc" / "pandoc.exe"
    if bundle.exists():
        return str(bundle)
    # PATH から探す
    in_path = shutil.which("pandoc")
    if in_path:
        return in_path
    # WinGetのデフォルトパス
    winget_path = Path(
        r"C:\Users\{}\AppData\Local\Microsoft\WinGet\Packages\JohnMacFarlane.Pandoc_Microsoft.Winget.Source_8wekyb3d8bbwe".format(
            os.environ.get("USERNAME", "")
        )
    )
    if winget_path.exists():
        for p in winget_path.rglob("pandoc.exe"):
            return str(p)
    raise FileNotFoundError("pandoc が見つかりません。bundle/pandoc/pandoc.exe を配置するか、PATHに追加してください。")


def find_wkhtmltopdf() -> str:
    """wkhtmltopdf 実行ファイルパスを返す"""
    bundle = _bundle_root() / "wkhtmltopdf" / "wkhtmltopdf.exe"
    if bundle.exists():
        return str(bundle)
    in_path = shutil.which("wkhtmltopdf")
    if in_path:
        return in_path
    default = Path(r"C:\Program Files\wkhtmltopdf\bin\wkhtmltopdf.exe")
    if default.exists():
        return str(default)
    raise FileNotFoundError(
        "wkhtmltopdf が見つかりません。bundle/wkhtmltopdf/ に配置するか、"
        "https://wkhtmltopdf.org/ からインストールしてください。"
    )


# ============================================================
# リソース取得
# ============================================================

def _resources_dir() -> Path:
    """CSS・テンプレート格納ディレクトリ"""
    if getattr(sys, "frozen", False):
        base = Path(getattr(sys, "_MEIPASS", "."))
        return base / "resources"
    return Path(__file__).resolve().parents[1] / "resources"


def load_css() -> str:
    css_path = _resources_dir() / "paper_style.css"
    return css_path.read_text(encoding="utf-8")


def load_title_template() -> str:
    tpl_path = _resources_dir() / "title_template.html"
    return tpl_path.read_text(encoding="utf-8")


# ============================================================
# タイトルブロック生成
# ============================================================

def build_title_block(meta: PaperMeta, title_ja: str) -> str:
    """メタデータからタイトルブロックHTMLを生成"""
    template = load_title_template()
    meta_lines: list[str] = []
    if meta.authors:
        meta_lines.append(f"<strong>著者：</strong>{' &middot; '.join(meta.authors)}")
    if meta.journal:
        line = f"<strong>掲載誌：</strong>{meta.journal}"
        if meta.year:
            line += f" ({meta.year})"
        meta_lines.append(line)
    if meta.doi:
        meta_lines.append(f"<strong>DOI：</strong>{meta.doi}")

    import datetime as dt
    meta_lines.append(f"<strong>翻訳日：</strong>{dt.date.today().isoformat()}")
    meta_block = "<br>\n    ".join(meta_lines)

    return (
        template
        .replace("{{TITLE_JA}}", title_ja or meta.title)
        .replace("{{TITLE_EN}}", meta.title if meta.title and meta.title != title_ja else "")
        .replace("{{META_BLOCK}}", meta_block)
    )


# ============================================================
# レンダリング
# ============================================================

def render_pdf(
    md_path: Path,
    output_pdf_path: Path,
    meta: PaperMeta,
    title_ja: str,
    work_dir: Path | None = None,
) -> Path:
    """
    MD ファイルから PDF を生成。
    """
    pandoc = find_pandoc()
    wkhtmltopdf = find_wkhtmltopdf()

    if work_dir is None:
        work_dir = md_path.parent
    work_dir = Path(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)

    # CSSとタイトルブロックを作業ディレクトリに展開
    css_path = work_dir / "_paper_style.css"
    css_path.write_text(load_css(), encoding="utf-8")

    title_header_path = work_dir / "_title_header.html"
    title_header_path.write_text(build_title_block(meta, title_ja), encoding="utf-8")

    cmd = [
        pandoc,
        str(md_path),
        "-o", str(output_pdf_path),
        f"--pdf-engine={wkhtmltopdf}",
        f"--css={css_path.name}",
        f"--include-before-body={title_header_path.name}",
        "--resource-path", str(md_path.parent),
        "--pdf-engine-opt=--encoding", "--pdf-engine-opt=utf-8",
        "--pdf-engine-opt=--enable-local-file-access",
        "--pdf-engine-opt=--margin-top", "--pdf-engine-opt=18",
        "--pdf-engine-opt=--margin-bottom", "--pdf-engine-opt=18",
        "--pdf-engine-opt=--margin-left", "--pdf-engine-opt=22",
        "--pdf-engine-opt=--margin-right", "--pdf-engine-opt=22",
        "--pdf-engine-opt=--page-size", "--pdf-engine-opt=A4",
        "-V", "lang=ja",
        "--standalone",
    ]

    # pandoc の作業ディレクトリは MD のあるディレクトリにする（ローカル相対パス解決のため）
    result = subprocess.run(
        cmd,
        cwd=str(md_path.parent),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )

    # 一時ファイル削除
    try:
        css_path.unlink()
        title_header_path.unlink()
    except OSError:
        pass

    if result.returncode != 0:
        raise RuntimeError(
            f"pandoc/wkhtmltopdf 失敗 (exit={result.returncode}):\n"
            f"STDOUT: {result.stdout}\n"
            f"STDERR: {result.stderr}"
        )

    return output_pdf_path
