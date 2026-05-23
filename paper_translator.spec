# -*- mode: python ; coding: utf-8 -*-
"""
PyInstaller spec for Paper Translator.

ビルド: pyinstaller paper_translator.spec
出力: dist/PaperTranslator/
"""
from pathlib import Path

ROOT = Path.cwd()

block_cipher = None

a = Analysis(
    ['main.py'],
    pathex=[str(ROOT)],
    binaries=[],
    datas=[
        # CSS と HTML テンプレート
        ('src/resources/paper_style.css', 'resources'),
        ('src/resources/title_template.html', 'resources'),
        # 同梱バイナリ（pandoc / wkhtmltopdf）
        ('bundle/pandoc', 'bundle/pandoc'),
        ('bundle/wkhtmltopdf', 'bundle/wkhtmltopdf'),
    ],
    hiddenimports=[
        'customtkinter',
        'deepl',
        'fitz',
        'pymupdf',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        'matplotlib', 'scipy', 'numpy.tests', 'PIL.tests',
        'pytest', 'IPython', 'jupyter',
    ],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='PaperTranslator',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,        # GUI モード（コンソール非表示）
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=None,            # 後でアイコンを追加可能
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='PaperTranslator',
)
