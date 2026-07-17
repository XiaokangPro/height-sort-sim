"""Strict project-relative JSON configuration loading."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[2]

_CONFIG_ENVIRONMENT = {
    "config/runtime.json": "HEIGHT_SORT_RUNTIME_FILE",
    "config/robot.json": "HEIGHT_SORT_ROBOT_FILE",
    "config/scene.json": "HEIGHT_SORT_SCENE_FILE",
}


def load_json_config(relative_path: str) -> dict[str, Any]:
    """Load project JSON, allowing an explicit deployment override for known files."""
    override_name = _CONFIG_ENVIRONMENT.get(relative_path.replace("\\", "/"))
    override_value = os.environ.get(override_name, "") if override_name else ""
    if override_value:
        candidate = Path(override_value).expanduser()
        path = (candidate if candidate.is_absolute() else PROJECT_ROOT / candidate).resolve()
    else:
        path = (PROJECT_ROOT / relative_path).resolve()
        if PROJECT_ROOT not in path.parents:
            raise ValueError(f"Configuration path escapes project root: {relative_path}")
    try:
        value: Any = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise FileNotFoundError(f"Missing configuration file: {path}") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid JSON in {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise TypeError(f"Top-level JSON value must be an object: {path}")
    return value
