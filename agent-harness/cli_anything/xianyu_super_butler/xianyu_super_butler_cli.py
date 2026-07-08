"""xianyu_super_butler_cli.py — the main CLI + REPL entry point.

Click-based command groups + a stateful REPL (default when no subcommand is
given). Every command supports ``--json``. Read commands default to the local
SQLite DB (offline); pass ``--live`` to use the running server's HTTP API.
Mutations always go through the HTTP API (the real software).

Adapted from the cli-anything methodology (see XIANYU-SUPER-BUTLER.md).
"""

from __future__ import annotations

import base64
import json as _json
import os
import shlex
import sys
import time
from typing import Any, Callable, Dict, List, Optional

import click

from .__init__ import SOFTWARE, __version__
from .core.config_store import ConfigError, ConfigStore
from .core.database import (
    ORDER_STATUS_CODES,
    ORDER_STATUS_LABELS,
    Database,
    DatabaseError,
)
from .core.project import Project, ProjectError
from .core.session import SessionError, get_session, reset_session
from .utils import xianyu_super_butler_backend as backend
from .utils.repl_skin import ReplSkin

# Module-level REPL flag (consulted by the auto-save result callback).
_REPL_MODE = False


# ────────────────────────────────────────────────────────────────────────────
# Context object
# ────────────────────────────────────────────────────────────────────────────
class Obj:
    """Per-invocation options, attached to click ``ctx.obj``."""

    def __init__(self) -> None:
        self.use_json = False
        self.dry_run = False
        self.project_path: Optional[str] = None
        self.software_root: Optional[str] = None
        self.db_path: Optional[str] = None
        self.config_path: Optional[str] = None
        self.base_url: Optional[str] = None
        self.token: Optional[str] = None
        self.session = get_session()


pass_obj = click.make_pass_decorator(Obj)


# ────────────────────────────────────────────────────────────────────────────
# Resolvers (build handles lazily, applying overrides + project settings)
# ────────────────────────────────────────────────────────────────────────────
def _software_root(obj: Obj) -> str:
    if obj.software_root:
        return os.path.abspath(obj.software_root)
    sess = obj.session
    if sess.project and sess.project.software_root:
        return sess.project.software_root
    try:
        return backend.find_software_root()
    except backend.BackendError as e:
        raise click.ClickException(str(e))


def _resolve_db(obj: Obj) -> Database:
    path = obj.db_path
    if not path:
        sess = obj.session
        if sess.project and sess.project.db_path:
            path = sess.project.db_path
        else:
            try:
                path = backend.find_db_path(_software_root(obj))
            except click.ClickException:
                path = Database.resolve_default()
    db = Database(path)
    return db


def _resolve_config(obj: Obj) -> ConfigStore:
    path = obj.config_path
    if not path:
        sess = obj.session
        if sess.project and sess.project.config_path:
            path = sess.project.config_path
        else:
            try:
                path = backend.find_config_path(_software_root(obj))
            except click.ClickException:
                path = os.path.join(os.getcwd(), "global_config.yml")
    return ConfigStore(path)


def _resolve_api(obj: Obj) -> backend.ApiClient:
    sess = obj.session
    base = obj.base_url or (sess.project.base_url if sess.project else None) or backend.DEFAULT_BASE_URL
    token = obj.token or (sess.project.token if sess.project else None)
    return backend.ApiClient(base, token=token)


def _load_project_into_session(obj: Obj) -> None:
    """If --project was given (or a default project file exists), load it."""
    sess = obj.session
    if sess.has_project():
        return
    path = obj.project_path
    if not path:
        return
    try:
        sess.open_project(path)
    except ProjectError as e:
        raise click.ClickException(str(e))


# ────────────────────────────────────────────────────────────────────────────
# Output helpers
# ────────────────────────────────────────────────────────────────────────────
def _emit(ctx: click.Context, payload: Dict[str, Any],
          human: Optional[Callable[[Obj, Dict[str, Any]], None]] = None) -> None:
    obj: Obj = ctx.obj
    if obj.use_json:
        click.echo(_json.dumps(payload, ensure_ascii=False, indent=2, default=str))
        return
    if human is not None:
        try:
            human(obj, payload)
            return
        except Exception as e:  # pragma: no cover - render fallback
            click.echo(f"(render error: {e})", err=True)
    # Default human rendering: pretty-dict
    click.echo(_json.dumps(payload, ensure_ascii=False, indent=2, default=str))


def _skin(obj: Obj) -> ReplSkin:
    return ReplSkin(SOFTWARE, version=__version__)


def _error(ctx: click.Context, message: str) -> None:
    obj: Obj = ctx.obj
    if obj.use_json:
        click.echo(_json.dumps({"ok": False, "error": message}, ensure_ascii=False))
    else:
        _skin(obj).error(message)


# ────────────────────────────────────────────────────────────────────────────
# Root group
# ────────────────────────────────────────────────────────────────────────────
@click.group(invoke_without_command=True)
@click.option("--json", "use_json", is_flag=True, help="Emit machine-readable JSON")
@click.option("--project", "project_path", type=str, default=None,
              help="Path to a harness project JSON file")
@click.option("--dry-run", "dry_run", is_flag=True, default=False,
              help="Run command without saving project changes to disk")
@click.option("--software-root", "software_root", type=str, default=None,
              help="Path to the xianyu-super-butler source root")
@click.option("--db-path", "db_path", type=str, default=None,
              help="Override the SQLite DB path (env DB_PATH)")
@click.option("--config-path", "config_path", type=str, default=None,
              help="Override the global_config.yml path")
@click.option("--base-url", "base_url", type=str, default=None,
              help="Override the server base URL (default http://127.0.0.1:8080)")
@click.option("--token", "token", type=str, default=None,
              help="Override the Bearer auth token")
@click.version_option(__version__, prog_name=f"cli-anything-{SOFTWARE}")
@click.pass_context
def cli(ctx, use_json, project_path, dry_run, software_root, db_path, config_path,
        base_url, token):
    """cli-anything harness for 闲鱼超级管家 (Xianyu Super Butler).

    Drive the real server (HTTP API), its SQLite DB, and global_config.yml.
    Reads default to the local DB; use --live for the running server. With no
    subcommand, enters the interactive REPL.
    """
    obj = Obj()
    obj.use_json = use_json
    obj.dry_run = dry_run
    obj.project_path = project_path
    obj.software_root = software_root
    obj.db_path = db_path
    obj.config_path = config_path
    obj.base_url = base_url
    obj.token = token
    ctx.obj = obj
    _load_project_into_session(obj)
    if ctx.invoked_subcommand is None:
        ctx.invoke(repl)


@cli.result_callback()
@click.pass_context
def _auto_save(ctx, result, **kwargs):
    """Auto-save the project after one-shot mutations (unless --dry-run/REPL)."""
    if _REPL_MODE:
        return
    obj: Obj = ctx.obj or Obj()
    if obj.dry_run:
        return
    sess = obj.session
    if sess.has_project() and sess._modified and sess.project.path:
        try:
            sess.save_project()
        except Exception as e:
            click.echo(f"Warning: auto-save failed: {e}", err=True)


# ────────────────────────────────────────────────────────────────────────────
# project
# ────────────────────────────────────────────────────────────────────────────
@cli.group()
def project():
    """Harness project lifecycle (new/open/save/info)."""


@project.command("new")
@click.option("-o", "--out", "out", type=str, default=None,
              help="Output project JSON path")
@click.option("--software-root", "root", type=str, default=None,
              help="Path to xianyu-super-butler source root")
@click.option("--base-url", "base_url", type=str, default=backend.DEFAULT_BASE_URL)
@click.pass_context
def project_new(ctx, out, root, base_url):
    """Create a new harness project file."""
    obj: Obj = ctx.obj
    if not root:
        try:
            root = backend.find_software_root()
        except backend.BackendError:
            root = os.getcwd()
    proj = obj.session.new_project(software_root=root, base_url=base_url)
    path = proj.save(out) if not obj.dry_run else (out or "xianyu-super-butler.project.json")
    obj.session.mark_modified()

    def render(o, p):
        _skin(o).success(f"Created project: {path}")
        _skin(o).status_block(p["info"])

    _emit(ctx, {"ok": True, "project": proj.info(), "path": path}, render)


