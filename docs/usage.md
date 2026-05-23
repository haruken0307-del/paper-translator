# 使い方

## 1. DeepL APIキーの取得

1. https://www.deepl.com/pro-api にアクセス
2. 「DeepL APIフリー」（無料プラン）に登録
3. アカウント設定ページから「Authentication Key for DeepL API」をコピー
4. 末尾が `:fx` のキーが無料版です

無料枠は **500,000 文字/月**。論文10〜15本相当。

## 2. アプリのインストール

[Releases](../../releases) から `PaperTranslator-Setup-vX.Y.Z.exe` をダウンロードして実行。

## 3. 初回起動

1. アプリを起動
2. 右上の「設定」ボタンをクリック
3. 取得した DeepL APIキーを貼り付け
4. 「接続テスト」で OK が表示されることを確認
5. 「保存」

## 4. 論文を翻訳する

1. 「ファイル選択…」で英語論文PDFを選択
2. 必要に応じて「フォルダ選択…」で出力先を変更（デフォルトは PDF と同じフォルダ）
3. 「翻訳開始」をクリック
4. 進捗バーが100%になれば完了

## 5. 出力ファイル

入力ファイル `paper.pdf` に対して以下が生成されます:

```
paper_ja.md          ← 編集可能な Markdown
paper_ja.pdf         ← 整形済み PDF
paper_figures/
  ├── fig1_page5.png
  ├── fig2_page7.png
  └── ...
```

## トラブルシューティング

### 「APIキー未設定」と表示される
→ 設定からキーを入力してください。

### 翻訳途中で「Quota exceeded」エラー
→ DeepL の月間無料枠を使い切りました。翌月1日にリセットされます。

### 図が抽出されない・誤った位置でトリミングされる
→ Fig. キャプション形式が標準的でない場合があります。MDを直接編集してください。

### 日本語フォントが豆腐（□□□）になる
→ Windows標準フォント「Yu Gothic」「Meiryo」が見つからない環境です。

## コマンドライン使用

GUI を使わず、CLI から実行する場合:

```cmd
python -m src.core.pipeline input.pdf output_dir/ --api-key YOUR_KEY
```

オプション:
- `--no-pdf`: PDF生成をスキップ（MDのみ）
- `--stub`: DeepLを呼ばずスタブモード（デバッグ用）
