# Paper Translator

英語学術論文PDFを日本語に翻訳するスタンドアロン・デスクトップアプリ。

## 特徴

- **完全独立動作** — Claudeなど特定サービスへの依存なし
- **DeepL API使用** — ユーザー自身の無料APIキー（50万字/月）で動作
- **図の自動抽出** — 「Fig./Figure」キャプションを自動検出してトリミング
- **バイリンガル見出し** — `## 1. はじめに (Introduction)` 形式で原文併記
- **PDF出力** — 日本語フォント・体裁を保った組版済みPDF
- **Markdown出力** — 編集可能な中間形式も同時生成

## 入手方法

GitHubの [Releases](https://github.com/haruken0307-del/paper-translator/releases) から `PaperTranslator-Setup-vX.Y.Z.exe` をダウンロードしてインストール。

## 使い方

1. [DeepL APIアカウント](https://www.deepl.com/pro-api)を作成し、無料APIキーを取得
2. アプリを起動し、設定からAPIキーを登録
3. PDFファイルをドラッグ&ドロップ
4. 「翻訳開始」をクリック
5. 出力フォルダに `<元ファイル名>_ja.md` / `_ja.pdf` / `_figures/` が生成される

## 開発

```bash
pip install -r requirements.txt
python main.py
```

### コマンドライン使用（GUIなし）

```bash
python -m src.core.pipeline path/to/input.pdf path/to/output_dir/
```

## ライセンス

MIT
