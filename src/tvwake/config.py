"""Configuration and logging storage in the user's AppData directory."""

from __future__ import annotations

import json
import logging
import os
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

APP_DIR_NAME = "TVWakeOnPC"


def get_data_dir() -> Path:
    """Return per-user writable data directory (never inside the git repo)."""
    override = os.environ.get("TVWAKE_DATA_DIR")
    if override:
        path = Path(override)
    elif os.name == "nt":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        path = Path(base) / APP_DIR_NAME
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
        path = Path(base) / APP_DIR_NAME
    path.mkdir(parents=True, exist_ok=True)
    return path


def get_config_path() -> Path:
    return get_data_dir() / "config.json"


def get_log_path() -> Path:
    return get_data_dir() / "wake.log"


def get_pending_pair_path() -> Path:
    return get_data_dir() / "pending_pair.json"


def default_config() -> dict[str, Any]:
    return {
        "driver": "generic_wol",
        "tv_name": "",
        "tv_ip": "",
        "tv_mac": "",
        "port": None,
        "api_version": 6,
        "credentials": {},
        "wake_timeout_sec": 25,
        "auto_rediscover_ip": True,
        "triggers": {
            "boot": False,
            "logon": True,
            "sleep_resume": True,
        },
    }


def load_config() -> dict[str, Any]:
    path = get_config_path()
    cfg = default_config()
    if not path.exists():
        return cfg
    try:
        stored = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(stored, dict):
            cfg.update(stored)
            if isinstance(stored.get("triggers"), dict):
                merged_triggers = default_config()["triggers"]
                merged_triggers.update(stored["triggers"])
                cfg["triggers"] = merged_triggers
    except Exception:
        pass
    return cfg


def save_config(cfg: dict[str, Any]) -> Path:
    path = get_config_path()
    path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    return path


def setup_logging(verbose: bool = False, stream: bool = True) -> logging.Logger:
    logger = logging.getLogger("tvwake")
    logger.setLevel(logging.DEBUG if verbose else logging.INFO)
    logger.handlers.clear()

    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")

    fh = RotatingFileHandler(get_log_path(), maxBytes=512 * 1024, backupCount=2, encoding="utf-8")
    fh.setFormatter(fmt)
    logger.addHandler(fh)

    if stream and sys.stdout and hasattr(sys.stdout, "write"):
        try:
            sh = logging.StreamHandler(sys.stdout)
            sh.setFormatter(fmt)
            logger.addHandler(sh)
        except Exception:
            pass

    return logger
