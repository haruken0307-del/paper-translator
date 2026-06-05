"""
DeepL APIを使った翻訳モジュール。

特徴:
- 公式SDK (`deepl`) 使用
- バッチ送信（最大50テキスト/リクエスト、128KiB制限を超えないよう自動分割）
- レート制限時の指数バックオフリトライ
- 進捗コールバック
"""
from __future__ import annotations

import time
from typing import Callable

try:
    import deepl  # type: ignore
except ImportError:
    deepl = None


# DeepL API制限
MAX_TEXTS_PER_REQUEST = 50
MAX_BYTES_PER_REQUEST = 100 * 1024  # 128KiB制限の安全マージン
DEFAULT_RETRY_DELAYS = [2, 5, 15, 30, 60]  # 秒


ProgressCallback = Callable[[int, int, str], None]  # (done, total, label)


class StubTranslator:
    """API呼び出しを行わないテスト用ダミー翻訳器（原文をそのまま返す）"""

    def __init__(self, prefix: str = ""):
        self.prefix = prefix

    def test_connection(self) -> dict:
        return {"count": 0, "limit": 0, "remaining": 0}

    def translate_texts(
        self,
        texts: list[str],
        progress_callback: ProgressCallback | None = None,
    ) -> list[str]:
        results = []
        for i, t in enumerate(texts):
            results.append(self.prefix + t if t.strip() else t)
            if progress_callback and i % 10 == 0:
                progress_callback(i + 1, len(texts), f"スタブ翻訳 ({i+1}/{len(texts)})")
        if progress_callback:
            progress_callback(len(texts), len(texts), "スタブ翻訳完了")
        return results


class TranslationError(Exception):
    """翻訳エラー"""
    pass


class DeepLTranslator:
    """DeepL APIクライアントラッパー"""

    def __init__(
        self,
        api_key: str,
        target_lang: str = "JA",
        source_lang: str = "EN",
        formality: str = "default",
    ):
        if deepl is None:
            raise ImportError(
                "deepl package is not installed. Run: pip install deepl"
            )
        if not api_key:
            raise ValueError("DeepL API key is required")
        self.api_key = api_key
        self.target_lang = target_lang
        self.source_lang = source_lang
        self.formality = formality
        self._client = deepl.Translator(api_key)

    # ------------------------------------------------------------
    # 接続テスト・残量確認
    # ------------------------------------------------------------

    def test_connection(self) -> dict:
        """
        APIキーが有効か確認し、使用量を返す。
        例外発生時は raise する。
        """
        usage = self._client.get_usage()
        if usage.character is not None:
            return {
                "count": usage.character.count,
                "limit": usage.character.limit,
                "remaining": (usage.character.limit or 0) - usage.character.count,
            }
        return {"count": 0, "limit": 0, "remaining": 0}

    # ------------------------------------------------------------
    # メイン翻訳
    # ------------------------------------------------------------

    def translate_texts(
        self,
        texts: list[str],
        progress_callback: ProgressCallback | None = None,
    ) -> list[str]:
        """
        テキストのリストを翻訳して返す（順序保持）。
        空文字列はそのまま空文字列を返す。
        """
        if not texts:
            return []

        # 空文字列を一旦除外して翻訳、後で復元
        translated = [""] * len(texts)
        non_empty_indices = [i for i, t in enumerate(texts) if t.strip()]
        non_empty_texts = [texts[i] for i in non_empty_indices]

        if not non_empty_texts:
            return translated

        # バッチ分割
        batches = self._split_into_batches(non_empty_texts)
        total = len(non_empty_texts)
        done = 0

        # 順番にバッチ翻訳
        results: list[str] = []
        for batch in batches:
            batch_result = self._translate_batch_with_retry(batch)
            results.extend(batch_result)
            done += len(batch)
            if progress_callback:
                progress_callback(done, total, f"翻訳中 ({done}/{total})")

        # 空文字列を復元しつつ結果を組み立て
        for idx, result_text in zip(non_empty_indices, results):
            translated[idx] = result_text

        return translated

    # ------------------------------------------------------------
    # バッチ分割
    # ------------------------------------------------------------

    def _split_into_batches(self, texts: list[str]) -> list[list[str]]:
        batches: list[list[str]] = []
        current: list[str] = []
        current_bytes = 0
        for t in texts:
            t_bytes = len(t.encode("utf-8"))
            # サイズ超過 or 件数超過 → 新バッチ
            if current and (
                current_bytes + t_bytes > MAX_BYTES_PER_REQUEST
                or len(current) >= MAX_TEXTS_PER_REQUEST
            ):
                batches.append(current)
                current = []
                current_bytes = 0
            current.append(t)
            current_bytes += t_bytes
        if current:
            batches.append(current)
        return batches

    # ------------------------------------------------------------
    # 個別バッチ翻訳（リトライつき）
    # ------------------------------------------------------------

    def _translate_batch_with_retry(self, batch: list[str]) -> list[str]:
        last_error: Exception | None = None
        for attempt, delay in enumerate([0] + DEFAULT_RETRY_DELAYS):
            if delay > 0:
                time.sleep(delay)
            try:
                results = self._client.translate_text(
                    batch,
                    source_lang=self.source_lang,
                    target_lang=self.target_lang,
                    formality=self._safe_formality(),
                    preserve_formatting=True,
                )
                # deeplは単一テキストならTextResult、リストならlist[TextResult]を返す
                if isinstance(results, list):
                    return [r.text for r in results]
                else:
                    return [results.text]
            except Exception as e:
                last_error = e
                msg = str(e).lower()
                # 認証エラーはリトライ無意味
                if "auth" in msg or "403" in msg or "unauthorized" in msg:
                    raise TranslationError(f"DeepL認証エラー: {e}") from e
                # それ以外（レート制限・一時的エラー）はリトライ継続
                continue
        raise TranslationError(
            f"DeepL翻訳が{len(DEFAULT_RETRY_DELAYS)}回リトライしても失敗: {last_error}"
        ) from last_error

    def _safe_formality(self) -> str:
        """JA は formality 非対応なので 'default' にフォールバック"""
        if self.target_lang.upper() == "JA":
            return "default"
        return self.formality


