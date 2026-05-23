"""
セクション見出しの後処理ユーティリティ。

pdf_parser.py が抽出した heading ブロックに対して、
バイリンガル見出し ("1. はじめに (Introduction)" 形式) を生成する。
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .pdf_parser import Block


# 標準的な学術論文の英語セクション名 → 日本語デフォルト訳
STANDARD_SECTIONS = {
    "introduction": "はじめに",
    "abstract": "要約",
    "background": "背景",
    "methods": "方法",
    "method": "方法",
    "materials and methods": "材料と方法",
    "results": "結果",
    "discussion": "考察",
    "conclusion": "結論",
    "conclusions": "結論",
    "discussion and conclusions": "考察と結論",
    "references": "参考文献",
    "bibliography": "参考文献",
    "acknowledgments": "謝辞",
    "acknowledgements": "謝辞",
    "appendix": "付録",
    "supplementary material": "補足資料",
}


@dataclass
class HeadingPair:
    """英日対応の見出しペア"""
    en: str           # 原文
    ja: str           # 翻訳後（DeepLが入れる）
    level: int        # 1-4
    section_number: str = ""


def normalize_heading_text(text: str) -> str:
    """見出しテキストから番号・余分な記号を除く"""
    t = text.strip()
    # 先頭の番号 ("1." "2.3" "A.1") を除去
    t = re.sub(r"^\s*(?:[A-Z]\.?\d*|\d+)(?:\.\d+)*\.?\s+", "", t)
    return t.strip()


def lookup_standard_translation(en_text: str) -> str | None:
    """標準的なセクション名なら定義済み訳を返す"""
    norm = en_text.strip().lower().rstrip(".:")
    return STANDARD_SECTIONS.get(norm)


def format_bilingual_heading(en_text: str, ja_text: str, level: int, section_number: str = "") -> str:
    """
    バイリンガル見出しMD行を生成。
    例: "## 1. はじめに (Introduction)"
    """
    en_clean = normalize_heading_text(en_text)
    ja_clean = ja_text.strip()

    # 標準セクションなら既定訳で上書き
    std = lookup_standard_translation(en_clean)
    if std and (not ja_clean or len(ja_clean) < 2):
        ja_clean = std

    hashes = "#" * max(1, min(level, 6))
    number_prefix = f"{section_number}. " if section_number else ""

    # 日本語訳と英語が同じ場合は併記を省く
    if ja_clean.lower() == en_clean.lower():
        return f"{hashes} {number_prefix}{en_clean}"
    return f"{hashes} {number_prefix}{ja_clean} ({en_clean})"


def collect_heading_blocks(blocks: list[Block]) -> list[Block]:
    """ブロックリストから見出しブロックのみ取得"""
    return [b for b in blocks if b.kind == "heading"]