@project.command("open")
@click.argument("path", type=click.Path(exists=True))
@click.pass_context
def project_open(ctx, path):
    """Load an existing project file into the session."""
    obj: Obj = ctx.obj
    proj = obj.session.open_project(path)
    _emit(ctx, {"ok": True, "project": proj.info()},
          lambda o, p: (_skin(o).success(f"Opened {path}"), _skin(o).status_block(p["project"])))


@project.command("save")
@click.option("-o", "--out", "out", type=str, default=None)
@click.pass_context
def project_save(ctx, out):
    """Persist the current project."""
    obj: Obj = ctx.obj
    if not obj.session.has_project():
        _error(ctx, "No active project"); ctx.exit(1); return
    path = obj.session.save_project(out)
    _emit(ctx, {"ok": True, "path": path},
          lambda o, p: _skin(o).success(f"Saved project: {p['path']}"))


@project.command("info")
@click.pass_context
def project_info(ctx):
    """Show project + environment info."""
    obj: Obj = ctx.obj
    sess = obj.session
    proj_info = sess.project.info() if sess.has_project() else None
    try:
        root = _software_root(obj)
    except click.ClickException:
        root = None
    payload = {
        "ok": True,
        "project": proj_info,
        "software_root": root,
        "db_path": obj.db_path or (sess.project.db_path if sess.has_project() else None),
        "config_path": obj.config_path or (sess.project.config_path if sess.has_project() else None),
        "base_url": obj.base_url or (sess.project.base_url if sess.has_project() else None),
    }
    _emit(ctx, payload, lambda o, p: _skin(o).status_block(_flatten(p)))


# ────────────────────────────────────────────────────────────────────────────
# config
# ────────────────────────────────────────────────────────────────────────────
@cli.group()
def config():
    """Read/edit global_config.yml (dotted keys, e.g. AUTO_REPLY.api.port)."""


@config.command("get")
@click.argument("key")
@click.pass_context
def config_get(ctx, key):
    obj: Obj = ctx.obj
    try:
        store = _resolve_config(obj)
        value = store.get(key)
    except (ConfigError, click.ClickException) as e:
        _error(ctx, str(e)); ctx.exit(1); return
    _emit(ctx, {"ok": True, "key": key, "value": value},
          lambda o, p: click.echo(_json.dumps(p["value"], ensure_ascii=False, default=str)))


@config.command("set")
@click.argument("key")
@click.argument("value")
@click.pass_context
def config_set(ctx, key, value):
    """Set a dotted-key value in global_config.yml (coerces bool/int/float/none)."""
    obj: Obj = ctx.obj
    try:
        store = _resolve_config(obj)
        store.set(key, value)
    except (ConfigError, click.ClickException) as e:
        _error(ctx, str(e)); ctx.exit(1); return
    _emit(ctx, {"ok": True, "key": key, "value": ConfigStore._coerce(value), "note": "Config writes are not harness-undoable (real file)."},
          lambda o, p: _skin(o).success(f"Set {p['key']} = {_json.dumps(p['value'], ensure_ascii=False)}"))


@config.command("list")
@click.pass_context
def config_list(ctx):
    obj: Obj = ctx.obj
    try:
        store = _resolve_config(obj)
        data = store.list()
    except (ConfigError, click.ClickException) as e:
        _error(ctx, str(e)); ctx.exit(1); return
    _emit(ctx, {"ok": True, "config": data},
          lambda o, p: click.echo(_json.dumps(p["config"], ensure_ascii=False, indent=2, default=str)))


# ────────────────────────────────────────────────────────────────────────────
# server
# ────────────────────────────────────────────────────────────────────────────
@cli.group()
def server():
    """Control the real backend: status/health/start/stop/login/logs."""


@server.command("status")
@click.pass_context
def server_status(ctx):
    obj: Obj = ctx.obj
    try:
        root = _software_root(obj)
    except click.ClickException:
        root = os.getcwd()
    base = obj.base_url or (obj.session.project.base_url if obj.session.has_project() else backend.DEFAULT_BASE_URL)
    st = backend.server_status(root, base)
    _emit(ctx, {"ok": True, **st},
          lambda o, p: _skin(o).status_block({k: str(v) for k, v in p.items() if k != "ok"}))


@server.command("health")
@click.pass_context
def server_health(ctx):
    obj: Obj = ctx.obj
    base = obj.base_url or (obj.session.project.base_url if obj.session.has_project() else backend.DEFAULT_BASE_URL)
    try:
        data = backend.health(base)
    except backend.BackendError as e:
        _error(ctx, str(e)); ctx.exit(1); return
    _emit(ctx, {"ok": True, "health": data},
          lambda o, p: _skin(o).status_block(_flatten(p["health"])))


@server.command("start")
@click.option("--host", default=backend.DEFAULT_HOST, show_default=True)
@click.option("--port", default=backend.DEFAULT_PORT, show_default=True, type=int)
@click.pass_context
def server_start(ctx, host, port):
    """Start the application via ``python Start.py`` in the background."""
    obj: Obj = ctx.obj
    try:
        root = _software_root(obj)
        result = backend.server_start(root, host=host, port=port)
    except (backend.BackendError, click.ClickException) as e:
        _error(ctx, str(e)); ctx.exit(1); return
    _emit(ctx, {"ok": True, **result},
          lambda o, p: (_skin(o).success(f"Started (pid {p['pid']}) on {p['host']}:{p['port']}"),
                        _skin(o).info(f"Log: {p['log']}")))


@server.command("stop")
@click.pass_context
def server_stop(ctx):
    obj: Obj = ctx.obj
    try:
        root = _software_root(obj)
        result = backend.server_stop(root)
    except (backend.BackendError, click.ClickException) as e:
        _error(ctx, str(e)); ctx.exit(1); return
    _emit(ctx, {"ok": True, **result},
          lambda o, p: _skin(o).success(f"Stopped: {p}"))


@server.command("login")
@click.option("--username", default="admin", show_default=True)
@click.option("--password", default="admin123", show_default=True,
              help="Default matches the app's seeded admin (admin/admin123)")
@click.pass_context
def server_login(ctx, username, password):
    """Authenticate against the running server; stores the token in the project."""
    obj: Obj = ctx.obj
    if not obj.session.has_project():
        _error(ctx, "No active project. Create/open one first (project new)."); ctx.exit(1); return
    api = _resolve_api(obj)
    try:
        data = api.login(username, password)
    except backend.BackendError as e:
        _error(ctx, str(e)); ctx.exit(1); return
    obj.session.begin_mutation()
    obj.session.project.set_server(token=api.token, username=username)
    obj.session.mark_modified()
    _emit(ctx, {"ok": True, "username": username, "user_id": data.get("user_id"),
                "is_admin": data.get("is_admin"), "has_token": bool(api.token)},
          lambda o, p: _skin(o).success(f"Logged in as {p['username']} (token stored)"))


@server.command("logs")
@click.option("--lines", "-n", default=100, show_default=True, type=int)
@click.pass_context
def server_logs(ctx, lines):
    obj: Obj = ctx.obj
    try:
        root = _software_root(obj)
        data = backend.server_logs(root, lines=lines)
    except (backend.BackendError, click.ClickException) as e:
        _error(ctx, str(e)); ctx.exit(1); return
    _emit(ctx, {"ok": True, **data},
          lambda o, p: (click.echo("\n".join(p["lines"])) if p.get("lines") else _skin(o).warning("No logs.")))


