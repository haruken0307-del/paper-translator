"""設定の永続化（%APPDATA%/PaperTranslator/config.json）"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any


APP_NAME = "PaperTranslator"


def get_config_dir() -> Path:
    """OSに応じた設定ディレクトリパスを返す"""
    if os.name == "nt":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    elif os.name == "posix":
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    else:
        base = Path.home() / ".config"
    return base / APP_NAME


def get_config_path() -> Path:
    return get_config_dir() / "config.json"


def load_config() -> dict[str, Any]:
    """設定読み込み。なければ空辞書を返す"""
    path = get_config_path()
    if not path.exists():
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError):
        return {}


def save_config(config: dict[str, Any]) -> None:
    """設定を保存"""
    path = get_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(config, f, indent=2, ensure_ascii=False)


def get_api_key() -> str | None:
    cfg = load_config()
    key = cfg.get("deepl_api_key")
    return key if key else None


def set_api_key(key: str) -> None:
    cfg = load_config()
    cfg["deepl_api_key"] = key
    save_config(cfg)


def get_recent_output_dir() -> str | None:
    cfg = load_config()
    return cfg.get("recent_output_dir")


def set_recent_output_dir(path: str) -> None:
    cfg = load_config()
    cfg["recent_output_dir"] = path
    save_config(cfg)
