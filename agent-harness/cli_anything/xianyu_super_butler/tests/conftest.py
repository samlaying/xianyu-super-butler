"""Shared pytest fixtures.

Provides a tmp dir, a *real-schema* seeded SQLite DB (built from
``database.KNOWN_SCHEMA``), a copy of the app's real global_config.yml, and a
click ``CliRunner``.
"""

from __future__ import annotations

import os
import shutil
import sqlite3
import sys
import tempfile

import pytest

# Make the agent-harness package importable when tests run from source.
_HERE = os.path.dirname(os.path.abspath(__file__))
_HARNESS = os.path.abspath(os.path.join(_HERE, "..", ".."))
if _HARNESS not in sys.path:
    sys.path.insert(0, _HARNESS)

from cli_anything.xianyu_super_butler.core.database import KNOWN_SCHEMA  # noqa: E402


def pytest_configure(config):
    config.addinivalue_line(
        "markers", "live: requires the real FastAPI server + project deps"
    )


# ── FakeApi: records calls + returns canned responses (no network) ──────────
class FakeApi:
    """A drop-in mock for backend.ApiClient.

    Class-level state so multiple instances (one per `_resolve_api` call) share
    a single call log. `responses` maps (method, path_substring) -> value or
    callable(method, path, kwargs) -> value.
    """
    calls = []
    responses = {}

    def __init__(self, base_url="http://test", token="tok", timeout=10.0):
        self.base_url = base_url
        self.token = token

    @classmethod
    def _rec(cls, method, path, **kw):
        cls.calls.append({"method": method, "path": path, **kw})
        for (m, sub), resp in cls.responses.items():
            if m == method and sub in path:
                return resp(method, path, kw) if callable(resp) else resp
        return {"ok": True}

    def get(self, path, **kw):
        return self._rec("GET", path, **kw)

    def post(self, path, **kw):
        return self._rec("POST", path, **kw)

    def put(self, path, **kw):
        return self._rec("PUT", path, **kw)

    def delete(self, path, **kw):
        return self._rec("DELETE", path, **kw)

    def login(self, username, password, verification_code=None):
        cls = type(self)
        cls.calls.append({"method": "POST", "path": "/login",
                          "json_body": {"username": username}})
        return {"token": "fake-token", "user_id": 1, "is_admin": False,
                "username": username}


@pytest.fixture()
def mock_api(monkeypatch):
    from cli_anything.xianyu_super_butler.utils import xianyu_super_butler_backend as backend
    FakeApi.calls = []
    FakeApi.responses = {}
    monkeypatch.setattr(backend, "ApiClient", FakeApi)
    return FakeApi


@pytest.fixture()
def tmp_dir():
    d = tempfile.mkdtemp(prefix="xsb_test_")
    try:
        yield d
    finally:
        shutil.rmtree(d, ignore_errors=True)