# ────────────────────────────────────────────────────────────────────────────
# Generic read command factory (DB-default, --live → API)
# ────────────────────────────────────────────────────────────────────────────
def _read_dispatch(ctx: click.Context, *, live: bool, api_path: Optional[str],
                   db_fn: Callable[[Database], List[Dict[str, Any]]], rows_key: str,
                   extra: Optional[Dict[str, Any]] = None, params: Optional[Dict[str, Any]] = None):
    obj: Obj = ctx.obj
    payload = dict(extra or {})
    if live:
        if api_path is None:
            _error(ctx, "This read command has no API path; remove --live."); ctx.exit(1); return None
        try:
            api = _resolve_api(obj)
            data = api.get(api_path, params=params)
        except backend.BackendError as e:
            _error(ctx, str(e)); ctx.exit(1); return None
        payload.update({"source": "api", rows_key: data})
        _emit(ctx, payload)
        return data
    try:
        db = _resolve_db(obj)
        rows = db_fn(db)
    except (DatabaseError, click.ClickException) as e:
        _error(ctx, str(e)); ctx.exit(1); return None
    payload.update({"source": "db", "count": len(rows), rows_key: rows})
    _emit(ctx, payload)
    return rows


# ────────────────────────────────────────────────────────────────────────────
# cookies (accounts)
# ────────────────────────────────────────────────────────────────────────────
@cli.group()
def cookies():
    """Xianyu accounts (cookies): list/details/add/remove/enable/disable/…"""


@cookies.command("list")
@click.option("--live", is_flag=True, help="Use the running server's API")
@click.pass_context
def cookies_list(ctx, live):
    _read_dispatch(ctx, live=live, api_path="/cookies/details", rows_key="cookies",
                   db_fn=lambda db: db.list_cookies())


@cookies.command("add")
@click.option("--id", "cookie_id", required=True, help="Operator-supplied account label")
@click.option("--value", "value", required=True, help="Raw Xianyu cookie string")
@click.pass_context
def cookies_add(ctx, cookie_id, value):
    obj: Obj = ctx.obj
    api = _resolve_api(obj)
    try:
        data = api.post("/cookies", json_body={"id": cookie_id, "value": value})
    except backend.BackendError as e:
        _error(ctx, str(e)); ctx.exit(1); return
    _emit(ctx, {"ok": True, "cookie_id": cookie_id, "result": data},
          lambda o, p: _skin(o).success(f"Added cookie {p['cookie_id']}"))


@cookies.command("remove")
@click.argument("cookie_id")
@click.pass_context
def cookies_remove(ctx, cookie_id):
    obj: Obj = ctx.obj
    api = _resolve_api(obj)
    try:
        data = api.delete(f"/cookies/{cookie_id}")
    except backend.BackendError as e:
        _error(ctx, str(e)); ctx.exit(1); return
    _emit(ctx, {"ok": True, "cookie_id": cookie_id, "result": data},
          lambda o, p: _skin(o).success(f"Removed cookie {p['cookie_id']}"))


@cookies.command("enable")
@click.argument("cookie_id")
@click.pass_context
def cookies_enable(ctx, cookie_id):
    _set_cookie_status(ctx, cookie_id, True)


@cookies.command("disable")
@click.argument("cookie_id")
@click.pass_context
def cookies_disable(ctx, cookie_id):
    _set_cookie_status(ctx, cookie_id, False)


def _set_cookie_status(ctx, cookie_id, enabled):
    obj: Obj = ctx.obj
    api = _resolve_api(obj)
    try:
        data = api.put(f"/cookies/{cookie_id}/status", json_body={"enabled": enabled})
    except backend.BackendError as e:
        _error(ctx, str(e)); ctx.exit(1); return
    state = "enabled" if enabled else "disabled"
    _emit(ctx, {"ok": True, "cookie_id": cookie_id, "enabled": enabled, "result": data},
          lambda o, p: _skin(o).success(f"Cookie {p['cookie_id']} {state}"))


@cookies.command("remark")
@click.argument("cookie_id")
@click.argument("remark")
@click.pass_context
def cookies_remark(ctx, cookie_id, remark):
    obj: Obj = ctx.obj
    api = _resolve_api(obj)
    try:
        data = api.put(f"/cookies/{cookie_id}/remark", json_body={"remark": remark})
    except backend.BackendError as e:
        _error(ctx, str(e)); ctx.exit(1); return
    _emit(ctx, {"ok": True, "cookie_id": cookie_id, "remark": remark, "result": data},
          lambda o, p: _skin(o).success(f"Remark set for {p['cookie_id']}"))


@cookies.command("auto-confirm")
@click.argument("cookie_id")
@click.argument("enabled", type=click.Choice(["on", "off"]))
@click.pass_context
def cookies_auto_confirm(ctx, cookie_id, enabled):
    obj: Obj = ctx.obj
    api = _resolve_api(obj)
    flag = enabled == "on"
    try:
        data = api.put(f"/cookies/{cookie_id}/auto-confirm", json_body={"auto_confirm": flag})
    except backend.BackendError as e:
        _error(ctx, str(e)); ctx.exit(1); return
    _emit(ctx, {"ok": True, "cookie_id": cookie_id, "auto_confirm": flag, "result": data},
          lambda o, p: _skin(o).success(f"Auto-confirm {p['cookie_id']} = {p['auto_confirm']}"))


# ────────────────────────────────────────────────────────────────────────────
# orders
# ────────────────────────────────────────────────────────────────────────────
@cli.group()
def orders():
    """Orders: list/get/refresh/ship/analytics/status-codes."""


@orders.command("list")
@click.option("--cookie-id", default=None)
@click.option("--status", default=None, help="Filter by status code (see status-codes)")
@click.option("--limit", default=100, show_default=True, type=int)
@click.option("--live", is_flag=True, help="Use the running server's API")
@click.pass_context
def orders_list(ctx, cookie_id, status, limit, live):
    if live:
        params = {"page": 1, "page_size": limit}
        if cookie_id:
            params["cookie_id"] = cookie_id
        if status:
            params["status"] = status
        _read_dispatch(ctx, live=True, api_path="/api/orders", rows_key="orders",
                       db_fn=lambda db: db.list_orders(cookie_id=cookie_id, status=status, limit=limit),
                       params=params)
        return
    _read_dispatch(ctx, live=False, api_path=None, rows_key="orders",
                   db_fn=lambda db: db.list_orders(cookie_id=cookie_id, status=status, limit=limit))


@orders.command("get")
@click.argument("order_id")
@click.option("--live", is_flag=True)
@click.pass_context
def orders_get(ctx, order_id, live):
    obj: Obj = ctx.obj
    if live:
        api = _resolve_api(obj)
        try:
            data = api.get(f"/api/orders/{order_id}")
        except backend.BackendError as e:
            _error(ctx, str(e)); ctx.exit(1); return
        _emit(ctx, {"source": "api", "order": data})
        return
    try:
        db = _resolve_db(obj)
        data = db.get_order(order_id)
    except (DatabaseError, click.ClickException) as e:
        _error(ctx, str(e)); ctx.exit(1); return
    if data is None:
        _error(ctx, f"Order not found: {order_id}"); ctx.exit(1); return
    _emit(ctx, {"source": "db", "order": data})


@orders.command("refresh")
@click.argument("order_id", required=False)
@click.option("--all", "all_orders", is_flag=True, help="Refresh all orders (bulk)")
@click.pass_context
def orders_refresh(ctx, order_id, all_orders):
    obj: Obj = ctx.obj
    api = _resolve_api(obj)
    try:
        if all_orders:
            data = api.post("/api/orders/refresh", json_body={})
        elif order_id:
            data = api.post(f"/api/orders/{order_id}/refresh", json_body={})
        else:
            _error(ctx, "Provide an order_id or --all"); ctx.exit(1); return
    except backend.BackendError as e:
        _error(ctx, str(e)); ctx.exit(1); return
    _emit(ctx, {"ok": True, "result": data},
          lambda o, p: _skin(o).success("Refresh requested."))


@orders.command("ship")
@click.option("--order-id", "order_ids", multiple=True, required=True,
              help="Order id(s) to ship (repeatable)")
