"""xianyu_super_butler_backend.py — integration with the REAL application.

The "real software" for this harness is the running FastAPI server plus its
files. This module provides:

  * finders — locate the app's source root, DB file, and config file.
  * ``ApiClient`` — a ``requests``-based client for ``reply_server:app``'s REST
    API (Bearer auth via ``POST /login``). No response faking: connection or
    non-2xx responses raise ``BackendError`` with actionable instructions.
  * server control — start/stop/status/health/logs of the real ``python
    Start.py`` entry point (subprocess + pidfile).

Per HARNESS.md: the backend is a required dependency; if it is not installed or
reachable, we fail loudly with install instructions — never silently degrade.
"""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import time
from typing import Any, Dict, Optional, Tuple

import requests

DEFAULT_BASE_URL = "http://127.0.0.1:8080"
DEFAULT_HOST = "0.0.0.0"
DEFAULT_PORT = 8080
ROOT_MARKERS = ("Start.py", "reply_server.py", "global_config.yml")


class BackendError(Exception):
    """Raised when the real application cannot be found / is not reachable."""


# ────────────────────────────────────────────────────────────────────────────
# Finders
# ────────────────────────────────────────────────────────────────────────────
def find_software_root(start: Optional[str] = None) -> str:
    """Walk up from ``start`` (or CWD) to find the app root (has Start.py)."""
    cur = os.path.abspath(start or os.getcwd())
    last = None
    while cur != last:
        if all(os.path.isfile(os.path.join(cur, m)) for m in ("Start.py", "reply_server.py")):
            return cur
        # Also accept a marker-only match (e.g. checkout missing one file).
        if os.path.isfile(os.path.join(cur, "Start.py")) and os.path.isfile(
            os.path.join(cur, "global_config.yml")
        ):
            return cur
        last = cur
        cur = os.path.dirname(cur)
    raise BackendError(
        "Could not locate the xianyu-super-butler source root.\n"
        "  Looked for Start.py + reply_server.py starting at "
        f"{start or os.getcwd()!r}.\n"
        "  Pass --software-root /path/to/xianyu-super-butler, or run inside it."
    )


def find_db_path(root: Optional[str] = None) -> str:
    env = os.environ.get("DB_PATH")
    if env:
        return os.path.abspath(env)
    base = root or os.getcwd()
    return os.path.abspath(os.path.join(base, "data", "xianyu_data.db"))


def find_config_path(root: Optional[str] = None) -> str:
    base = root or os.getcwd()
    return os.path.abspath(os.path.join(base, "global_config.yml"))


def find_python() -> str:
    py = shutil.which("python3") or shutil.which("python") or sys.executable
    if not py:
        raise BackendError("No Python interpreter found on PATH.")
    return py


# ────────────────────────────────────────────────────────────────────────────
# HTTP API client (real server)
# ────────────────────────────────────────────────────────────────────────────
class ApiClient:
    """Thin REST client for the running ``reply_server:app``."""

    def __init__(self, base_url: str = DEFAULT_BASE_URL, token: Optional[str] = None,
                 timeout: float = 10.0):
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.timeout = timeout

    # -- auth ---------------------------------------------------------------
    def login(self, username: str, password: str, verification_code: Optional[str] = None) -> Dict[str, Any]:
        body: Dict[str, Any] = {"username": username, "password": password}
        if verification_code:
            body["verification_code"] = verification_code
        data = self.post("/login", json_body=body, auth=False, timeout=20.0)
        token = data.get("token")
        if not token:
            raise BackendError(f"Login succeeded but no token returned: {data}")
        self.token = token
        return data

    def _headers(self, auth: bool) -> Dict[str, str]:
        h = {"Accept": "application/json"}
        if auth and self.token:
            h["Authorization"] = f"Bearer {self.token}"
        return h

    def _request(self, method: str, path: str, *, auth: bool = True, json_body: Any = None,
                 params: Optional[Dict[str, Any]] = None, timeout: Optional[float] = None,
                 allow_redirects: bool = True) -> Dict[str, Any]:
        url = self._url(path)
        try:
            resp = requests.request(
                method, url,
                headers=self._headers(auth),
                json=json_body, params=params,
                timeout=timeout or self.timeout,
                allow_redirects=allow_redirects,
            )
        except requests.exceptions.ConnectionError as e:
            raise BackendError(
                f"Could not connect to the server at {self.base_url} ({method} {path}).\n"
                "  Is the application running? Start it with: python Start.py\n"
                "  Or set --base-url. Original error: " + str(e)
            ) from e
        except requests.exceptions.RequestException as e:
            raise BackendError(f"Request failed {method} {url}: {e}") from e

        if resp.status_code == 401 and auth:
            raise BackendError(
                "Unauthorized (401). Log in first with: "
                "cli-anything-xianyu-super-butler server login"
            )
        if resp.status_code == 403:
            raise BackendError(
                f"Forbidden (403) for {method} {path}. "
                "This route may require admin privileges."
            )
        if resp.status_code >= 400:
            raise BackendError(
                f"{method} {url} -> HTTP {resp.status_code}: {self._body_text(resp)}"
            )
        return self._parse_json(resp)

    def _url(self, path: str) -> str:
        if path.startswith("http://") or path.startswith("https://"):
            return path
        if not path.startswith("/"):
            path = "/" + path
        return self.base_url + path

    @staticmethod
    def _body_text(resp) -> str:
        try:
            return resp.text[:500]
        except Exception:
            return "<no body>"

    @staticmethod
    def _parse_json(resp) -> Dict[str, Any]:
        if not resp.content:
            return {}
        try:
            data = resp.json()
        except ValueError:
            return {"_raw": resp.text}
        return data if isinstance(data, dict) else {"_data": data}

    # -- verb helpers -------------------------------------------------------
    def get(self, path: str, **kw) -> Dict[str, Any]:
        return self._request("GET", path, **kw)

    def post(self, path: str, **kw) -> Dict[str, Any]:
        return self._request("POST", path, **kw)

    def put(self, path: str, **kw) -> Dict[str, Any]:
        return self._request("PUT", path, **kw)

    def delete(self, path: str, **kw) -> Dict[str, Any]:
        return self._request("DELETE", path, **kw)


