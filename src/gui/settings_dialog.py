"""DeepL APIキー設定ダイアログ"""
from __future__ import annotations

import threading

import customtkinter as ctk

from .. import config
from ..core.translator import DeepLTranslator


class SettingsDialog(ctk.CTkToplevel):
    """DeepL APIキー入力＋接続テスト"""

    def __init__(self, master):
        super().__init__(master)
        self.title("設定")
        self.geometry("520x340")
        self.resizable(False, False)
        self.grab_set()

        self._build_ui()
        self._load_existing()

    # ------------------------------------------------------------
    def _build_ui(self):
        # タイトル
        title = ctk.CTkLabel(
            self,
            text="DeepL API設定",
            font=ctk.CTkFont(size=18, weight="bold"),
        )
        title.pack(pady=(20, 4))

        desc = ctk.CTkLabel(
            self,
            text="DeepL APIアカウントを作成し、無料APIキーを入力してください\n"
                 "（https://www.deepl.com/pro-api で取得可能）",
            justify="center",
            font=ctk.CTkFont(size=11),
        )
        desc.pack(pady=(0, 16))

        # APIキー入力欄
        key_frame = ctk.CTkFrame(self, fg_color="transparent")
        key_frame.pack(fill="x", padx=24, pady=4)
        ctk.CTkLabel(key_frame, text="APIキー:", anchor="w").pack(anchor="w")
        self.key_entry = ctk.CTkEntry(
            key_frame,
            placeholder_text="xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx:fx",
            show="*",
            height=34,
        )
        self.key_entry.pack(fill="x", pady=(4, 8))

        # 表示切替
        self.show_var = ctk.BooleanVar(value=False)
        ctk.CTkCheckBox(
            key_frame,
            text="キーを表示",
            variable=self.show_var,
            command=self._toggle_show,
        ).pack(anchor="w")

        # 接続テストボタン
        self.test_btn = ctk.CTkButton(
            self,
            text="接続テスト",
            command=self._test_connection,
            width=160,
        )
        self.test_btn.pack(pady=(20, 4))

        self.status_label = ctk.CTkLabel(self, text="", height=20)
        self.status_label.pack(pady=(4, 4))

        # 下部ボタン
        btn_frame = ctk.CTkFrame(self, fg_color="transparent")
        btn_frame.pack(side="bottom", fill="x", padx=24, pady=14)

        ctk.CTkButton(
            btn_frame, text="キャンセル", command=self.destroy, width=110,
            fg_color="gray", hover_color="#555",
        ).pack(side="right", padx=(8, 0))

        ctk.CTkButton(
            btn_frame, text="保存", command=self._save, width=110,
        ).pack(side="right")

    # ------------------------------------------------------------
    def _load_existing(self):
        existing = config.get_api_key()
        if existing:
            self.key_entry.insert(0, existing)

    def _toggle_show(self):
        self.key_entry.configure(show="" if self.show_var.get() else "*")

    # ------------------------------------------------------------
    def _test_connection(self):
        key = self.key_entry.get().strip()
        if not key:
            self.status_label.configure(text="APIキーを入力してください", text_color="#e07070")
            return
        self.test_btn.configure(state="disabled", text="接続中…")
        self.status_label.configure(text="DeepLに接続中…", text_color="#888")

        def run():
            try:
                tr = DeepLTranslator(key)
                usage = tr.test_connection()
                msg = f"OK  使用 {usage['count']:,} / {usage['limit']:,} 字"
                self.after(0, lambda: self.status_label.configure(text=msg, text_color="#48bb78"))
            except Exception as e:
                err = str(e)
                self.after(0, lambda: self.status_label.configure(
                    text=f"接続失敗: {err[:60]}", text_color="#e07070"
                ))
            finally:
                self.after(0, lambda: self.test_btn.configure(state="normal", text="接続テスト"))

        threading.Thread(target=run, daemon=True).start()

    # ------------------------------------------------------------
    def _save(self):
        key = self.key_entry.get().strip()
        config.set_api_key(key)
        self.destroy()
