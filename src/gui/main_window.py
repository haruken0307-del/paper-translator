"""メインウィンドウ"""
from __future__ import annotations

import os
import subprocess
import threading
import traceback
from pathlib import Path
from queue import Queue, Empty

import customtkinter as ctk

from .. import config
from ..core.pipeline import translate_paper, PipelineResult
from .settings_dialog import SettingsDialog


APP_TITLE = "Paper Translator"


class MainWindow(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title(APP_TITLE)
        self.geometry("780x600")
        self.minsize(700, 500)

        self._pdf_path: Path | None = None
        self._output_dir: Path | None = None
        self._worker: threading.Thread | None = None
        self._progress_queue: Queue = Queue()

        self._build_ui()
        self._load_recent_dir()
        self.after(150, self._poll_progress)

    # ============================================================
    # UI構築
    # ============================================================
    def _build_ui(self):
        # ──── ヘッダー ────
        header = ctk.CTkFrame(self, fg_color=("#f0f4f8", "#1a3a5c"), corner_radius=0, height=68)
        header.pack(fill="x")
        header.pack_propagate(False)

        title_label = ctk.CTkLabel(
            header,
            text="Paper Translator",
            font=ctk.CTkFont(size=22, weight="bold"),
        )
        title_label.pack(side="left", padx=20, pady=14)

        ctk.CTkButton(
            header, text="設定", width=80, command=self._open_settings,
        ).pack(side="right", padx=16, pady=18)

        # ──── PDF選択 ────
        pdf_frame = ctk.CTkFrame(self)
        pdf_frame.pack(fill="x", padx=20, pady=(20, 10))

        ctk.CTkLabel(pdf_frame, text="入力PDF", anchor="w",
                     font=ctk.CTkFont(weight="bold")).pack(anchor="w", padx=12, pady=(10, 0))

        pdf_row = ctk.CTkFrame(pdf_frame, fg_color="transparent")
        pdf_row.pack(fill="x", padx=12, pady=8)

        self.pdf_label = ctk.CTkLabel(
            pdf_row, text="ファイル未選択", anchor="w",
            font=ctk.CTkFont(size=11), text_color="#888",
        )
        self.pdf_label.pack(side="left", fill="x", expand=True)
        ctk.CTkButton(pdf_row, text="ファイル選択…", width=140,
                      command=self._choose_pdf).pack(side="right")

        # ──── 出力先選択 ────
        out_frame = ctk.CTkFrame(self)
        out_frame.pack(fill="x", padx=20, pady=10)

        ctk.CTkLabel(out_frame, text="出力先フォルダ", anchor="w",
                     font=ctk.CTkFont(weight="bold")).pack(anchor="w", padx=12, pady=(10, 0))

        out_row = ctk.CTkFrame(out_frame, fg_color="transparent")
        out_row.pack(fill="x", padx=12, pady=8)

        self.out_label = ctk.CTkLabel(
            out_row, text="出力先未選択", anchor="w",
            font=ctk.CTkFont(size=11), text_color="#888",
        )
        self.out_label.pack(side="left", fill="x", expand=True)
        ctk.CTkButton(out_row, text="フォルダ選択…", width=140,
                      command=self._choose_output_dir).pack(side="right")

        # ──── 進捗 ────
        progress_frame = ctk.CTkFrame(self)
        progress_frame.pack(fill="x", padx=20, pady=10)

        ctk.CTkLabel(progress_frame, text="進捗", anchor="w",
                     font=ctk.CTkFont(weight="bold")).pack(anchor="w", padx=12, pady=(10, 0))

        self.progress_bar = ctk.CTkProgressBar(progress_frame, height=14)
        self.progress_bar.set(0)
        self.progress_bar.pack(fill="x", padx=12, pady=(6, 4))

        self.progress_label = ctk.CTkLabel(
            progress_frame, text="待機中", anchor="w",
            font=ctk.CTkFont(size=11), text_color="#666",
        )
        self.progress_label.pack(anchor="w", padx=12, pady=(0, 10))

        # ──── 実行ボタン（先に下部に固定） ────
        action_frame = ctk.CTkFrame(self, fg_color="transparent")
        action_frame.pack(side="bottom", fill="x", padx=20, pady=(10, 20))

        self.run_btn = ctk.CTkButton(
            action_frame, text="翻訳開始", width=180, height=44,
            font=ctk.CTkFont(size=14, weight="bold"),
            command=self._start_translation,
        )
        self.run_btn.pack(side="right")

        self.open_btn = ctk.CTkButton(
            action_frame, text="出力フォルダを開く", width=160, height=44,
            command=self._open_output,
            state="disabled",
        )
        self.open_btn.pack(side="right", padx=10)

        # ──── ログ（中央のスペースを埋める） ────
        log_frame = ctk.CTkFrame(self)
        log_frame.pack(fill="both", expand=True, padx=20, pady=10)

        ctk.CTkLabel(log_frame, text="ログ", anchor="w",
                     font=ctk.CTkFont(weight="bold")).pack(anchor="w", padx=12, pady=(10, 0))

        self.log_text = ctk.CTkTextbox(log_frame, height=120, font=ctk.CTkFont(family="Consolas", size=10))
        self.log_text.pack(fill="both", expand=True, padx=12, pady=(6, 10))

    # ============================================================
    # アクション
    # ============================================================
    def _open_settings(self):
        SettingsDialog(self)

    def _choose_pdf(self):
        from tkinter import filedialog
        path = filedialog.askopenfilename(
            title="PDFファイルを選択",
            filetypes=[("PDFファイル", "*.pdf"), ("すべて", "*.*")],
        )
        if path:
            self._pdf_path = Path(path)
            self.pdf_label.configure(text=str(self._pdf_path), text_color="#1a3a5c")
            # 出力先がまだなければ同ディレクトリをデフォルトに
            if not self._output_dir:
                self._output_dir = self._pdf_path.parent
                self.out_label.configure(text=str(self._output_dir), text_color="#1a3a5c")

    def _choose_output_dir(self):
        from tkinter import filedialog
        initial = str(self._output_dir or Path.home())
        path = filedialog.askdirectory(title="出力先フォルダを選択", initialdir=initial)
        if path:
            self._output_dir = Path(path)
            self.out_label.configure(text=str(self._output_dir), text_color="#1a3a5c")
            config.set_recent_output_dir(path)

    def _load_recent_dir(self):
        recent = config.get_recent_output_dir()
        if recent and Path(recent).exists():
            self._output_dir = Path(recent)
            self.out_label.configure(text=recent, text_color="#1a3a5c")

    # ------------------------------------------------------------
    def _start_translation(self):
        api_key = config.get_api_key()
        if not api_key:
            self._log("APIキーが未設定です。「設定」から入力してください。")
            SettingsDialog(self)
            return
        if not self._pdf_path:
            self._log("PDFファイルが未選択です。")
            return
        if not self._output_dir:
            self._log("出力先フォルダが未選択です。")
            return
        if self._worker and self._worker.is_alive():
            self._log("既に翻訳中です。")
            return

        self.run_btn.configure(state="disabled", text="翻訳中…")
        self.open_btn.configure(state="disabled")
        self.progress_bar.set(0)
        self._clear_log()
        self._log(f"PDF: {self._pdf_path}")
        self._log(f"出力先: {self._output_dir}")
        self._log("―" * 60)

        def progress_cb(label: str, done: int, total: int):
            self._progress_queue.put(("progress", label, done, total))

        def worker():
            try:
                result = translate_paper(
                    pdf_path=self._pdf_path,
                    output_dir=self._output_dir,
                    api_key=api_key,
                    progress_callback=progress_cb,
                )
                self._progress_queue.put(("done", result, None, None))
            except Exception as e:
                tb = traceback.format_exc()
                self._progress_queue.put(("error", str(e), tb, None))

        self._worker = threading.Thread(target=worker, daemon=True)
        self._worker.start()

    # ============================================================
    # 進捗ポーリング
    # ============================================================
    def _poll_progress(self):
        try:
            while True:
                msg = self._progress_queue.get_nowait()
                kind = msg[0]
                if kind == "progress":
                    _, label, done, total = msg
                    self._log(f"  {label}")
                    if total > 0:
                        self.progress_bar.set(done / total)
                    self.progress_label.configure(text=label)
                elif kind == "done":
                    result: PipelineResult = msg[1]
                    self._log("―" * 60)
                    self._log(f"✓ 完了")
                    self._log(f"  MD : {result.md_path}")
                    self._log(f"  PDF: {result.pdf_path}")
                    self._log(f"  図 : {result.figures_dir} ({result.figure_count}枚)")
                    self.progress_bar.set(1.0)
                    self.progress_label.configure(text="完了")
                    self.run_btn.configure(state="normal", text="翻訳開始")
                    self.open_btn.configure(state="normal")
                elif kind == "error":
                    _, err, tb, _ = msg
                    self._log("―" * 60)
                    self._log(f"✗ エラー: {err}")
                    if tb:
                        self._log(tb)
                    self.progress_label.configure(text=f"エラー: {err[:50]}")
                    self.run_btn.configure(state="normal", text="翻訳開始")
        except Empty:
            pass
        self.after(150, self._poll_progress)

    # ============================================================
    # 出力フォルダを開く
    # ============================================================
    def _open_output(self):
        if not self._output_dir or not self._output_dir.exists():
            return
        if os.name == "nt":
            os.startfile(str(self._output_dir))  # type: ignore
        elif os.name == "posix":
            subprocess.run(["xdg-open", str(self._output_dir)])

    # ============================================================
    # ログユーティリティ
    # ============================================================
    def _log(self, msg: str):
        self.log_text.insert("end", msg + "\n")
        self.log_text.see("end")

    def _clear_log(self):
        self.log_text.delete("1.0", "end")


def run():
    ctk.set_appearance_mode("light")
    ctk.set_default_color_theme("blue")
    app = MainWindow()
    app.mainloop()