@click.pass_context
def orders_ship(ctx, order_ids):
    obj: Obj = ctx.obj
    api = _resolve_api(obj)
    try:
        data = api.post("/api/orders/manual-ship", json_body={"order_ids": list(order_ids)})
    except backend.BackendError as e:
        _error(ctx, str(e)); ctx.exit(1); return
    _emit(ctx, {"ok": True, "order_ids": list(order_ids), "result": data},
          lambda o, p: _skin(o).success(f"Ship requested for {len(p['order_ids'])} order(s)."))


@orders.command("analytics")
@click.option("--start-date", default=None, help="YYYY-MM-DD")
@click.option("--end-date", default=None, help="YYYY-MM-DD")
@click.pass_context
def orders_analytics(ctx, start_date, end_date):
    obj: Obj = ctx.obj
    api = _resolve_api(obj)
    params = {}
    if start_date:
        params["start_date"] = start_date
    if end_date:
        params["end_date"] = end_date
    try:
        data = api.get("/analytics/orders", params=params or None)
    except backend.BackendError as e:
        _error(ctx, str(e)); ctx.exit(1); return
    _emit(ctx, {"ok": True, "analytics": data})


@orders.command("status-codes")
@click.pass_context
def orders_status_codes(ctx):
    rows = [{"code": c, "label": ORDER_STATUS_LABELS.get(c, c)} for c in ORDER_STATUS_CODES]
    _emit(ctx, {"ok": True, "statuses": rows},
          lambda o, p: _skin(o).table(["code", "label"], [[r["code"], r["label"]] for r in p["statuses"]]))


# ────────────────────────────────────────────────────────────────────────────
# reply rules
# ────────────────────────────────────────────────────────────────────────────
@cli.group()
def reply():
    """Reply rules: keywords / default / item / AI."""


# ── pure merge helpers (unit-tested) ─────────────────────────────────────────
def _merge_keywords_add(current, keyword, reply, item_id=None):
    """Return a new keyword list with `keyword` replaced (if present) or appended."""
    out = []
    for k in current or []:
        if not isinstance(k, dict):
            continue
        if k.get("keyword") == keyword and (item_id is None or k.get("item_id") in (None, "", item_id)):
            continue  # drop existing entry of the same key (we're replacing it)
        out.append(dict(k))
    entry = {"keyword": keyword, "reply": reply}
    if item_id:
        entry["item_id"] = item_id
    out.append(entry)
    return out


def _merge_keywords_remove(current, keyword=None, index=None):
    """Return a new keyword list with the matching entry removed."""
    out = []
    for i, k in enumerate(current or []):
        if not isinstance(k, dict):
            continue
        if index is not None and i == index:
            continue
        if keyword is not None and k.get("keyword") == keyword:
            continue
        out.append(dict(k))
    return out


_AI_DEFAULTS = {
    "ai_enabled": True, "model_name": "qwen-plus", "api_key": "",
    "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
    "max_discount_percent": 10, "max_discount_amount": 100,
    "max_bargain_rounds": 3, "custom_prompts": "",
}


def _merge_ai(base, updates):
    """Merge current AI settings with updates; always emits a full AIReplySettings."""
    out = dict(_AI_DEFAULTS)
    if isinstance(base, dict):
        for k in _AI_DEFAULTS:
            if k in base:
                out[k] = base[k]
    out.update(updates)
    out["ai_enabled"] = bool(out.get("ai_enabled"))
    for k in ("max_discount_percent", "max_discount_amount", "max_bargain_rounds"):
        try:
            out[k] = int(out[k])
        except (TypeError, ValueError):
            out[k] = _AI_DEFAULTS[k]
    return out


def _merge_default(base, enabled=None, content=None, once=None, image_url=None):
    """Merge current default-reply with updates; always emits a full DefaultReplyIn."""
    out = dict(base) if isinstance(base, dict) else {}
    if enabled is not None:
        out["enabled"] = bool(enabled)
    out.setdefault("enabled", True)
    if content is not None:
        out["reply_content"] = content
    if once is not None:
        out["reply_once"] = bool(once)
    if image_url is not None:
        out["reply_image_url"] = image_url
    out.setdefault("reply_content", "")
    out.setdefault("reply_once", False)
    out.setdefault("reply_image_url", None)
    out["enabled"] = bool(out.get("enabled", True))
    out["reply_once"] = bool(out.get("reply_once", False))
    return out


# ── keywords ────────────────────────────────────────────────────────────────
@reply.group("keywords")
def reply_keywords():
    """Keyword→reply rules (list / add / remove)."""


@reply_keywords.command("list")
@click.argument("cookie_id")
@click.option("--live", is_flag=True)
@click.pass_context
def reply_keywords_list(ctx, cookie_id, live):
    obj: Obj = ctx.obj
    if live:
        api = _resolve_api(obj)
        try:
            data = api.get(f"/keywords-with-type/{cookie_id}")
        except backend.BackendError as e:
            _error(ctx, str(e)); ctx.exit(1); return
        _emit(ctx, {"source": "api", "cookie_id": cookie_id, "keywords": data})
        return
    try:
        db = _resolve_db(obj)
        rows = db.raw_query(
            "SELECT cookie_id, keyword, reply, item_id, type FROM keywords WHERE cookie_id = ? ORDER BY keyword",
            [cookie_id],
        )
    except (DatabaseError, click.ClickException) as e:
        _error(ctx, str(e)); ctx.exit(1); return
    _emit(ctx, {"source": "db", "cookie_id": cookie_id, "count": len(rows), "keywords": rows})


@reply_keywords.command("add")
@click.argument("cookie_id")
@click.option("--keyword", "-k", "keyword", required=True)
@click.option("--reply", "-r", "reply", required=True)
@click.option("--item-id", "item_id", default=None, help="Scope the keyword to an item")
@click.pass_context
def reply_keywords_add(ctx, cookie_id, keyword, reply, item_id):
    """Add/replace a keyword rule (preserves existing rules; server replaces the set)."""
    obj: Obj = ctx.obj
    api = _resolve_api(obj)
    try:
        cur = api.get(f"/keywords-with-item-id/{cookie_id}")
        cur_list = cur if isinstance(cur, list) else (cur.get("keywords", []) if isinstance(cur, dict) else [])
        merged = _merge_keywords_add(cur_list, keyword, reply, item_id)
        data = api.post(f"/keywords-with-item-id/{cookie_id}", json_body={"keywords": merged})
    except backend.BackendError as e:
        _error(ctx, str(e)); ctx.exit(1); return
    _emit(ctx, {"ok": True, "cookie_id": cookie_id, "keyword": keyword, "total": len(merged), "result": data},
          lambda o, p: _skin(o).success(f"Added keyword {p['keyword']!r} ({p['total']} rules)"))


@reply_keywords.command("remove")
@click.argument("cookie_id")
@click.option("--keyword", "-k", "keyword", default=None)
@click.option("--index", "-i", "index", default=None, type=int)
@click.pass_context
def reply_keywords_remove(ctx, cookie_id, keyword, index):
    """Remove a keyword rule by --keyword or --index."""
    obj: Obj = ctx.obj
    if keyword is None and index is None:
        _error(ctx, "Provide --keyword or --index"); ctx.exit(1); return
    api = _resolve_api(obj)
    try:
        if index is not None:
            data = api.delete(f"/keywords/{cookie_id}/{index}")
        else:
            cur = api.get(f"/keywords-with-item-id/{cookie_id}")
            cur_list = cur if isinstance(cur, list) else (cur.get("keywords", []) if isinstance(cur, dict) else [])
            merged = _merge_keywords_remove(cur_list, keyword=keyword)
            data = api.post(f"/keywords-with-item-id/{cookie_id}", json_body={"keywords": merged})
    except backend.BackendError as e:
        _error(ctx, str(e)); ctx.exit(1); return
    what = index if index is not None else keyword
    _emit(ctx, {"ok": True, "cookie_id": cookie_id, "removed": what, "result": data},
          lambda o, p: _skin(o).success(f"Removed {p['removed']!r}"))