# ── real-schema DB builder ──────────────────────────────────────────────────
def build_seed_db(path: str) -> str:
    """Create a SQLite DB with the real schema + realistic seed rows."""
    conn = sqlite3.connect(path)
    cur = conn.cursor()

    # users
    cur.execute(
        "CREATE TABLE users (id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT UNIQUE, "
        "email TEXT UNIQUE, password_hash TEXT, is_active INTEGER DEFAULT 1, "
        "created_at TEXT, updated_at TEXT)"
    )
    cur.execute(
        "INSERT INTO users (id, username, email, password_hash) VALUES (1, 'admin', 'a@b.c', 'x')"
    )

    # cookies
    cols = KNOWN_SCHEMA["cookies"]
    cur.execute(
        "CREATE TABLE cookies (" + ", ".join(
            f'"{c}" ' + ("TEXT" if c != "user_id" and c != "auto_confirm" and c != "pause_duration" and c != "show_browser" else
                 ("INTEGER" if c in ("user_id", "auto_confirm", "pause_duration", "show_browser") else "TEXT"))
            + (" PRIMARY KEY" if c == "id" else "")
            for c in cols
        ) + ")"
    )
    cur.execute(
        "INSERT INTO cookies (id, value, user_id, auto_confirm, remark, pause_duration, "
        "username, password, show_browser, created_at) "
        "VALUES ('shop-A', 'unb=111; cookie2=yy;', 1, 1, '主店', 10, NULL, NULL, 0, '2025-01-01 00:00:00'),"
        "('shop-B', 'unb=222; cookie2=zz;', 1, 0, '分店', 15, NULL, NULL, 0, '2025-01-02 00:00:00')"
    )

    # cookie_status
    cur.execute(
        "CREATE TABLE cookie_status (cookie_id TEXT PRIMARY KEY, enabled INTEGER, updated_at TEXT)"
    )
    cur.execute(
        "INSERT INTO cookie_status VALUES ('shop-A', 1, '2025-01-01'), ('shop-B', 0, '2025-01-02')"
    )

    # orders
    cur.execute(
        "CREATE TABLE orders (order_id TEXT PRIMARY KEY, item_id TEXT, buyer_id TEXT, "
        "spec_name TEXT, spec_value TEXT, quantity INTEGER, amount TEXT, order_status TEXT, "
        "cookie_id TEXT, is_bargain INTEGER DEFAULT 0, receiver_name TEXT, receiver_phone TEXT, "
        "receiver_address TEXT, version INTEGER DEFAULT 1, chat_id TEXT, system_shipped INTEGER DEFAULT 0, "
        "created_at TEXT, updated_at TEXT)"
    )
    cur.executemany(
        "INSERT INTO orders (order_id, item_id, buyer_id, spec_name, quantity, amount, "
        "order_status, cookie_id, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
        [
            ("ORD-1001", "ITEM-1", "BUYER-1", "红色", 1, "¥29.90", "pending_ship", "shop-A", "2025-02-01 10:00:00"),
            ("ORD-1002", "ITEM-2", "BUYER-2", "蓝色", 2, "¥59.80", "shipped", "shop-A", "2025-02-02 11:00:00"),
            ("ORD-1003", "ITEM-3", "BUYER-3", None, 1, "¥9.90", "completed", "shop-B", "2025-02-03 12:00:00"),
            ("ORD-1004", "ITEM-1", "BUYER-4", "红色", 1, "¥29.90", "processing", "shop-A", "2025-02-04 13:00:00"),
        ],
    )

    # keywords
    cur.execute(
        "CREATE TABLE keywords (cookie_id TEXT, keyword TEXT, reply TEXT, item_id TEXT, "
        "type TEXT DEFAULT 'text', image_url TEXT)"
    )
    cur.executemany(
        "INSERT INTO keywords (cookie_id, keyword, reply, item_id, type) VALUES (?,?,?,?,?)",
        [
            ("shop-A", "发货", "马上发货哦~", None, "text"),
            ("shop-A", "包邮", "全场包邮", "ITEM-1", "text"),
            ("shop-B", "在吗", "在的亲", None, "text"),
        ],
    )

    # cards
    cur.execute(
        "CREATE TABLE cards (id INTEGER PRIMARY KEY, name TEXT, type TEXT, api_config TEXT, "
        "text_content TEXT, data_content TEXT, image_url TEXT, description TEXT, enabled INTEGER, "
        "delay_seconds INTEGER DEFAULT 0, is_multi_spec INTEGER, spec_name TEXT, spec_value TEXT, "
        "user_id INTEGER, created_at TEXT, updated_at TEXT)"
    )
    cur.executemany(
        "INSERT INTO cards (id, name, type, text_content, enabled, delay_seconds, is_multi_spec) "
        "VALUES (?,?,?,?,?,?,?)",
        [
            (1, "卡密A", "text", "ABCD-1234", 1, 0, 0),
            (2, "批量券", "data", "line1\nline2", 1, 5, 1),
        ],
    )

    # delivery_rules
    cur.execute(
        "CREATE TABLE delivery_rules (id INTEGER PRIMARY KEY, keyword TEXT, card_id INTEGER, "
        "delivery_count INTEGER DEFAULT 1, enabled INTEGER, description TEXT, delivery_times INTEGER DEFAULT 0, "
        "user_id INTEGER, created_at TEXT, updated_at TEXT)"
    )
    cur.executemany(
        "INSERT INTO delivery_rules (id, keyword, card_id, enabled, delivery_times) VALUES (?,?,?,?,?)",
        [(1, "卡密", 1, 1, 3), (2, "批量", 2, 0, 0)],
    )

    # system_settings
    cur.execute(
        "CREATE TABLE system_settings (key TEXT PRIMARY KEY, value TEXT, description TEXT, updated_at TEXT)"
    )
    cur.execute("INSERT INTO system_settings VALUES ('registration_enabled', 'true', 'allow reg', '2025-01-01')")

    conn.commit()
    conn.close()
    return path


@pytest.fixture()
def seed_db_path(tmp_dir):
    return build_seed_db(os.path.join(tmp_dir, "xianyu_data.db"))


@pytest.fixture()
def real_config_copy(tmp_dir):
    """Copy the project's real global_config.yml into the tmp dir."""
    src = os.path.abspath(
        os.path.join(_HARNESS, "..", "global_config.yml")
    )
    dst = os.path.join(tmp_dir, "global_config.yml")
    if os.path.isfile(src):
        shutil.copy2(src, dst)
    else:
        # fallback: write a minimal config
        with open(dst, "w", encoding="utf-8") as f:
            f.write(
                "AUTO_REPLY:\n  enabled: true\n  api:\n    port: 8080\n"
                "HEARTBEAT_INTERVAL: 15\nWEBSOCKET_URL: wss://wss-goofish.dingtalk.com/\n"
            )
    return dst


@pytest.fixture()
def software_root(tmp_dir, seed_db_path, real_config_copy):
    """A fake app root containing data/xianyu_data.db + global_config.yml + Start.py."""
    # Move the db under data/ to mirror the real layout.
    data_dir = os.path.join(tmp_dir, "data")
    os.makedirs(data_dir, exist_ok=True)
    shutil.move(seed_db_path, os.path.join(data_dir, "xianyu_data.db"))
    shutil.move(real_config_copy, os.path.join(tmp_dir, "global_config.yml"))
    # Minimal Start.py + reply_server.py markers so find_software_root matches.
    for marker in ("Start.py", "reply_server.py"):
        with open(os.path.join(tmp_dir, marker), "w", encoding="utf-8") as f:
            f.write("# test marker\n")
    return tmp_dir
