"""session.py — stateful session: project lifecycle, undo/redo, atomic saves.

Implements:
  * `_locked_save_json` — exclusive file locking to prevent concurrent-write
    corruption (see HARNESS guides/session-locking.md).
  * `Session` — holds the active Project plus an undo/redo history of snapshots
    of the project's mutable state, with a `_modified` flag.

Snapshots capture the harness's *own* state (project dict + any config-undo
records). Server-side mutations done through the live API are owned by the
server and are not undoable here (documented in XIANYU-SUPER-BUTLER.md).
"""

from __future__ import annotations

import copy
import json
import os
from typing import Any, Dict, List, Optional

from .project import Project, ProjectError

MAX_HISTORY = 50


def _locked_save_json(path: str, data: Any, **dump_kwargs) -> None:
    """Atomically write JSON with exclusive file locking.

    Opens with ``r+`` (no truncation on open), locks, then truncates *inside*
    the lock. Falls back gracefully on platforms without fcntl.
    """
    dump_kwargs.setdefault("ensure_ascii", False)
    dump_kwargs.setdefault("indent", 2)
    parent = os.path.dirname(os.path.abspath(path))
    try:
        f = open(path, "r+")  # noqa: SIM115 - intentional, managed below
    except FileNotFoundError:
        os.makedirs(parent, exist_ok=True)
        f = open(path, "w")  # noqa: SIM115
    with f:
        locked = False
        try:
            import fcntl  # type: ignore
            fcntl.flock(f.fileno(), fcntl.LOCK_EX)
            locked = True
        except (ImportError, OSError):
            pass  # Windows / unsupported FS — proceed unlocked
        try:
            f.seek(0)
            f.truncate()
            json.dump(data, f, **dump_kwargs)
            f.flush()
            os.fsync(f.fileno())
        finally:
            if locked:
                try:
                    import fcntl  # type: ignore
                    fcntl.flock(f.fileno(), fcntl.LOCK_UN)
                except (ImportError, OSError):
                    pass


class SessionError(Exception):
    pass


class Session:
    """The active harness session: one project + undo/redo history."""

    def __init__(self) -> None:
        self.project: Optional[Project] = None
        self._undo: List[Dict[str, Any]] = []
        self._redo: List[Dict[str, Any]] = []
        self._modified: bool = False

    # -- project lifecycle --------------------------------------------------
    def has_project(self) -> bool:
        return self.project is not None

    def set_project(self, project: Project, path: Optional[str] = None) -> None:
        if path:
            project.path = path
        self.project = project
        self._modified = False
        self._undo.clear()
        self._redo.clear()

    def new_project(self, **kwargs) -> Project:
        proj = Project.new(**kwargs)
        self.set_project(proj)
        return proj

    def open_project(self, path: str) -> Project:
        proj = Project.load(path)
        self.set_project(proj, path)
        return proj

    def save_project(self, path: Optional[str] = None) -> str:
        if not self.project:
            raise SessionError("No active project")
        target = self.project.save(path)
        self._modified = False
        return target

    # -- undo/redo ----------------------------------------------------------
    def _snapshot(self) -> Dict[str, Any]:
        return {
            "data": copy.deepcopy(self.project.data) if self.project else None,
            "path": self.project.path if self.project else None,
        }

    def _restore(self, snap: Dict[str, Any]) -> None:
        if snap.get("data") is None:
            self.project = None
        else:
            proj = Project(data=copy.deepcopy(snap["data"]), path=snap.get("path"))
            self.project = proj

    def begin_mutation(self) -> None:
        """Call BEFORE mutating project state — pushes an undo checkpoint."""
        if not self.project:
            raise SessionError("No active project")
        self._undo.append(self._snapshot())
        if len(self._undo) > MAX_HISTORY:
            self._undo.pop(0)
        self._redo.clear()

    def mark_modified(self) -> None:
        self._modified = True

    def undo(self) -> bool:
        if not self._undo:
            return False
        self._redo.append(self._snapshot())
        snap = self._undo.pop()
        self._restore(snap)
        self._modified = True
        return True

    def redo(self) -> bool:
        if not self._redo:
            return False
        self._undo.append(self._snapshot())
        snap = self._redo.pop()
        self._restore(snap)
        self._modified = True
        return True

    def history(self) -> Dict[str, int]:
        return {"undo_available": len(self._undo), "redo_available": len(self._redo)}

    def status(self) -> Dict[str, Any]:
        return {
            "has_project": self.has_project(),
            "project_path": self.project.path if self.project else None,
            "modified": self._modified,
            "undo_available": len(self._undo),
            "redo_available": len(self._redo),
        }


# Module-level singleton (the CLI group attaches it to ctx.obj).
_session: Optional[Session] = None


def get_session() -> Session:
    global _session
    if _session is None:
        _session = Session()
    return _session


def reset_session() -> Session:
    global _session
    _session = Session()
    return _session