# ── default reply ───────────────────────────────────────────────────────────
@reply.group("default")
def reply_default():
    """Default (fallback) reply (get / set)."""


@reply_default.command("get")
@click.argument("cookie_id")
@click.option("--live", is_flag=True)
@click.pass_context
def reply_default_get(ctx, cookie_id, live):
    obj: Obj = ctx.obj
    if live:
        api = _resolve_api(obj)
        try:
            data = api.get(f"/default-replies/{cookie_id}")
        except backend.BackendError as e:
            _error(ctx, str(e)); ctx.exit(1); return
        _emit(ctx, {"source": "api", "default_reply": data})
        return
    try:
        db = _resolve_db(obj)
        rows = db.raw_query(
            "SELECT cookie_id, enabled, reply_content, reply_once FROM default_replies WHERE cookie_id = ?",
            [cookie_id],
        )
    except (DatabaseError, click.ClickException) as e:
        _error(ctx, str(e)); ctx.exit(1); return
    _emit(ctx, {"source": "db", "default_reply": (rows[0] if rows else None)})


@reply_default.command("set")
@click.argument("cookie_id")
@click.option("--enabled/--disabled", "enabled", default=None)
@click.option("--content", "content", default=None, help="Reply text")
@click.option("--once/--every", "once", default=None, help="Reply once per chat vs every time")
@click.option("--image-url", "image_url", default=None)
@click.pass_context
def reply_default_set(ctx, cookie_id, enabled, content, once, image_url):
    """Set default-reply fields (merges with current; unspecified fields are preserved)."""
    obj: Obj = ctx.obj
    if enabled is None and content is None and once is None and image_url is None:
        _error(ctx, "Nothing to set. Pass --enabled/--content/--once/--image-url."); ctx.exit(1); return
    api = _resolve_api(obj)
    try:
        cur = api.get(f"/default-replies/{cookie_id}")
        merged = _merge_default(cur, enabled=enabled, content=content, once=once, image_url=image_url)
        data = api.put(f"/default-replies/{cookie_id}", json_body=merged)
    except backend.BackendError as e:
        _error(ctx, str(e)); ctx.exit(1); return
    _emit(ctx, {"ok": True, "cookie_id": cookie_id, "default_reply": merged, "result": data},
          lambda o, p: _skin(o).success(f"Default reply set for {p['cookie_id']}"))


# ── per-item reply ──────────────────────────────────────────────────────────
@reply.group("item")
def reply_item():
    """Per-item fixed reply (get / set / delete)."""


@reply_item.command("get")
@click.argument("cookie_id")
@click.argument("item_id")
@click.pass_context
def reply_item_get(ctx, cookie_id, item_id):
    obj: Obj = ctx.obj
    api = _resolve_api(obj)
    try:
        data = api.get(f"/item-reply/{cookie_id}/{item_id}")
    except backend.BackendError as e:
        _error(ctx, str(e)); ctx.exit(1); return
    _emit(ctx, {"source": "api", "cookie_id": cookie_id, "item_id": item_id, "item_reply": data})


@reply_item.command("set")
@click.argument("cookie_id")
@click.argument("item_id")
@click.option("--content", "-c", "content", required=True)
@click.pass_context
def reply_item_set(ctx, cookie_id, item_id, content):
    """Set a fixed reply for a specific item."""
    obj: Obj = ctx.obj
    api = _resolve_api(obj)
    try:
        data = api.put(f"/item-reply/{cookie_id}/{item_id}", json_body={"reply_content": content})
    except backend.BackendError as e:
        _error(ctx, str(e)); ctx.exit(1); return
    _emit(ctx, {"ok": True, "cookie_id": cookie_id, "item_id": item_id, "content": content, "result": data},
          lambda o, p: _skin(o).success(f"Item reply set for {p['item_id']}"))


@reply_item.command("delete")
@click.argument("cookie_id")
@click.argument("item_id")
@click.pass_context
def reply_item_delete(ctx, cookie_id, item_id):
    obj: Obj = ctx.obj
    api = _resolve_api(obj)
    try:
        data = api.delete(f"/item-reply/{cookie_id}/{item_id}")
    except backend.BackendError as e:
        _error(ctx, str(e)); ctx.exit(1); return
    _emit(ctx, {"ok": True, "cookie_id": cookie_id, "item_id": item_id, "result": data},
          lambda o, p: _skin(o).success(f"Item reply removed for {p['item_id']}"))


# ── AI reply ────────────────────────────────────────────────────────────────
@reply.group("ai")
def reply_ai():
    """AI reply settings (get / set / test)."""


@reply_ai.command("get")
@click.argument("cookie_id")
@click.option("--live", is_flag=True)
@click.pass_context
def reply_ai_get(ctx, cookie_id, live):
    obj: Obj = ctx.obj
    if live:
        api = _resolve_api(obj)
        try:
            data = api.get(f"/ai-reply-settings/{cookie_id}")
        except backend.BackendError as e:
            _error(ctx, str(e)); ctx.exit(1); return
        _emit(ctx, {"source": "api", "ai_settings": data})
        return
    try:
        db = _resolve_db(obj)
        rows = db.raw_query(
            "SELECT cookie_id, ai_enabled, model_name, base_url, max_discount_percent, "
            "max_discount_amount, max_bargain_rounds FROM ai_reply_settings WHERE cookie_id = ?",
            [cookie_id],
        )
    except (DatabaseError, click.ClickException) as e:
        _error(ctx, str(e)); ctx.exit(1); return
    _emit(ctx, {"source": "db", "ai_settings": (rows[0] if rows else None)})


@reply_ai.command("set")
@click.argument("cookie_id")
@click.option("--enabled/--disabled", "enabled", default=None)
@click.option("--model", "model_name", default=None, help="e.g. qwen-plus, gpt-4o-mini")
@click.option("--api-key", "api_key", default=None)
@click.option("--base-url", "base_url", default=None)
@click.option("--max-discount-percent", "max_discount_percent", default=None, type=int)
@click.option("--max-discount-amount", "max_discount_amount", default=None, type=int)
@click.option("--max-bargain-rounds", "max_bargain_rounds", default=None, type=int)
@click.option("--custom-prompts", "custom_prompts", default=None)
@click.pass_context
def reply_ai_set(ctx, cookie_id, enabled, model_name, api_key, base_url,
                 max_discount_percent, max_discount_amount, max_bargain_rounds, custom_prompts):
    """Configure the AI reply model (merges with current settings)."""
    obj: Obj = ctx.obj
    updates = {
        "ai_enabled": enabled, "model_name": model_name, "api_key": api_key, "base_url": base_url,
        "max_discount_percent": max_discount_percent, "max_discount_amount": max_discount_amount,
        "max_bargain_rounds": max_bargain_rounds, "custom_prompts": custom_prompts,
    }
    updates = {k: v for k, v in updates.items() if v is not None}
    if not updates:
        _error(ctx, "Nothing to set. Pass e.g. --model / --api-key / --enabled."); ctx.exit(1); return
    api = _resolve_api(obj)
    try:
        cur = api.get(f"/ai-reply-settings/{cookie_id}")
        merged = _merge_ai(cur, updates)
        data = api.put(f"/ai-reply-settings/{cookie_id}", json_body=merged)
    except backend.BackendError as e:
        _error(ctx, str(e)); ctx.exit(1); return
    _emit(ctx, {"ok": True, "cookie_id": cookie_id, "ai_settings": merged, "result": data},
          lambda o, p: _skin(o).success(f"AI settings updated for {p['cookie_id']}"))


@reply_ai.command("test")
@click.argument("cookie_id")
@click.option("--message", "-m", "message", required=True)
@click.pass_context
def reply_ai_test(ctx, cookie_id, message):
    """Test the AI reply for a message."""
    obj: Obj = ctx.obj
    api = _resolve_api(obj)
    try:
        data = api.post(f"/ai-reply-test/{cookie_id}", json_body={"message": message})
    except backend.BackendError as e:
        _error(ctx, str(e)); ctx.exit(1); return
    _emit(ctx, {"ok": True, "cookie_id": cookie_id, "message": message, "reply": data})