# ────────────────────────────────────────────────────────────────────────────
# Server health / control
# ────────────────────────────────────────────────────────────────────────────
def health(base_url: str = DEFAULT_BASE_URL, timeout: float = 3.0) -> Dict[str, Any]:
    """Hit GET /health on the real server."""
    client = ApiClient(base_url, token=None, timeout=timeout)
    return client.get("/health", auth=False)


def is_reachable(base_url: str = DEFAULT_BASE_URL, timeout: float = 2.0) -> bool:
    try:
        health(base_url, timeout=timeout)
        return True
    except BackendError:
        return False


def pidfile_path(root: str) -> str:
    return os.path.join(root, "data", ".xianyu_server.pid")


def read_pid(root: str) -> Optional[int]:
    pf = pidfile_path(root)
    if not os.path.isfile(pf):
        return None
    try:
        with open(pf, "r", encoding="utf-8") as f:
            return int(f.read().strip())
    except (ValueError, OSError):
        return None


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except (OSError, ProcessLookupError):
        return False


def server_status(root: str, base_url: str = DEFAULT_BASE_URL) -> Dict[str, Any]:
    pid = read_pid(root)
    pid_alive = _pid_alive(pid) if pid else False
    reachable = is_reachable(base_url)
    return {
        "pid": pid,
        "pid_alive": pid_alive,
        "base_url": base_url,
        "reachable": reachable,
        "running": pid_alive or reachable,
    }


def server_start(root: str, host: str = DEFAULT_HOST, port: int = DEFAULT_PORT,
                 env: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """Start the real application via ``python Start.py`` in the background."""
    root = os.path.abspath(root)
    if not os.path.isfile(os.path.join(root, "Start.py")):
        raise BackendError(f"Start.py not found in software root: {root}")
    py = find_python()
    data_dir = os.path.join(root, "data")
    os.makedirs(data_dir, exist_ok=True)
    merge_env = dict(os.environ)
    merge_env["API_HOST"] = host
    merge_env["API_PORT"] = str(port)
    if env:
        merge_env.update(env)
    log_path = os.path.join(data_dir, "server.stdout.log")
    log_f = open(log_path, "a", encoding="utf-8")  # noqa: SIM115 - inherited by child
    try:
        proc = subprocess.Popen(
            [py, "Start.py"],
            cwd=root,
            env=merge_env,
            stdout=log_f,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
        )
    finally:
        log_f.close()
    with open(pidfile_path(root), "w", encoding="utf-8") as f:
        f.write(str(proc.pid))
    return {
        "pid": proc.pid,
        "host": host,
        "port": port,
        "log": log_path,
        "pidfile": pidfile_path(root),
        "note": "Server is starting in the background; check `server status` / `server health`.",
    }


def server_stop(root: str) -> Dict[str, Any]:
    pid = read_pid(root)
    if not pid:
        return {"stopped": False, "note": "No pidfile / pid found; nothing to stop."}
    stopped = False
    if _pid_alive(pid):
        try:
            os.kill(pid, signal.SIGTERM)
            for _ in range(20):  # wait up to ~2s
                if not _pid_alive(pid):
                    break
                time.sleep(0.1)
            if _pid_alive(pid):
                os.kill(pid, signal.SIGKILL)
            stopped = True
        except (OSError, ProcessLookupError):
            stopped = False
    try:
        os.remove(pidfile_path(root))
    except OSError:
        pass
    return {"stopped": stopped, "pid": pid}


def server_logs(root: str, lines: int = 100) -> Dict[str, Any]:
    log_path = os.path.join(root, "data", "server.stdout.log")
    if not os.path.isfile(log_path):
        return {"path": log_path, "exists": False, "lines": []}
    try:
        with open(log_path, "r", encoding="utf-8", errors="replace") as f:
            all_lines = f.readlines()
    except OSError as e:
        raise BackendError(f"Could not read log {log_path}: {e}") from e
    tail = all_lines[-int(lines):]
    return {"path": log_path, "exists": True, "lines": [ln.rstrip("\n") for ln in tail]}


def split_url(base_url: str) -> Tuple[str, int]:
    """Extract host + port from a base URL (best effort)."""
    from urllib.parse import urlparse

    p = urlparse(base_url)
    host = p.hostname or DEFAULT_HOST
    port = p.port or (443 if p.scheme == "https" else DEFAULT_PORT)
    return host, port