# ============================================================
# Google 翻訳（無料・APIキー不要）
# ============================================================

GOOGLE_MAX_CHARS = 4500   # Google Translate の1リクエスト上限（5000の安全マージン）
GOOGLE_REQUEST_DELAY = 0.5  # レート制限回避のウェイト（秒）


class GoogleFreeTranslator:
    """
    deep-translator 経由で Google Translate を使用。
    APIキー不要・完全無料。1テキスト単位で送信してレート制限を回避。
    """

    def __init__(self, source: str = "en", target: str = "ja"):
        try:
            from deep_translator import GoogleTranslator as _GT
        except ImportError:
            raise ImportError("deep-translator が必要です: pip install deep-translator")
        self._GT = _GT
        self.source = source
        self.target = target

    def translate_texts(
        self,
        texts: list[str],
        progress_callback: ProgressCallback | None = None,
    ) -> list[str]:
        results: list[str] = []
        total = len(texts)

        for i, text in enumerate(texts):
            translated = self._translate_one(text)
            results.append(translated)
            if progress_callback:
                progress_callback(i + 1, total, f"翻訳中 ({i+1}/{total})")
            if i < total - 1:
                time.sleep(GOOGLE_REQUEST_DELAY)

        return results

    @staticmethod
    def _normalize(text: str) -> str:
        """PDF合字（ﬁ/ﬂ等）を通常文字に変換してGoogle翻訳の誤認識を防ぐ"""
        return (text
                .replace('ﬀ', 'ff').replace('ﬁ', 'fi')
                .replace('ﬂ', 'fl').replace('ﬃ', 'ffi')
                .replace('ﬄ', 'ffl').replace('–', '-')
                .replace('—', '--'))

    def _split_chunks(self, text: str) -> list[str]:
        """テキストを GOOGLE_MAX_CHARS 以内のチャンクに分割（文境界優先）"""
        chunks: list[str] = []
        remaining = text.strip()
        while remaining:
            if len(remaining) <= GOOGLE_MAX_CHARS:
                chunks.append(remaining)
                break
            # 4500字以内の最後の '. ' または '。' で区切る
            cut = max(
                remaining.rfind('. ', 0, GOOGLE_MAX_CHARS),
                remaining.rfind('。', 0, GOOGLE_MAX_CHARS),
            )
            if cut <= 0:
                cut = GOOGLE_MAX_CHARS  # 文境界が見つからない場合は強制分割
            else:
                cut += 1  # 句点を含めて分割
            chunks.append(remaining[:cut].strip())
            remaining = remaining[cut:].strip()
            if remaining and chunks:
                time.sleep(GOOGLE_REQUEST_DELAY)
        return [c for c in chunks if c]

    def _translate_one(self, text: str) -> str:
        """1テキストを翻訳。4500字超は文境界でチャンク分割して順に翻訳。"""
        if not text.strip():
            return text

        text = self._normalize(text)

        chunks = self._split_chunks(text)
        translated_parts: list[str] = []
        for idx, chunk in enumerate(chunks):
            try:
                t = self._GT(source=self.source, target=self.target).translate(chunk)
                translated_parts.append(t)
            except Exception:
                translated_parts.append(chunk)  # 失敗時は原文を保持
            if idx < len(chunks) - 1:
                time.sleep(GOOGLE_REQUEST_DELAY)
        return ' '.join(translated_parts)