# ────────────────────────────────────────────────────────────────────────────
# shipping (cards + delivery rules)
# ────────────────────────────────────────────────────────────────────────────
@cli.group()
def shipping():
    """Shipping: cards / delivery rules."""


@shipping.command("cards")
@click.option("--live", is_flag=True)
@click.pass_context
def shipping_cards(ctx, live):
    _read_dispatch(ctx, live=live, api_path="/cards", rows_key="cards",
                   db_fn=lambda db: db.query("cards",
                       columns=["id", "name", "type", "enabled", "delay_seconds", "is_multi_spec"],
                       order="id DESC", limit=200))


@shipping.command("rules")
@click.option("--live", is_flag=True)
@click.pass_context
def shipping_rules(ctx, live):
    _read_dispatch(ctx, live=live, api_path="/delivery-rules", rows_key="rules",
                   db_fn=lambda db: db.query("delivery_rules",
                       columns=["id", "keyword", "card_id", "delivery_count", "enabled", "delivery_times"],
                       order="id DESC", limit=200))


# ────────────────────────────────────────────────────────────────────────────
# items
# ────────────────────────────────────────────────────────────────────────────
@cli.group()
def items():
    """Products/items."""


@items.command("list")
@click.option("--cookie-id", default=None)
@click.option("--live", is_flag=True)
@click.pass_context
def items_list(ctx, cookie_id, live):
    api_path = f"/items/cookie/{cookie_id}" if cookie_id else "/items"

    def _db_items(db: Database):
        sql = ("SELECT cookie_id, item_id, item_title, item_price, is_multi_spec "
               "FROM item_info")
        if cookie_id:
            return db.raw_query(sql + " WHERE cookie_id = ? ORDER BY created_at DESC LIMIT 200",
                                [cookie_id])
        return db.raw_query(sql + " ORDER BY created_at DESC LIMIT 200")

    _read_dispatch(ctx, live=live, api_path=api_path, rows_key="items", db_fn=_db_items)


# ────────────────────────────────────────────────────────────────────────────
# db (direct SQLite introspection — read-only)
# ────────────────────────────────────────────────────────────────────────────
@cli.group()
def db():
    """Direct read-only SQLite introspection (offline)."""


@db.command("tables")
@click.pass_context
def db_tables(ctx):
    obj: Obj = ctx.obj
    try:
        d = _resolve_db(obj)
        tables = d.tables()
    except (DatabaseError, click.ClickException) as e:
        _error(ctx, str(e)); ctx.exit(1); return
    _emit(ctx, {"ok": True, "db_path": d.path, "count": len(tables), "tables": tables},
          lambda o, p: (_skin(o).info(f"DB: {p['db_path']}"),
                        _skin(o).table(["table"], [[t] for t in p["tables"]])))


@db.command("schema")
@click.argument("table")
@click.pass_context
def db_schema(ctx, table):
    obj: Obj = ctx.obj
    try:
        d = _resolve_db(obj)
        cols = d.columns(table)
    except (DatabaseError, click.ClickException) as e:
        _error(ctx, str(e)); ctx.exit(1); return
    _emit(ctx, {"ok": True, "table": table, "columns": cols},
          lambda o, p: _skin(o).table(["column"], [[c] for c in p["columns"]]))


@db.command("count")
@click.argument("table")
@click.pass_context
def db_count(ctx, table):
    obj: Obj = ctx.obj
    try:
        d = _resolve_db(obj)
        n = d.count(table)
    except (DatabaseError, click.ClickException) as e:
        _error(ctx, str(e)); ctx.exit(1); return
    _emit(ctx, {"ok": True, "table": table, "count": n},
          lambda o, p: _skin(o).status("count", str(p["count"])))


@db.command("query")
@click.argument("sql")
@click.option("--limit", default=100, show_default=True, type=int)
@click.pass_context
def db_query(ctx, sql, limit):
    """Run an arbitrary read-only SQL (SELECT/WITH/PRAGMA)."""
    obj: Obj = ctx.obj
    try:
        d = _resolve_db(obj)
        rows = d.raw_query(sql)
    except (DatabaseError, click.ClickException) as e:
        _error(ctx, str(e)); ctx.exit(1); return
    rows = rows[:limit]
    _emit(ctx, {"ok": True, "count": len(rows), "rows": rows},
          lambda o, p: click.echo(_json.dumps(p["rows"], ensure_ascii=False, indent=2, default=str)))


# ────────────────────────────────────────────────────────────────────────────
# backup
# ────────────────────────────────────────────────────────────────────────────
@cli.group()
def backup():
    """Backup export/import via the running server."""


@backup.command("export")
@click.option("-o", "--out", "out", type=str, default=None, help="Write JSON to file")
@click.pass_context
def backup_export(ctx, out):
    obj: Obj = ctx.obj
    api = _resolve_api(obj)
    try:
        data = api.get("/backup/export")
    except backend.BackendError as e:
        _error(ctx, str(e)); ctx.exit(1); return
    if out:
        with open(out, "w", encoding="utf-8") as f:
            _json.dump(data, f, ensure_ascii=False, indent=2)
    _emit(ctx, {"ok": True, "saved_to": out, "backup": None if out else data},
          lambda o, p: _skin(o).success(f"Exported{(' -> '+p['saved_to']) if p['saved_to'] else ''}"))


@backup.command("import")
@click.argument("path", type=click.Path(exists=True))
@click.pass_context
def backup_import(ctx, path):
    obj: Obj = ctx.obj
    api = _resolve_api(obj)
    try:
        with open(path, "r", encoding="utf-8") as f:
            payload = _json.load(f)
        data = api.post("/backup/import", json_body=payload)
    except (backend.BackendError, OSError, ValueError) as e:
        _error(ctx, str(e)); ctx.exit(1); return
    _emit(ctx, {"ok": True, "result": data},
          lambda o, p: _skin(o).success("Backup imported."))


# ────────────────────────────────────────────────────────────────────────────
# session
# ────────────────────────────────────────────────────────────────────────────
@cli.group()
def session():
    """Harness session: status / undo / redo / history."""


@session.command("status")
@click.pass_context
def session_status(ctx):
    obj: Obj = ctx.obj
    st = obj.session.status()
    _emit(ctx, {"ok": True, **st},
          lambda o, p: _skin(o).status_block({k: str(v) for k, v in p.items() if k != "ok"}))


@session.command("undo")
@click.pass_context
def session_undo(ctx):
    obj: Obj = ctx.obj
    ok = obj.session.undo()
    _emit(ctx, {"ok": ok, **obj.session.status()},
          lambda o, p: _skin(o).success("Undid." if p["ok"] else "Nothing to undo."))


@session.command("redo")
@click.pass_context
def session_redo(ctx):
    obj: Obj = ctx.obj
    ok = obj.session.redo()
    _emit(ctx, {"ok": ok, **obj.session.status()},
          lambda o, p: _skin(o).success("Redid." if p["ok"] else "Nothing to redo."))


@session.command("history")
@click.pass_context
def session_history(ctx):
    obj: Obj = ctx.obj
    h = obj.session.history()
    _emit(ctx, {"ok": True, **h},
          lambda o, p: _skin(o).status_block({k: str(v) for k, v in p.items() if k != "ok"}))


# ────────────────────────────────────────────────────────────────────────────
# REPL
# ────────────────────────────────────────────────────────────────────────────
# ────────────────────────────────────────────────────────────────────────────
# poll + image helpers
# ────────────────────────────────────────────────────────────────────────────
def _poll(check_fn, timeout, interval,
          done_values=("success", "already_processed", "failed", "error", "cancelled")):
    """Poll check_fn() every `interval` up to `timeout` s; stop when status in done_values."""
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() <= deadline:
        try:
            last = check_fn()
        except backend.BackendError as e:
            last = {"status": "error", "message": str(e)}
        status = last.get("status") if isinstance(last, dict) else None
        if status in done_values:
            return last
        time.sleep(interval)
    return last


