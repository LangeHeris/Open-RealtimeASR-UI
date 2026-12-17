"""worker 读取配置的薄层：让 worker 子进程不依赖 backend 包也能复用同一套归一化/校验。"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

_PLUGIN_DIR = Path(__file__).resolve().parent.parent
if str(_PLUGIN_DIR) not in sys.path:
    sys.path.insert(0, str(_PLUGIN_DIR))

from backend.config import (  # noqa: E402
    config_path,
    engine_missing_fields,
    load_config,
    normalize_config,
)


def load_worker_config(path: str | Path | None = None) -> dict[str, Any]:
    if path is None:
        path = config_path()
    return load_config(path)


__all__ = [
    "config_path", "engine_missing_fields", "load_config", "load_worker_config",
    "normalize_config",
]