# ============================================================
# Claude (Anthropic) 翻訳
# ============================================================

CLAUDE_BATCH_SIZE = 20  # 1リクエストあたりのテキスト数（コンテキスト節約）
CLAUDE_MODEL = "claude-haiku-4-5"  # 翻訳用途: 速く安い


class ClaudeTranslator:
    """Anthropic Claude API を使った英→日本語翻訳。DeepL不要。"""

    SYSTEM_PROMPT = (
        "You are a professional medical/scientific paper translator. "
        "Translate the given numbered English texts into natural Japanese. "
        "Rules:\n"
        "- Keep the same number prefix (1., 2., ...)\n"
        "- Preserve technical terms, drug names, abbreviations (LP, ICD, ATP, etc.) in parentheses after Japanese\n"
        "- Do NOT add explanations or comments\n"
        "- Translate only; output ONLY the numbered Japanese lines\n"
        "- Keep section headings concise"
    )

    def __init__(self, api_key: str, model: str = CLAUDE_MODEL):
        import anthropic as _anthropic
        self._client = _anthropic.Anthropic(api_key=api_key)
        self.model = model

    def translate_texts(
        self,
        texts: list[str],
        progress_callback: ProgressCallback | None = None,
    ) -> list[str]:
        results: list[str] = []
        total = len(texts)
        done = 0

        for batch_start in range(0, total, CLAUDE_BATCH_SIZE):
            batch = texts[batch_start: batch_start + CLAUDE_BATCH_SIZE]
            translated = self._translate_batch(batch)
            results.extend(translated)
            done += len(batch)
            if progress_callback:
                progress_callback(done, total, f"翻訳中 ({done}/{total})")

        return results

    def _translate_batch(self, texts: list[str]) -> list[str]:
        """番号付きリストで送って番号付きリストで受け取る"""
        numbered = "\n".join(f"{i+1}. {t}" for i, t in enumerate(texts))
        message = self._client.messages.create(
            model=self.model,
            max_tokens=4096,
            system=self.SYSTEM_PROMPT,
            messages=[{"role": "user", "content": f"Translate:\n{numbered}"}],
        )
        raw = message.content[0].text.strip()
        return self._parse_numbered(raw, len(texts))

    @staticmethod
    def _parse_numbered(raw: str, expected: int) -> list[str]:
        """番号付きリストをパースして翻訳テキストのリストを返す"""
        import re
        lines = raw.splitlines()
        results: dict[int, list[str]] = {}
        current_num: int | None = None

        for line in lines:
            m = re.match(r'^(\d+)\.\s+(.*)', line)
            if m:
                current_num = int(m.group(1))
                results[current_num] = [m.group(2)]
            elif current_num is not None and line.strip():
                results[current_num].append(line.strip())

        out: list[str] = []
        for i in range(1, expected + 1):
            parts = results.get(i, [""])
            out.append(" ".join(parts).strip())
        return out


# ============================================================
# CLI
# ============================================================

if __name__ == "__main__":
    import sys
    import os
    sys.stdout.reconfigure(encoding='utf-8')

    api_key = os.environ.get("DEEPL_API_KEY")
    if not api_key:
        print("環境変数 DEEPL_API_KEY を設定してください")
        sys.exit(1)

    translator = DeepLTranslator(api_key)
    print("Testing connection...")
    usage = translator.test_connection()
    print(f"Used: {usage['count']}/{usage['limit']} chars (remaining: {usage['remaining']})")

    samples = [
        "The Tobii EyeX is a low-cost eye tracker designed for consumer use.",
        "We evaluated the device for research applications.",
        "Accuracy was found to be within 0.5 degrees.",
    ]
    print("\nTest translation:")
    results = translator.translate_texts(samples, lambda d, t, l: print(f"  [{d}/{t}] {l}"))
    for src, dst in zip(samples, results):
        print(f"  EN: {src}")
        print(f"  JA: {dst}")
        print()