def _extract_image(resp):
    """Find a base64 image string in an API response (several key conventions)."""
    if not isinstance(resp, dict):
        return None
    for k in ("qr_image", "image", "qr_code", "qrcode", "captcha_image", "data", "qr_base64"):
        v = resp.get(k)
        if isinstance(v, str) and len(v) > 32:
            return v
    return None


def _save_b64_image(value, path):
    """Decode a base64 (optionally data-URI) image and write it. Returns path or None."""
    if not value:
        return None
    data = value.split(",", 1)[1] if value.startswith("data:") else value
    try:
        raw = base64.b64decode(data)
    except Exception:
        return None
    parent = os.path.dirname(os.path.abspath(path)) or "."
    os.makedirs(parent, exist_ok=True)
    with open(path, "wb") as f:
        f.write(raw)
    return path


# ────────────────────────────────────────────────────────────────────────────
# users (platform auth / registration)
# ────────────────────────────────────────────────────────────────────────────
@cli.group()
def users():
    """Platform users: register / login / send-code / captcha / verify."""


@users.command("login")
@click.option("--username", required=True)
@click.option("--password", required=True)
@click.option("--verification-code", "verification_code", default=None, help="Email code (email+code login)")
@click.pass_context
def users_login(ctx, username, password, verification_code):
    """Platform login (POST /login); stores the token in the active project."""
    obj: Obj = ctx.obj
    if not obj.session.has_project():
        _error(ctx, "No active project. Run: project new first."); ctx.exit(1); return
    api = _resolve_api(obj)
    try:
        data = api.login(username, password, verification_code)
    except backend.BackendError as e:
        _error(ctx, str(e)); ctx.exit(1); return
    obj.session.begin_mutation()
    obj.session.project.set_server(token=api.token, username=username)
    obj.session.mark_modified()
    _emit(ctx, {"ok": True, "username": username, "user_id": data.get("user_id"),
                "is_admin": data.get("is_admin"), "has_token": bool(api.token)},
          lambda o, p: _skin(o).success(f"Logged in as {p['username']} (token stored)"))


@users.command("register")
@click.option("--username", required=True)
@click.option("--email", required=True)
@click.option("--password", required=True)
@click.option("--verification-code", "verification_code", required=True,
              help="Email code obtained via `users send-code`")
@click.pass_context
def users_register(ctx, username, email, password, verification_code):
    """Register a platform user (POST /register)."""
    obj: Obj = ctx.obj
    api = _resolve_api(obj)
    try:
        data = api.post("/register", json_body={
            "username": username, "email": email, "password": password,
            "verification_code": verification_code,
        }, auth=False)
    except backend.BackendError as e:
        _error(ctx, str(e)); ctx.exit(1); return
    _emit(ctx, {"ok": True, "username": username, "result": data},
          lambda o, p: _skin(o).success(f"Registered {p['username']}"))


@users.command("send-code")
@click.option("--email", required=True)
@click.option("--session-id", "session_id", default=None)
@click.option("--type", "code_type", type=click.Choice(["register", "login"]), default="register", show_default=True)
@click.pass_context
def users_send_code(ctx, email, session_id, code_type):
    """Send an email verification code (POST /send-verification-code)."""
    obj: Obj = ctx.obj
    api = _resolve_api(obj)
    body = {"email": email, "type": code_type}
    if session_id:
        body["session_id"] = session_id
    try:
        data = api.post("/send-verification-code", json_body=body, auth=False)
    except backend.BackendError as e:
        _error(ctx, str(e)); ctx.exit(1); return
    _emit(ctx, {"ok": True, "email": email, "result": data},
          lambda o, p: _skin(o).success(f"Verification code sent to {p['email']}"))


@users.command("captcha")
@click.option("--session-id", "session_id", required=True)
@click.option("--out", "out", default=None, help="Path to save the captcha PNG")
@click.pass_context
def users_captcha(ctx, session_id, out):
    """Fetch a captcha image (POST /generate-captcha) and save it to view."""
    obj: Obj = ctx.obj
    api = _resolve_api(obj)
    try:
        data = api.post("/generate-captcha", json_body={"session_id": session_id}, auth=False)
    except backend.BackendError as e:
        _error(ctx, str(e)); ctx.exit(1); return
    img = data.get("captcha_image") if isinstance(data, dict) else None
    path = _save_b64_image(img, out or os.path.join(os.getcwd(), f"captcha-{session_id}.png")) if img else None
    _emit(ctx, {"ok": bool(path), "session_id": session_id, "captcha_image": path, "result": data},
          lambda o, p: (_skin(o).success(f"Captcha saved: {p['captcha_image']}") if p.get("captcha_image")
                        else _skin(o).warning("No captcha image in response")))


@users.command("verify")
@click.pass_context
def users_verify(ctx):
    """Check current auth status (GET /verify)."""
    obj: Obj = ctx.obj
    api = _resolve_api(obj)
    try:
        data = api.get("/verify")
    except backend.BackendError as e:
        _error(ctx, str(e)); ctx.exit(1); return
    _emit(ctx, {"ok": True, "auth": data},
          lambda o, p: _skin(o).status_block(
              _flatten(p["auth"]) if isinstance(p["auth"], dict) else {"auth": str(p["auth"])}))


# ────────────────────────────────────────────────────────────────────────────
# cookies: QR + password login (acquire a Xianyu account cookie)
# ────────────────────────────────────────────────────────────────────────────
@cookies.command("qr-login")
@click.option("--out", "out", default=None, help="Path to save the QR image PNG")
@click.option("--timeout", default=180, show_default=True, type=int, help="Poll timeout (s)")
@click.option("--interval", default=3, show_default=True, type=int, help="Poll interval (s)")
@click.option("--no-poll", is_flag=True, help="Only generate + save the QR, don't poll")
@click.pass_context
def cookies_qr_login(ctx, out, timeout, interval, no_poll):
    """Acquire a Xianyu account cookie by QR scan (requires platform login first)."""
    obj: Obj = ctx.obj
    api = _resolve_api(obj)
    try:
        gen = api.post("/qr-login/generate", json_body={})
    except backend.BackendError as e:
        _error(ctx, str(e)); ctx.exit(1); return
    session_id = gen.get("session_id") if isinstance(gen, dict) else None
    img_path = _save_b64_image(
        _extract_image(gen),
        out or os.path.join(os.getcwd(), f"xianyu-qr-{session_id or 'session'}.png"))
    if no_poll or not session_id:
        _emit(ctx, {"ok": True, "session_id": session_id, "qr_image": img_path, "generate": gen},
              lambda o, p: (_skin(o).success(f"QR saved: {p['qr_image']}"),
                            _skin(o).info(f"session_id={p['session_id']} (scan, then re-run without --no-poll)")))
        return
    if not img_path:
        _skin(obj).warning("No QR image field in response; inspect the JSON for a URL.")
    _skin(obj).info(f"Scan the QR (saved to {img_path}); waiting up to {timeout}s...")
    final = _poll(lambda: api.get(f"/qr-login/check/{session_id}"), timeout, interval)
    status = (final or {}).get("status") if isinstance(final, dict) else None
    ok = status in ("success", "already_processed")
    payload = {"ok": ok, "session_id": session_id, "qr_image": img_path, "status": status, "result": final}
    if obj.use_json:
        click.echo(_json.dumps(payload, ensure_ascii=False, indent=2, default=str)); return
    if ok:
        _skin(obj).success(f"QR login complete (status={status}); cookie persisted on the server.")
    else:
        _skin(obj).error(f"QR login did not complete (status={status}).")


