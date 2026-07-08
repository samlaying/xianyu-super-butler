"""project.py — the harness's project/session file model.

A *project* is a JSON file describing which instance of xianyu-super-butler the
harness is operating on (where the source root is, where the DB/config live, and
how to reach the running server). It is the harness's own state — independent of
the application's own files.
"""

from __future__ import annotations

import datetime as _dt
import json
import os
from typing import Any, Dict, Optional

SOFTWARE = "xianyu-super-butler"
VERSION = "1.0.0"


def _now() -> str:
    # Deterministic, UTC, no reliance on `new Date()`-style hazards.
    return _dt.datetime.now(_dt.timezone.utc).isoformat()


class ProjectError(Exception):
    pass


class Project:
    """In-memory representation of a harness project file."""

    def __init__(self, data: Optional[Dict[str, Any]] = None, path: Optional[str] = None):
        self.path = path
        self.data: Dict[str, Any] = data or self._blank()

    # -- construction -------------------------------------------------------
    @staticmethod
    def _blank() -> Dict[str, Any]:
        return {
            "software": SOFTWARE,
            "version": VERSION,
            "software_root": None,
            "db_path": None,
            "config_path": None,
            "server": {"base_url": "http://127.0.0.1:8080", "token": None, "username": None},
            "notes": "",
            "created_at": _now(),
            "updated_at": _now(),
        }

    @classmethod
    def new(
        cls,
        software_root: Optional[str] = None,
        db_path: Optional[str] = None,
        config_path: Optional[str] = None,
        base_url: str = "http://127.0.0.1:8080",
    ) -> "Project":
        proj = cls()
        if software_root:
            proj.set_software_root(software_root)
        proj.data["server"]["base_url"] = base_url
        if db_path:
            proj.data["db_path"] = os.path.abspath(db_path)
        if config_path:
            proj.data["config_path"] = os.path.abspath(config_path)
        return proj

    @classmethod
    def load(cls, path: str) -> "Project":
        if not os.path.isfile(path):
            raise ProjectError(f"Project file not found: {path}")
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except json.JSONDecodeError as e:
            raise ProjectError(f"Invalid project JSON {path}: {e}") from e
        if not isinstance(data, dict):
            raise ProjectError(f"Project root is not an object: {path}")
        return cls(data=data, path=path)

    # -- accessors ----------------------------------------------------------
    @property
    def software_root(self) -> Optional[str]:
        return self.data.get("software_root")

    @property
    def db_path(self) -> Optional[str]:
        return self.data.get("db_path")

    @property
    def config_path(self) -> Optional[str]:
        return self.data.get("config_path")

    @property
    def base_url(self) -> str:
        return (self.data.get("server") or {}).get("base_url") or "http://127.0.0.1:8080"

    @property
    def token(self) -> Optional[str]:
        return (self.data.get("server") or {}).get("token")

    def set_software_root(self, root: str) -> None:
        root = os.path.abspath(root)
        self.data["software_root"] = root
        # Derive sensible defaults for db/config if not explicitly set.
        if not self.data.get("db_path"):
            env = os.environ.get("DB_PATH")
            self.data["db_path"] = os.path.abspath(env) if env else os.path.join(root, "data", "xianyu_data.db")
        if not self.data.get("config_path"):
            self.data["config_path"] = os.path.join(root, "global_config.yml")
        self.touch()

    def set_server(self, base_url: Optional[str] = None, token: Optional[str] = None,
                   username: Optional[str] = None) -> None:
        srv = self.data.setdefault("server", {})
        if base_url is not None:
            srv["base_url"] = base_url
        if token is not None:
            srv["token"] = token
        if username is not None:
            srv["username"] = username
        self.touch()

    def set_token(self, token: Optional[str]) -> None:
        self.data.setdefault("server", {})["token"] = token
        self.touch()

    def set_paths(self, db_path: Optional[str] = None, config_path: Optional[str] = None) -> None:
        if db_path:
            self.data["db_path"] = os.path.abspath(db_path)
        if config_path:
            self.data["config_path"] = os.path.abspath(config_path)
        self.touch()

    def touch(self) -> None:
        self.data["updated_at"] = _now()

    # -- persistence --------------------------------------------------------
    def save(self, path: Optional[str] = None) -> str:
        target = os.path.abspath(path or self.path or "xianyu-super-butler.project.json")
        self.touch()
        directory = os.path.dirname(target) or "."
        os.makedirs(directory, exist_ok=True)
        tmp = f"{target}.tmp.{os.getpid()}"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.data, f, ensure_ascii=False, indent=2, sort_keys=True)
        os.replace(tmp, target)
        self.path = target
        return target

    # -- info ---------------------------------------------------------------
    def info(self) -> Dict[str, Any]:
        return {
            "software": self.data.get("software"),
            "version": self.data.get("version"),
            "project_path": self.path,
            "software_root": self.software_root,
            "db_path": self.db_path,
            "db_exists": bool(self.db_path and os.path.isfile(self.db_path)),
            "config_path": self.config_path,
            "config_exists": bool(self.config_path and os.path.isfile(self.config_path)),
            "base_url": self.base_url,
            "has_token": bool(self.token),
            "username": (self.data.get("server") or {}).get("username"),
            "created_at": self.data.get("created_at"),
            "updated_at": self.data.get("updated_at"),
        }
