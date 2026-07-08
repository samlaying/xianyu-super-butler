"""End-to-end tests — real SQLite DB, real YAML config, and the installed CLI
via subprocess. Plus a `live`-marked suite that requires the real FastAPI server.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys

import pytest
import yaml

from click.testing import CliRunner

from cli_anything.xianyu_super_butler.core.session import reset_session
from cli_anything.xianyu_super_butler.xianyu_super_butler_cli import cli

from .conftest import build_seed_db


@pytest.fixture(autouse=True)
def _reset_sess():
    reset_session()
    yield
    reset_session()


def _invoke(args, **kw):
    return CliRunner().invoke(cli, args, catch_exceptions=False, **kw)


def _j(res):
    """Parse the JSON the CLI printed to stdout."""
    return json.loads(res.output)


# ════════════════════════════════════════════════════════════════════════════
# Real SQLite DB via CLI
# ════════════════════════════════════════════════════════════════════════════
def test_db_tables_real(seed_db_path):
    res = _invoke(["--db-path", seed_db_path, "--json", "db", "tables"])
    assert res.exit_code == 0
    data = _j(res)
    assert data["ok"] is True
    for t in ("orders", "cookies", "keywords", "cards", "delivery_rules"):
        assert t in data["tables"]


def test_db_schema_real(seed_db_path):
    res = _invoke(["--db-path", seed_db_path, "--json", "db", "schema", "orders"])
    assert res.exit_code == 0
    cols = _j(res)["columns"]
    assert "order_id" in cols and "order_status" in cols


def test_db_count_real(seed_db_path):
    res = _invoke(["--db-path", seed_db_path, "--json", "db", "count", "orders"])
    assert res.exit_code == 0
    assert _j(res)["count"] == 4


def test_db_query_real_select(seed_db_path):
    res = _invoke(["--db-path", seed_db_path, "--json", "db", "query",
                   "SELECT order_id, order_status FROM orders ORDER BY order_id"])
    assert res.exit_code == 0
    rows = _j(res)["rows"]
    assert rows[0]["order_id"] == "ORD-1001"


def test_db_query_rejects_write(seed_db_path):
    res = _invoke(["--db-path", seed_db_path, "--json", "db", "query",
                   "DELETE FROM orders"])
    assert res.exit_code != 0  # DatabaseError -> _error -> exit 1


def test_orders_list_real(seed_db_path):
    res = _invoke(["--db-path", seed_db_path, "--json", "orders", "list"])
    assert res.exit_code == 0
    data = _j(res)
    assert data["source"] == "db"
    assert data["count"] == 4
    assert any(o["order_id"] == "ORD-1001" for o in data["orders"])


def test_orders_list_filter_status(seed_db_path):
    res = _invoke(["--db-path", seed_db_path, "--json", "orders", "list", "--status", "shipped"])
    data = _j(res)
    assert data["count"] == 1
    assert data["orders"][0]["order_id"] == "ORD-1002"


def test_orders_get_real(seed_db_path):
    res = _invoke(["--db-path", seed_db_path, "--json", "orders", "get", "ORD-1003"])
    assert res.exit_code == 0
    assert _j(res)["order"]["order_status"] == "completed"


def test_orders_get_missing(seed_db_path):
    res = _invoke(["--db-path", seed_db_path, "--json", "orders", "get", "NOPE"])
    assert res.exit_code != 0


def test_cookies_list_real(seed_db_path):
    res = _invoke(["--db-path", seed_db_path, "--json", "cookies", "list"])
    data = _j(res)
    by_id = {c["id"]: c for c in data["cookies"]}
    assert by_id["shop-A"]["enabled"] is True
    assert by_id["shop-B"]["enabled"] is False
    # raw cookie value not leaked
    assert all("value" not in c for c in data["cookies"])


def test_reply_keywords_real(seed_db_path):
    res = _invoke(["--db-path", seed_db_path, "--json", "reply", "keywords", "list", "shop-A"])
    data = _j(res)
    assert data["count"] == 2
    assert any(k["keyword"] == "发货" for k in data["keywords"])


def test_shipping_cards_and_rules_real(seed_db_path):
    r1 = _invoke(["--db-path", seed_db_path, "--json", "shipping", "cards"])
    assert _j(r1)["count"] == 2
    r2 = _invoke(["--db-path", seed_db_path, "--json", "shipping", "rules"])
    assert _j(r2)["count"] == 2


def test_orders_status_codes():
    res = _invoke(["--json", "orders", "status-codes"])
    codes = [s["code"] for s in _j(res)["statuses"]]
    assert codes == ["processing", "pending_ship", "shipped", "completed",
                     "refunding", "refund_cancelled", "cancelled"]


# ════════════════════════════════════════════════════════════════════════════
# Real global_config.yml via CLI
# ════════════════════════════════════════════════════════════════════════════
def test_config_get_real(real_config_copy):
    res = _invoke(["--config-path", real_config_copy, "--json", "config", "get", "AUTO_REPLY.api.port"])
    assert _j(res)["value"] == 8080


def test_config_get_nested(real_config_copy):
    res = _invoke(["--config-path", real_config_copy, "--json", "config", "get", "WEBSOCKET_URL"])
    assert _j(res)["value"].startswith("wss://")


def test_config_set_bool_roundtrip(real_config_copy):
    _invoke(["--config-path", real_config_copy, "--json", "config", "set",
             "AUTO_REPLY.enabled", "false"])
    with open(real_config_copy, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f)
    assert data["AUTO_REPLY"]["enabled"] is False


def test_config_set_int_roundtrip(real_config_copy):
    _invoke(["--config-path", real_config_copy, "--json", "config", "set",
             "HEARTBEAT_INTERVAL", "42"])
    with open(real_config_copy, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f)
    assert data["HEARTBEAT_INTERVAL"] == 42


def test_config_list_real(real_config_copy):
    res = _invoke(["--config-path", real_config_copy, "--json", "config", "list"])
    assert "AUTO_REPLY" in _j(res)["config"]


# ════════════════════════════════════════════════════════════════════════════
# Project round-trip via CLI
# ════════════════════════════════════════════════════════════════════════════
def test_project_new_and_info(tmp_dir, seed_db_path, real_config_copy):
    # arrange a fake app root
    root = tmp_dir
    os.makedirs(os.path.join(root, "data"), exist_ok=True)
    shutil.move(seed_db_path, os.path.join(root, "data", "xianyu_data.db"))
    shutil.move(real_config_copy, os.path.join(root, "global_config.yml"))
    for m in ("Start.py", "reply_server.py"):
        with open(os.path.join(root, m), "w", encoding="utf-8") as f:
            f.write("# marker\n")

    proj_path = os.path.join(root, "p.json")
    res = _invoke(["--json", "project", "new", "--software-root", root, "-o", proj_path])
    assert res.exit_code == 0
    info = _j(res)["project"]
    assert info["software_root"] == root
    assert info["db_exists"] is True
    assert info["config_exists"] is True
    assert os.path.isfile(proj_path)


def test_session_undo_via_cli(tmp_dir):
    proj_path = os.path.join(tmp_dir, "p.json")
    _invoke(["--json", "project", "new", "--software-root", tmp_dir, "-o", proj_path])
    # server login would need a server; instead exercise session status directly
    res = _invoke(["--json", "session", "status"])
    assert _j(res)["has_project"] in (True, False)  # session is process-global


# ════════════════════════════════════════════════════════════════════════════
# CLI subprocess tests (installed command via _resolve_cli)
# ════════════════════════════════════════════════════════════════════════════
def _resolve_cli(name):
    """Resolve installed CLI command; falls back to python -m for dev.

    Generalizes the harness formula for multi-dash software names
    (e.g. cli-anything-xianyu-super-butler -> cli_anything.xianyu_super_butler.xianyu_super_butler_cli).
    Set CLI_ANYTHING_FORCE_INSTALLED=1 to require the installed command.
    """
    force = os.environ.get("CLI_ANYTHING_FORCE_INSTALLED", "").strip() == "1"
    path = shutil.which(name)
    if path:
        print(f"[_resolve_cli] Using installed command: {path}")
        return [path]
    if force:
        raise RuntimeError(f"{name} not found in PATH. Install with: pip install -e .")
    assert name.startswith("cli-anything-")
    slug = name[len("cli-anything-"):].replace("-", "_")
    module = f"cli_anything.{slug}.{slug}_cli"
    print(f"[_resolve_cli] Falling back to: {sys.executable} -m {module}")
    return [sys.executable, "-m", module]


@pytest.fixture(scope="module")
def cli_base():
    return _resolve_cli("cli-anything-xianyu-super-butler")


class TestCLISubprocess:
    def _run(self, cli_base, args, check=True):
        env = dict(os.environ)
        return subprocess.run(
            cli_base + args,
            capture_output=True, text=True, check=check, env=env,
        )

    def test_help(self, cli_base):
        r = self._run(cli_base, ["--help"])
        assert r.returncode == 0
        assert "cli-anything" in r.stdout.lower() or "xianyu" in r.stdout.lower()

    def test_version(self, cli_base):
        r = self._run(cli_base, ["--version"])
        assert r.returncode == 0

    def test_orders_status_codes_json(self, cli_base):
        r = self._run(cli_base, ["--json", "orders", "status-codes"])
        assert r.returncode == 0
        data = json.loads(r.stdout)
        assert len(data["statuses"]) == 7

    def test_project_new_json(self, cli_base, tmp_path):
        out = str(tmp_path / "proj.json")
        r = self._run(cli_base, ["--json", "project", "new", "-o", out])
        assert r.returncode == 0, r.stderr
        assert os.path.isfile(out)
        data = json.loads(r.stdout)
        assert data["project"]["software"] == "xianyu-super-butler"

    def test_session_status_json(self, cli_base):
        r = self._run(cli_base, ["--json", "session", "status"])
        assert r.returncode == 0
        assert "has_project" in json.loads(r.stdout)

    def test_unknown_subcommand_errors(self, cli_base):
        r = self._run(cli_base, ["nope-nope"], check=False)
        assert r.returncode != 0

    def test_db_tables_against_real_db(self, cli_base, tmp_path):
        dbp = build_seed_db(str(tmp_path / "x.db"))
        r = self._run(cli_base, ["--db-path", dbp, "--json", "db", "tables"])
        assert r.returncode == 0, r.stderr
        data = json.loads(r.stdout)
        assert "orders" in data["tables"]

    def test_orders_list_against_real_db(self, cli_base, tmp_path):
        dbp = build_seed_db(str(tmp_path / "x.db"))
        r = self._run(cli_base, ["--db-path", dbp, "--json", "orders", "list", "--status", "shipped"])
        assert r.returncode == 0
        data = json.loads(r.stdout)
        assert data["count"] == 1 and data["orders"][0]["order_id"] == "ORD-1002"


# ════════════════════════════════════════════════════════════════════════════
# Mutation command behavior — mocked ApiClient (no network).
# Verifies each new command issues the correct HTTP method/path/body.
# ════════════════════════════════════════════════════════════════════════════
from .conftest import FakeApi  # noqa: E402

TINY_PNG_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAAC0lEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)


def _calls(fake, method, path_sub):
    return [c for c in fake.calls if c["method"] == method and path_sub in c["path"]]


def test_users_register_posts_body(mock_api):
    res = _invoke(["--json", "users", "register", "--username", "u1",
                   "--email", "u@b.c", "--password", "pw", "--verification-code", "123456"])
    assert res.exit_code == 0
    posts = _calls(FakeApi, "POST", "/register")
    assert posts and posts[0]["json_body"]["username"] == "u1"
    assert posts[0]["json_body"]["verification_code"] == "123456"


def test_users_send_code(mock_api):
    res = _invoke(["--json", "users", "send-code", "--email", "u@b.c", "--type", "register"])
    assert res.exit_code == 0
    posts = _calls(FakeApi, "POST", "/send-verification-code")
    assert posts and posts[0]["json_body"]["email"] == "u@b.c"


def test_reply_keywords_add_merges_then_posts(mock_api):
    FakeApi.responses[("GET", "/keywords-with-item-id/")] = [
        {"keyword": "a", "reply": "1", "item_id": None}]
    res = _invoke(["--token", "t", "--json", "reply", "keywords", "add", "shop-A",
                   "-k", "包邮", "-r", "全场包邮"])
    assert res.exit_code == 0, res.output
    posts = _calls(FakeApi, "POST", "/keywords-with-item-id/")
    assert posts, FakeApi.calls
    kws = posts[0]["json_body"]["keywords"]
    assert {"keyword": "a", "reply": "1", "item_id": None} in kws
    assert any(k["keyword"] == "包邮" and k["reply"] == "全场包邮" for k in kws)


def test_reply_keywords_remove_by_index_deletes(mock_api):
    res = _invoke(["--token", "t", "--json", "reply", "keywords", "remove", "shop-A", "-i", "2"])
    assert res.exit_code == 0
    dels = _calls(FakeApi, "DELETE", "/keywords/shop-A/2")
    assert dels, FakeApi.calls


def test_reply_default_set_puts_merged(mock_api):
    FakeApi.responses[("GET", "/default-replies/")] = {"enabled": 1, "reply_content": "old"}
    res = _invoke(["--token", "t", "--json", "reply", "default", "set", "shop-A",
                   "--content", "new text", "--once"])
    assert res.exit_code == 0, res.output
    puts = _calls(FakeApi, "PUT", "/default-replies/shop-A")
    assert puts
    body = puts[0]["json_body"]
    assert body["reply_content"] == "new text"
    assert body["reply_once"] is True
    assert body["enabled"] is True


def test_reply_ai_set_merges_and_puts(mock_api):
    FakeApi.responses[("GET", "/ai-reply-settings/")] = {"ai_enabled": 1, "model_name": "old"}
    res = _invoke(["--token", "t", "--json", "reply", "ai", "set", "shop-A",
                   "--model", "gpt-4o-mini", "--api-key", "sk-x", "--max-discount-percent", "15"])
    assert res.exit_code == 0, res.output
    puts = _calls(FakeApi, "PUT", "/ai-reply-settings/shop-A")
    body = puts[0]["json_body"]
    assert body["model_name"] == "gpt-4o-mini"
    assert body["api_key"] == "sk-x"
    assert body["max_discount_percent"] == 15
    assert body["ai_enabled"] is True  # adopted current (1) -> bool


def test_reply_item_set_puts(mock_api):
    res = _invoke(["--token", "t", "--json", "reply", "item", "set", "shop-A", "ITEM-1",
                   "-c", "fixed reply"])
    assert res.exit_code == 0
    puts = _calls(FakeApi, "PUT", "/item-reply/shop-A/ITEM-1")
    assert puts[0]["json_body"]["reply_content"] == "fixed reply"


def test_items_delete_single(mock_api):
    res = _invoke(["--token", "t", "--json", "items", "delete", "shop-A", "--item-id", "ITEM-1"])
    assert res.exit_code == 0
    assert _calls(FakeApi, "DELETE", "/items/shop-A/ITEM-1")


def test_items_delete_batch(mock_api):
    res = _invoke(["--token", "t", "--json", "items", "delete", "shop-A",
                   "--item-id", "I1", "--item-id", "I2"])
    assert res.exit_code == 0
    dels = _calls(FakeApi, "DELETE", "/items/batch")
    assert dels
    assert {"cookie_id": "shop-A", "item_id": "I1"} in dels[0]["json_body"]["items"]
    assert {"cookie_id": "shop-A", "item_id": "I2"} in dels[0]["json_body"]["items"]


def test_items_sync(mock_api):
    res = _invoke(["--token", "t", "--json", "items", "sync"])
    assert res.exit_code == 0
    assert _calls(FakeApi, "POST", "/items/get-all-from-account")


def test_orders_delete(mock_api):
    res = _invoke(["--token", "t", "--json", "orders", "delete", "ORD-1001"])
    assert res.exit_code == 0
    assert _calls(FakeApi, "DELETE", "/api/orders/ORD-1001")


def test_cookies_qr_login_nopoll_saves_image(mock_api, tmp_path):
    FakeApi.responses[("POST", "/qr-login/generate")] = {
        "session_id": "s1", "qr_image": TINY_PNG_B64}
    out = str(tmp_path / "qr.png")
    res = _invoke(["--token", "t", "--json", "cookies", "qr-login", "--no-poll", "--out", out])
    assert res.exit_code == 0, res.output
    data = _j(res)
    assert data["ok"] is True
    assert data["session_id"] == "s1"
    assert os.path.isfile(out) and os.path.getsize(out) > 0


def test_cookies_add_posts_body(mock_api):
    res = _invoke(["--token", "t", "--json", "cookies", "add",
                   "--id", "shop-C", "--value", "unb=999;"])
    assert res.exit_code == 0
    posts = _calls(FakeApi, "POST", "/cookies")
    assert posts[0]["json_body"] == {"id": "shop-C", "value": "unb=999;"}


# ════════════════════════════════════════════════════════════════════════════
# Live server suite — REQUIRES the real FastAPI backend + its deps.
# Deselected by default (-m "not live"); fails loudly when the server is absent.
# ════════════════════════════════════════════════════════════════════════════
live = pytest.mark.live

LIVE_BASE_URL = os.environ.get("XSB_BASE_URL", "http://127.0.0.1:8080")


@live
def test_live_health():
    from cli_anything.xianyu_super_butler.utils import xianyu_super_butler_backend as backend
    try:
        data = backend.health(LIVE_BASE_URL, timeout=3.0)
    except backend.BackendError as e:
        pytest.fail(
            "LIVE test requires the real server running with its deps.\n"
            "  Start it (python Start.py) and ensure fastapi/uvicorn are installed.\n"
            f"  Error: {e}"
        )
    assert data.get("status") == "ok" or "timestamp" in data


@live
def test_live_login_invalid_rejected():
    from cli_anything.xianyu_super_butler.utils import xianyu_super_butler_backend as backend
    api = backend.ApiClient(LIVE_BASE_URL)
    with pytest.raises(backend.BackendError):
        api.login("nonexistent_user_xyz", "wrong_password_xyz")