@cookies.command("password-login")
@click.option("--account-id", "account_id", required=True, help="Xianyu cookie_id label")
@click.option("--account", "account", required=True, help="Xianyu account (phone/username)")
@click.option("--password", "password", required=True)
@click.option("--show-browser", "show_browser", is_flag=True, help="Launch a visible browser (default headless)")
@click.option("--timeout", default=300, show_default=True, type=int, help="Poll timeout (s)")
@click.option("--interval", default=5, show_default=True, type=int)
@click.pass_context
def cookies_password_login(ctx, account_id, account, password, show_browser, timeout, interval):
    """Acquire a Xianyu account cookie by username+password (Playwright-driven)."""
    obj: Obj = ctx.obj
    api = _resolve_api(obj)
    try:
        start = api.post("/password-login", json_body={
            "account_id": account_id, "account": account, "password": password,
            "show_browser": show_browser,
        })
    except backend.BackendError as e:
        _error(ctx, str(e)); ctx.exit(1); return
    session_id = start.get("session_id") if isinstance(start, dict) else None
    if not session_id:
        _emit(ctx, {"ok": False, "result": start},
              lambda o, p: _skin(o).error("No session_id returned")); return
    _skin(obj).info(f"Password login started (session_id={session_id}); polling up to {timeout}s...")
    final = _poll(lambda: api.get(f"/password-login/check/{session_id}"), timeout, interval)
    status = (final or {}).get("status") if isinstance(final, dict) else None
    payload = {"ok": status == "success", "session_id": session_id, "status": status, "result": final}
    if obj.use_json:
        click.echo(_json.dumps(payload, ensure_ascii=False, indent=2, default=str)); return
    if status == "success":
        _skin(obj).success("Password login complete; cookie persisted on the server.")
    else:
        _skin(obj).error(f"Password login did not complete (status={status}).")


# ────────────────────────────────────────────────────────────────────────────
# items: delete + sync (sync = pull existing listings; NOT new-listing 上架)
# ────────────────────────────────────────────────────────────────────────────
@items.command("delete")
@click.argument("cookie_id")
@click.option("--item-id", "item_ids", required=True, multiple=True, help="Item id(s); repeatable for batch")
@click.pass_context
def items_delete(ctx, cookie_id, item_ids):
    """Delete item info (single or batch)."""
    obj: Obj = ctx.obj
    api = _resolve_api(obj)
    try:
        if len(item_ids) == 1:
            data = api.delete(f"/items/{cookie_id}/{item_ids[0]}")
        else:
            data = api.delete("/items/batch",
                              json_body={"items": [{"cookie_id": cookie_id, "item_id": i} for i in item_ids]})
    except backend.BackendError as e:
        _error(ctx, str(e)); ctx.exit(1); return
    _emit(ctx, {"ok": True, "cookie_id": cookie_id, "deleted": list(item_ids), "result": data},
          lambda o, p: _skin(o).success(f"Deleted {len(p['deleted'])} item(s)"))


@items.command("sync")
@click.option("--cookie-id", "cookie_id", default=None, help="Limit to one account")
@click.pass_context
def items_sync(ctx, cookie_id):
    """Sync (pull) existing Xianyu listings into the local DB.

    This is the platform's item capability — it pulls items ALREADY listed on
    Xianyu into local management. It does NOT publish new listings (上架 of a
    brand-new product must be done in the Xianyu app; this platform only
    manages/auto-replies to existing items).
    """
    obj: Obj = ctx.obj
    api = _resolve_api(obj)
    body = {"cookie_id": cookie_id} if cookie_id else {}
    try:
        data = api.post("/items/get-all-from-account", json_body=body)
    except backend.BackendError as e:
        _error(ctx, str(e)); ctx.exit(1); return
    _emit(ctx, {"ok": True, "synced": True, "result": data},
          lambda o, p: _skin(o).success("Item sync requested."))


# ────────────────────────────────────────────────────────────────────────────
# orders: delete
# ────────────────────────────────────────────────────────────────────────────
@orders.command("delete")
@click.argument("order_id")
@click.pass_context
def orders_delete(ctx, order_id):
    """Delete an order (local record)."""
    obj: Obj = ctx.obj
    api = _resolve_api(obj)
    try:
        data = api.delete(f"/api/orders/{order_id}")
    except backend.BackendError as e:
        _error(ctx, str(e)); ctx.exit(1); return
    _emit(ctx, {"ok": True, "order_id": order_id, "result": data},
          lambda o, p: _skin(o).success(f"Deleted order {p['order_id']}"))


@cli.command()
@click.argument("project_path", required=False)
@click.pass_context
def repl(ctx, project_path):
    """Interactive REPL (default when no subcommand is given)."""
    global _REPL_MODE
    _REPL_MODE = True
    obj: Obj = ctx.obj

    if project_path and not obj.session.has_project():
        try:
            obj.session.open_project(project_path)
        except ProjectError as e:
            _skin(obj).error(str(e))

    skin = _skin(obj)
    skin.print_banner()
    pt = skin.create_prompt_session()

    commands = {
        "project new/open/save/info": "harness project lifecycle",
        "config get/set/list": "read/edit global_config.yml",
        "users register/login/send-code/captcha/verify": "platform accounts (register+verify)",
        "server status/health/start/stop/login/logs": "control the real backend",
        "cookies list/add/remove/enable/disable/remark/auto-confirm": "manage accounts",
        "cookies qr-login / password-login": "acquire a Xianyu cookie (QR scan / user+password)",
        "orders list/get/refresh/ship/delete/analytics/status-codes": "manage orders",
        "reply keywords list/add/remove": "keyword→reply rules",
        "reply default get/set · reply item get/set/delete": "default & per-item replies",
        "reply ai get/set/test": "AI model config + test",
        "shipping cards/rules": "shipping setup",
        "items list/delete/sync": "products (sync pulls existing listings)",
        "db tables/schema/count/query": "direct read-only SQLite",
        "backup export/import": "backup via server",
        "session status/undo/redo/history": "harness session",
        "help": "show this help",
        "quit / exit": "leave the REPL",
    }

    while True:
        try:
            raw = skin.get_input(pt, project_name=os.path.basename(obj.session.project.path) if obj.session.has_project() else "",
                                 modified=obj.session._modified)
        except (EOFError, KeyboardInterrupt):
            skin.print_goodbye()
            break
        if not raw:
            continue
        if raw.strip().lower() in ("quit", "exit", "q"):
            skin.print_goodbye()
            break
        if raw.strip().lower() in ("help", "?", "h"):
            skin.help(commands)
            continue
        try:
            args = shlex.split(raw)
        except ValueError as e:
            skin.error(f"Parse error: {e}")
            continue
        try:
            cli.main(args, prog_name=f"cli-anything-{SOFTWARE}", standalone_mode=False)
        except click.exceptions.UsageError as e:
            e.show()
        except click.ClickException as e:
            e.show()
        except SystemExit:
            pass
        except backend.BackendError as e:
            skin.error(str(e))
        except Exception as e:  # pragma: no cover - REPL safety net
            skin.error(f"{type(e).__name__}: {e}")


# ────────────────────────────────────────────────────────────────────────────
# Helpers for rendering
# ────────────────────────────────────────────────────────────────────────────
def _flatten(d: Dict[str, Any], prefix: str = "") -> Dict[str, str]:
    out: Dict[str, str] = {}
    for k, v in d.items():
        key = f"{prefix}.{k}" if prefix else k
        if isinstance(v, dict):
            out.update(_flatten(v, key))
        else:
            out[key] = str(v)
    return out


# ────────────────────────────────────────────────────────────────────────────
# Entry point
# ────────────────────────────────────────────────────────────────────────────
def main(argv: Optional[List[str]] = None) -> int:
    """Console-script entry point."""
    try:
        cli.main(args=argv, prog_name=f"cli-anything-{SOFTWARE}", standalone_mode=True)
        return 0
    except click.exceptions.Abort:
        return 130
    except SystemExit as e:
        return int(e.code) if isinstance(e.code, int) else 1


if __name__ == "__main__":
    sys.exit(main())
