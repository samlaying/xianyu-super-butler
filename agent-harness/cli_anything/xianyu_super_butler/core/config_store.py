"""config_store.py — read/write the app's native config format (global_config.yml).

Mirrors the dotted-key semantics of the application's own ``config.Config``
singleton (see project ``config.py``), but is dependency-light (PyYAML only) and
does not import the application. We read and write the *real* config file.
"""

from __future__ import annotations

import os
from typing import Any, Dict, Tuple

import yaml


class ConfigError(Exception):
    """Raised on config read/write problems."""


class ConfigStore:
    """A thin wrapper over a YAML config file with dotted-key get/set."""

    def __init__(self, path: str):
        self.path = os.path.abspath(path)

    # -- existence ----------------------------------------------------------
    def exists(self) -> bool:
        return os.path.isfile(self.path)

    # -- load / save --------------------------------------------------------
    def load(self) -> Dict[str, Any]:
        if not self.exists():
            raise ConfigError(f"Config file not found: {self.path}")
        with open(self.path, "r", encoding="utf-8") as f:
            try:
                data = yaml.safe_load(f) or {}
            except yaml.YAMLError as e:  # pragma: no cover - depends on file
                raise ConfigError(f"Failed to parse YAML {self.path}: {e}") from e
        if not isinstance(data, dict):
            raise ConfigError(
                f"Config root is not a mapping ({type(data).__name__}): {self.path}"
            )
        return data

    def save(self, data: Dict[str, Any]) -> None:
        """Write config back. Uses atomic temp-file + os.replace to avoid tears."""
        directory = os.path.dirname(self.path) or "."
        os.makedirs(directory, exist_ok=True)
        tmp = f"{self.path}.tmp.{os.getpid()}"
        with open(tmp, "w", encoding="utf-8") as f:
            yaml.safe_dump(
                data, f, allow_unicode=True, default_flow_style=False, sort_keys=False
            )
        os.replace(tmp, self.path)

    # -- dotted-key access --------------------------------------------------
    @staticmethod
    def _split(key: str) -> Tuple[str, ...]:
        if not key:
            raise ConfigError("Empty config key")
        return tuple(key.split("."))

    def get(self, key: str, default: Any = None) -> Any:
        """Get a dotted-key value, e.g. ``AUTO_REPLY.api.port``."""
        node: Any = self.load()
        for part in self._split(key):
            if isinstance(node, dict) and part in node:
                node = node[part]
            else:
                return default
        return node

    def set(self, key: str, value: Any) -> Dict[str, Any]:
        """Set a dotted-key value and persist. Returns the new full config."""
        data = self.load()
        parts = self._split(key)
        node = data
        for part in parts[:-1]:
            if part not in node or not isinstance(node.get(part), dict):
                node[part] = {}
            node = node[part]
        node[parts[-1]] = self._coerce(value)
        self.save(data)
        return data

    def unset(self, key: str) -> bool:
        """Remove a dotted-key value. Returns True if it existed."""
        data = self.load()
        parts = self._split(key)
        node: Any = data
        for part in parts[:-1]:
            if not isinstance(node, dict) or part not in node:
                return False
            node = node[part]
        if isinstance(node, dict) and parts[-1] in node:
            del node[parts[-1]]
            self.save(data)
            return True
        return False

    def list(self) -> Dict[str, Any]:
        """Return the full config tree."""
        return self.load()

    # -- helpers ------------------------------------------------------------
    @staticmethod
    def _coerce(value: str) -> Any:
        """Coerce common scalar strings to native types (like a CLI user expects)."""
        if not isinstance(value, str):
            return value
        lv = value.strip().lower()
        if lv in ("true", "yes", "on"):
            return True
        if lv in ("false", "no", "off"):
            return False
        if lv in ("null", "none", "~"):
            return None
        # int?
        try:
            if value.strip().lstrip("-").isdigit():
                return int(value)
        except Exception:
            pass
        # float?
        try:
            if "." in value and not value.strip().endswith("."):
                f = float(value)
                if f == f:  # not NaN
                    return f
        except Exception:
            pass
        return value
