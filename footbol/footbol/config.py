"""Read non-secret project settings from ``config.json``.

The daily job can run without this file, using safe defaults.  Environment
variables still win so a scheduler can make a one-off change.  API keys never
belong here: ``config.json`` is safe to commit and may be published with the
project, while ``.env`` stays private.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any


def _config_path() -> Path:
    configured = os.getenv("FOOTBOL_CONFIG_FILE", "").strip()
    if configured:
        return Path(configured)
    local = Path("config.json")
    if local.is_file():
        return local
    return Path(__file__).resolve().parents[1] / "config.json"


def _document() -> dict[str, Any]:
    path = _config_path()
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return value if isinstance(value, dict) else {}


def value(path: str, fallback: Any) -> Any:
    """Return one dotted setting, or ``fallback`` when it is not valid."""
    current: Any = _document()
    for part in path.split("."):
        if not isinstance(current, dict) or part not in current:
            return fallback
        current = current[part]
    return current


def string(env_name: str, path: str, fallback: str) -> str:
    """Read a non-empty environment override, then a string config value."""
    override = os.getenv(env_name)
    if override is not None and override.strip():
        return override.strip()
    configured = value(path, fallback)
    return configured.strip() if isinstance(configured, str) and configured.strip() else fallback


def positive_float(env_name: str, path: str, fallback: float) -> float:
    raw: Any = os.getenv(env_name)
    if raw is None or not raw.strip():
        raw = value(path, fallback)
    try:
        number = float(raw)
    except (TypeError, ValueError):
        return fallback
    return number if number > 0 else fallback


def positive_int(env_name: str, path: str, fallback: int) -> int:
    raw: Any = os.getenv(env_name)
    if raw is None or not raw.strip():
        raw = value(path, fallback)
    try:
        number = int(raw)
    except (TypeError, ValueError):
        return fallback
    return number if number > 0 else fallback


def boolean(env_name: str, path: str, fallback: bool) -> bool:
    """Read a boolean environment override, then a JSON boolean value."""
    override = os.getenv(env_name)
    raw: Any = override.strip().casefold() if override is not None else value(path, fallback)
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, str):
        if raw.casefold() in {"1", "true", "yes", "on"}:
            return True
        if raw.casefold() in {"0", "false", "no", "off"}:
            return False
    return fallback


def string_list(env_name: str, path: str, fallback: tuple[str, ...], separator: str) -> tuple[str, ...]:
    """Read a list from environment or JSON and remove empty duplicates."""
    override = os.getenv(env_name)
    if override is not None and override.strip():
        values: Any = override.split(separator)
    else:
        values = value(path, fallback)
    if isinstance(values, str):
        values = values.split(separator)
    if not isinstance(values, (list, tuple)):
        values = fallback
    return tuple(dict.fromkeys(str(item).strip() for item in values if str(item).strip()))
