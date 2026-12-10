"""Load/save the Config to %APPDATA%\\ReelRecorder\\settings.json."""

from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict, fields

from config import Config


def app_data_dir() -> str:
    if sys.platform == "darwin":
        base = os.path.expanduser("~/Library/Application Support")
    else:
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
    path = os.path.join(base, "ReelRecorder")
    os.makedirs(path, exist_ok=True)
    return path


def settings_path() -> str:
    return os.path.join(app_data_dir(), "settings.json")


def load() -> Config:
    cfg = Config()
    try:
        with open(settings_path(), "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return cfg
    for f in fields(Config):
        if f.name in data:
            default = getattr(cfg, f.name)
            value = data[f.name]
            try:
                if isinstance(default, bool):
                    value = bool(value)
                elif isinstance(default, int):
                    value = int(value)
                elif isinstance(default, float):
                    value = float(value)
                elif isinstance(default, str):
                    value = str(value)
                setattr(cfg, f.name, value)
            except (TypeError, ValueError):
                pass
    _migrate(cfg, data)
    return cfg


def _migrate(cfg: Config, data: dict) -> None:
    old = int(data.get("settings_version", 1))
    if old < 2:
        # v1.1: still zone default changed 30% -> 22%; move people still on the old default.
        if abs(cfg.reel_center_zone - 0.30) < 1e-6:
            cfg.reel_center_zone = 0.22
        cfg.mini_bar = True
        # Keystrokes now stay longer and stack up to 4.
        for name, old, new in (("overlay_duration_ms", 1600, 3000), ("overlay_fade_ms", 350, 600),
                               ("overlay_max_items", 3, 4)):
            if getattr(cfg, name) == old:
                setattr(cfg, name, new)
    cfg.settings_version = 2


def save(cfg: Config) -> None:
    data = asdict(cfg)
    data.pop("output_path", None)  # CLI-only, never persisted
    tmp = settings_path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2)
    os.replace(tmp, settings_path())
