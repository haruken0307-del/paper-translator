# bundle/ — 同梱外部バイナリ配置先

このディレクトリには PDF 変換に必要な外部実行ファイルを配置します。
PyInstaller でアプリをビルドする前にここに配置すると、最終インストーラーに含まれます。

## 必要なバイナリ

### pandoc
- ダウンロード: https://github.com/jgm/pandoc/releases
- 配置: `bundle/pandoc/pandoc.exe`

### wkhtmltopdf
- ダウンロード: https://wkhtmltopdf.org/downloads.html
- 「Windows portable」zip をダウンロード
- 配置: `bundle/wkhtmltopdf/wkhtmltopdf.exe` (必要なDLLも同階層)

## 自動ダウンロードスクリプト

```powershell
# pandoc
$pandocVer = "3.9.0.2"
$pandocUrl = "https://github.com/jgm/pandoc/releases/download/$pandocVer/pandoc-$pandocVer-windows-x86_64.zip"
Invoke-WebRequest -Uri $pandocUrl -OutFile "pandoc.zip"
Expand-Archive -Path "pandoc.zip" -DestinationPath "."
Move-Item "pandoc-$pandocVer\pandoc.exe" "bundle\pandoc\"
Remove-Item "pandoc-$pandocVer" -Recurse -Force
Remove-Item "pandoc.zip"

# wkhtmltopdf
Invoke-WebRequest -Uri "https://github.com/wkhtmltopdf/packaging/releases/download/0.12.6-2/wkhtmltox-0.12.6-2.mxe-cross-win64.exe" -OutFile "wkhtml.exe"
# (手動で展開してbundle/wkhtmltopdf/ へ移動)
```

## CI/CD

`.github/workflows/build.yml` ではこの作業を自動で行います。
