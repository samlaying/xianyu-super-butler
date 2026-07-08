"""Unit tests — synthetic data, no external dependencies."""

from __future__ import annotations

import json
import os
import sqlite3
import threading

import pytest
import yaml

from cli_anything.xianyu_super_butler.core.config_store import ConfigError, ConfigStore
from cli_anything.xianyu_super_butler.core.database import Database, DatabaseError
from cli_anything.xianyu_super_butler.core.project import Project, ProjectError
from cli_anything.xianyu_super_butler.core.session import (
    MAX_HISTORY,
    Session,
    _locked_save_json,
    get_session,
    reset_session,
)
from cli_anything.xianyu_super_butler.utils import xianyu_super_butler_backend as backend

from .conftest import build_seed_db


# ════════════════════════════════════════════════════════════════════════════
# ConfigStore
# ════════════════════════════════════════════════════════════════════════════
def test_config_load_and_exists(tmp_dir):
    p = os.path.join(tmp_dir, "c.yml")
    with open(p, "w", encoding="utf-8") as f:
        yaml.safe_dump({"a": {"b": 1}}, f)
    store = ConfigStore(p)
    assert store.exists()
    assert store.load() == {"a": {"b": 1}}


def test_config_missing_raises(tmp_dir):
    store = ConfigStore(os.path.join(tmp_dir, "nope.yml"))
    assert not store.exists()
    with pytest.raises(ConfigError):
        store.load()


def test_config_dotted_get(tmp_dir):
    p = os.path.join(tmp_dir, "c.yml")
    with open(p, "w", encoding="utf-8") as f:
        yaml.safe_dump({"AUTO_REPLY": {"api": {"port": 8080}}}, f)
    store = ConfigStore(p)
    assert store.get("AUTO_REPLY.api.port") == 8080
    assert store.get("AUTO_REPLY.api.missing", "def") == "def"
    assert store.get("AUTO_REPLY.api") == {"port": 8080}


def test_config_get_default_when_leaf_not_dict(tmp_dir):
    p = os.path.join(tmp_dir, "c.yml")
    with open(p, "w", encoding="utf-8") as f:
        yaml.safe_dump({"x": "stringvalue"}, f)
    store = ConfigStore(p)
    assert store.get("x.y", "fallback") == "fallback"  # x is a string, not dict


def test_config_set_creates_intermediate_and_persists(tmp_dir):
    p = os.path.join(tmp_dir, "c.yml")
    with open(p, "w", encoding="utf-8") as f:
        yaml.safe_dump({"existing": True}, f)
    store = ConfigStore(p)
    store.set("a.b.c", "deep")
    assert store.get("a.b.c") == "deep"
    assert store.get("existing") is True
    # persisted to disk
    with open(p, "r", encoding="utf-8") as f:
        on_disk = yaml.safe_load(f)
    assert on_disk["a"]["b"]["c"] == "deep"


def test_config_coerce_scalars():
    assert ConfigStore._coerce("true") is True
    assert ConfigStore._coerce("False") is False
    assert ConfigStore._coerce("yes") is True
    assert ConfigStore._coerce("off") is False
    assert ConfigStore._coerce("null") is None
    assert ConfigStore._coerce("none") is None
    assert ConfigStore._coerce("42") == 42
    assert ConfigStore._coerce("-7") == -7
    assert ConfigStore._coerce("3.14") == 3.14
    assert ConfigStore._coerce("hello world") == "hello world"
    assert ConfigStore._coerce(5) == 5  # non-string passthrough


def test_config_set_coerces_values(tmp_dir):
    store = ConfigStore(os.path.join(tmp_dir, "c.yml"))
    with open(store.path, "w", encoding="utf-8") as f:
        f.write("AUTO_REPLY:\n  enabled: true\nHEARTBEAT_INTERVAL: 15\n")
    store.set("AUTO_REPLY.enabled", "false")
    assert store.get("AUTO_REPLY.enabled") is False
    store.set("HEARTBEAT_INTERVAL", "20")
    assert store.get("HEARTBEAT_INTERVAL") == 20


def test_config_unset(tmp_dir):
    p = os.path.join(tmp_dir, "c.yml")
    with open(p, "w", encoding="utf-8") as f:
        yaml.safe_dump({"a": {"b": 1, "c": 2}}, f)
    store = ConfigStore(p)
    assert store.unset("a.b") is True
    assert store.get("a.b") is None
    assert store.get("a.c") == 2
    assert store.unset("a.b") is False  # already gone
    assert store.unset("x.y.z") is False


def test_config_list_returns_tree(tmp_dir):
    p = os.path.join(tmp_dir, "c.yml")
    with open(p, "w", encoding="utf-8") as f:
        yaml.safe_dump({"k": "v"}, f)
    assert ConfigStore(p).list() == {"k": "v"}


def test_config_empty_key_raises(tmp_dir):
    store = ConfigStore(os.path.join(tmp_dir, "c.yml"))
    with open(store.path, "w", encoding="utf-8") as f:
        f.write("a: 1\n")
    with pytest.raises(ConfigError):
        store.get("")


# ════════════════════════════════════════════════════════════════════════════
# Database (read-only)
# ════════════════════════════════════════════════════════════════════════════
def test_db_missing_raises(tmp_dir):
    db = Database(os.path.join(tmp_dir, "nope.db"))
    with pytest.raises(DatabaseError):
        db.tables()


def test_db_tables_excludes_sqlite_internal(seed_db_path):
    db = Database(seed_db_path)
    tables = db.tables()
    assert "orders" in tables
    assert "cookies" in tables
    assert not any(t.startswith("sqlite_") for t in tables)


def test_db_columns(seed_db_path):
    db = Database(seed_db_path)
    cols = db.columns("orders")
    assert "order_id" in cols and "order_status" in cols and "cookie_id" in cols


def test_db_count_with_params(seed_db_path):
    db = Database(seed_db_path)
    assert db.count("orders") == 4
    assert db.count("orders", where="cookie_id = ?", where_params=["shop-A"]) == 3
    assert db.count("orders", where="order_status = ?", where_params=["shipped"]) == 1


def test_db_query_with_params_and_limit(seed_db_path):
    db = Database(seed_db_path)
    rows = db.query("orders", columns=["order_id", "order_status"],
                    where="order_status = ?", where_params=["pending_ship"])
    assert len(rows) == 1
    assert rows[0]["order_id"] == "ORD-1001"


def test_db_query_invalid_table_rejected(seed_db_path):
    db = Database(seed_db_path)
    with pytest.raises(DatabaseError):
        db.query("orders; DROP TABLE orders", columns=["order_id"])


def test_db_query_invalid_column_rejected(seed_db_path):
    db = Database(seed_db_path)
    with pytest.raises(DatabaseError):
        db.query("orders", columns=["order_id; DROP"])


def test_db_raw_query_rejects_writes(seed_db_path):
    db = Database(seed_db_path)
    with pytest.raises(DatabaseError):
        db.raw_query("DELETE FROM orders")
    with pytest.raises(DatabaseError):
        db.raw_query("UPDATE orders SET order_status='x'")


def test_db_raw_query_select_works(seed_db_path):
    db = Database(seed_db_path)
    rows = db.raw_query("SELECT order_id FROM orders ORDER BY order_id")
    assert [r["order_id"] for r in rows] == ["ORD-1001", "ORD-1002", "ORD-1003", "ORD-1004"]


def test_db_read_only_uri_blocks_writes(seed_db_path):
    """The DB is opened mode=ro; a write through a read-only connection fails."""
    # Direct RO connection: DELETE must fail at the sqlite layer.
    conn = sqlite3.connect("file:" + seed_db_path + "?mode=ro", uri=True)
    with pytest.raises(sqlite3.OperationalError):
        conn.execute("DELETE FROM orders")
    conn.close()
    # And the original DB file is untouched.
    assert Database(seed_db_path).count("orders") == 4


def test_db_list_cookies_decorated_with_enabled(seed_db_path):
    db = Database(seed_db_path)
    rows = db.list_cookies()
    by_id = {r["id"]: r for r in rows}
    assert by_id["shop-A"]["enabled"] is True
    assert by_id["shop-B"]["enabled"] is False
    assert "value" not in by_id["shop-A"]  # raw cookie value not leaked in list


def test_db_list_orders_filter(seed_db_path):
    db = Database(seed_db_path)
    all_orders = db.list_orders()
    assert len(all_orders) == 4
    shipped = db.list_orders(status="shipped")
    assert len(shipped) == 1 and shipped[0]["order_id"] == "ORD-1002"
    shop_b = db.list_orders(cookie_id="shop-B")
    assert len(shop_b) == 1 and shop_b[0]["order_id"] == "ORD-1003"


def test_db_get_order(seed_db_path):
    db = Database(seed_db_path)
    o = db.get_order("ORD-1001")
    assert o is not None
    assert o["order_status"] == "pending_ship"
    assert db.get_order("DOES-NOT-EXIST") is None


def test_db_resolve_default_honors_env(tmp_dir, monkeypatch):
    fake = os.path.join(tmp_dir, "custom.db")
    monkeypatch.setenv("DB_PATH", fake)
    assert Database.resolve_default() == os.path.abspath(fake)
    monkeypatch.delenv("DB_PATH", raising=False)
    assert Database.resolve_default(tmp_dir) == os.path.join(tmp_dir, "data", "xianyu_data.db")


# ════════════════════════════════════════════════════════════════════════════
# Project
# ════════════════════════════════════════════════════════════════════════════
def test_project_new_derives_paths(tmp_dir):
    root = os.path.join(tmp_dir, "app")
    os.makedirs(os.path.join(root, "data"), exist_ok=True)
    proj = Project.new(software_root=root, base_url="http://127.0.0.1:9000")
    assert proj.software_root == root
    assert proj.db_path.endswith(os.path.join("data", "xianyu_data.db"))
    assert proj.config_path.endswith("global_config.yml")
    assert proj.base_url == "http://127.0.0.1:9000"


def test_project_save_load_roundtrip(tmp_dir):
    p = os.path.join(tmp_dir, "p.json")
    proj = Project.new(software_root=tmp_dir)
    proj.set_server(token="tok-123", username="admin")
    saved = proj.save(p)
    assert saved == p and os.path.isfile(p)
    loaded = Project.load(p)
    assert loaded.token == "tok-123"
    assert loaded.software_root == tmp_dir


def test_project_load_rejects_bad_json(tmp_dir):
    p = os.path.join(tmp_dir, "bad.json")
    with open(p, "w", encoding="utf-8") as f:
        f.write("{not json")
    with pytest.raises(ProjectError):
        Project.load(p)
    p2 = os.path.join(tmp_dir, "arr.json")
    with open(p2, "w", encoding="utf-8") as f:
        json.dump([1, 2, 3], f)
    with pytest.raises(ProjectError):
        Project.load(p2)


def test_project_info(tmp_dir):
    proj = Project.new(software_root=tmp_dir)
    info = proj.info()
    assert info["software"] == "xianyu-super-butler"
    assert info["db_exists"] in (True, False)
    assert info["has_token"] is False


# ════════════════════════════════════════════════════════════════════════════
# Session (undo/redo)
# ════════════════════════════════════════════════════════════════════════════
def test_session_lifecycle_and_modified(tmp_dir):
    sess = Session()
    assert not sess.has_project()
    proj = sess.new_project(software_root=tmp_dir)
    assert sess.has_project()
    assert not sess._modified
    sess.begin_mutation()
    proj.set_token("t")
    sess.mark_modified()
    assert sess._modified


def test_session_undo_redo(tmp_dir):
    sess = Session()
    proj = sess.new_project(software_root=tmp_dir)
    original_token = proj.token
    sess.begin_mutation()
    proj.set_token("new-tok")
    assert sess.project.token == "new-tok"
    assert sess.undo() is True
    assert sess.project.token == original_token
    assert sess.redo() is True
    assert sess.project.token == "new-tok"
    assert sess.redo() is False  # nothing more


def test_session_undo_empty():
    sess = Session()
    assert sess.undo() is False
    assert sess.redo() is False


def test_session_history_cap(tmp_dir):
    sess = Session()
    sess.new_project(software_root=tmp_dir)
    for i in range(MAX_HISTORY + 5):
        sess.begin_mutation()
        sess.project.set_token(f"t{i}")
    assert len(sess._undo) <= MAX_HISTORY
    assert sess.status()["undo_available"] <= MAX_HISTORY


def test_locked_save_json_writes_valid(tmp_dir):
    p = os.path.join(tmp_dir, "s.json")
    _locked_save_json(p, {"x": 1, "s": "中文"})
    with open(p, "r", encoding="utf-8") as f:
        data = json.load(f)
    assert data == {"x": 1, "s": "中文"}


def test_locked_save_json_concurrent(tmp_dir):
    """Two threads writing the same file under the lock shouldn't corrupt JSON."""
    p = os.path.join(tmp_dir, "c.json")
    _locked_save_json(p, {"init": True})

    errors = []

    def writer(n):
        try:
            for i in range(30):
                _locked_save_json(p, {"writer": n, "i": i})
        except Exception as e:  # pragma: no cover
            errors.append(e)

    threads = [threading.Thread(target=writer, args=(n,)) for n in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    with open(p, "r", encoding="utf-8") as f:
        json.load(f)  # must be valid JSON


def test_get_session_singleton():
    s1 = get_session()
    s2 = get_session()
    assert s1 is s2
    s3 = reset_session()
    assert s3 is not s1


# ════════════════════════════════════════════════════════════════════════════
# Backend (finders + ApiClient, no network)
# ════════════════════════════════════════════════════════════════════════════
def test_find_software_root_walks_up(software_root):
    # software_root fixture creates Start.py + reply_server.py + global_config.yml
    root = backend.find_software_root(software_root)
    assert os.path.samefile(root, software_root)
    # from a subdir it should still find it
    sub = os.path.join(software_root, "data")
    assert os.path.samefile(backend.find_software_root(sub), software_root)


def test_find_software_root_missing(tmp_dir):
    with pytest.raises(backend.BackendError):
        backend.find_software_root(tmp_dir)


def test_find_db_path_env(tmp_dir, monkeypatch):
    fake = os.path.join(tmp_dir, "env.db")
    monkeypatch.setenv("DB_PATH", fake)
    assert backend.find_db_path() == os.path.abspath(fake)


def test_find_config_path(software_root):
    p = backend.find_config_path(software_root)
    assert p.endswith("global_config.yml")


def test_split_url():
    assert backend.split_url("http://127.0.0.1:8080") == ("127.0.0.1", 8080)
    assert backend.split_url("https://example.com") == ("example.com", 443)
    assert backend.split_url("http://localhost:9000") == ("localhost", 9000)


def test_apiclient_url_join():
    api = backend.ApiClient("http://h:1/", token=None)
    assert api._url("/orders") == "http://h:1/orders"
    assert api._url("orders") == "http://h:1/orders"
    assert api._url("https://other/x") == "https://other/x"


def test_apiclient_parse_json():
    class R:
        def __init__(self, content, text):
            self.content = content; self.text = text
        def json(self):
            import json as _j
            return _j.loads(self.text)
    api = backend.ApiClient()
    assert api._parse_json(R(b'{"a":1}', '{"a":1}')) == {"a": 1}
    assert api._parse_json(R(b"", "")) == {}
    assert api._parse_json(R(b"plain", "plain")) == {"_raw": "plain"}


def test_apiclient_connection_refused_raises_backenderror():
    api = backend.ApiClient("http://127.0.0.1:1", timeout=0.5)  # closed port
    with pytest.raises(backend.BackendError):
        api.get("/health", auth=False)


def test_pidfile_roundtrip(software_root):
    assert backend.read_pid(software_root) is None
    pf = backend.pidfile_path(software_root)
    with open(pf, "w", encoding="utf-8") as f:
        f.write("999999")
    assert backend.read_pid(software_root) == 999999
    # cleanup helper used by server_stop
    res = backend.server_stop(software_root)
    assert res["pid"] == 999999
    assert not os.path.isfile(pf)


def test_server_logs_missing(software_root):
    res = backend.server_logs(software_root, lines=10)
    assert res["exists"] is False and res["lines"] == []


def test_build_seed_db_helper(tmp_dir):
    p = build_seed_db(os.path.join(tmp_dir, "x.db"))
    assert os.path.isfile(p)
    db = Database(p)
    assert "orders" in db.tables()
    assert db.count("orders") == 4


# ════════════════════════════════════════════════════════════════════════════
# Pure merge helpers (reply rule CRUD)
# ════════════════════════════════════════════════════════════════════════════
from cli_anything.xianyu_super_butler.xianyu_super_butler_cli import (  # noqa: E402
    _merge_ai, _merge_default, _merge_keywords_add, _merge_keywords_remove,
)


def test_merge_keywords_add_appends():
    cur = [{"keyword": "a", "reply": "1"}]
    out = _merge_keywords_add(cur, "b", "2")
    assert [k["keyword"] for k in out] == ["a", "b"]
    assert out[1]["reply"] == "2"


def test_merge_keywords_add_replaces_existing():
    cur = [{"keyword": "a", "reply": "1"}, {"keyword": "b", "reply": "2"}]
    out = _merge_keywords_add(cur, "a", "new")
    assert len(out) == 2  # replaced, not duplicated
    a = [k for k in out if k["keyword"] == "a"][0]
    assert a["reply"] == "new"
    assert [k["keyword"] for k in out] == ["b", "a"]  # existing kept, new appended at end


def test_merge_keywords_add_with_item_id_scope():
    cur = [{"keyword": "x", "reply": "1", "item_id": "I1"}]
    # different item scope -> appended, not replaced
    out = _merge_keywords_add(cur, "x", "2", item_id="I2")
    assert len(out) == 2
    # same item scope -> replaced
    out2 = _merge_keywords_add(cur, "x", "3", item_id="I1")
    assert len(out2) == 1 and out2[0]["reply"] == "3"


def test_merge_keywords_remove_by_keyword():
    cur = [{"keyword": "a", "reply": "1"}, {"keyword": "b", "reply": "2"}]
    out = _merge_keywords_remove(cur, keyword="a")
    assert [k["keyword"] for k in out] == ["b"]


def test_merge_keywords_remove_by_index():
    cur = [{"keyword": "a"}, {"keyword": "b"}, {"keyword": "c"}]
    out = _merge_keywords_remove(cur, index=1)
    assert [k["keyword"] for k in out] == ["a", "c"]


def test_merge_ai_defaults_and_updates():
    merged = _merge_ai(None, {"model_name": "gpt-4o-mini", "api_key": "k"})
    assert merged["ai_enabled"] is True  # default
    assert merged["model_name"] == "gpt-4o-mini"
    assert merged["api_key"] == "k"
    assert merged["base_url"].startswith("https://")  # default kept
    assert merged["max_discount_percent"] == 10
    assert isinstance(merged["max_bargain_rounds"], int)


def test_merge_ai_adopts_current():
    cur = {"ai_enabled": 0, "model_name": "old", "max_discount_percent": 25}
    merged = _merge_ai(cur, {"api_key": "new"})
    assert merged["ai_enabled"] is False  # 0 -> bool False, current adopted
    assert merged["model_name"] == "old"
    assert merged["max_discount_percent"] == 25
    assert merged["api_key"] == "new"


def test_merge_default_requires_enabled():
    merged = _merge_default(None)
    assert merged["enabled"] is True  # default when unspecified
    assert merged["reply_content"] == ""
    assert merged["reply_once"] is False


def test_merge_default_applies_and_preserves():
    base = {"enabled": True, "reply_content": "hi", "reply_once": False}
    merged = _merge_default(base, content="bye", once=True)
    assert merged["reply_content"] == "bye"
    assert merged["reply_once"] is True
    assert merged["enabled"] is True  # preserved from base
    merged2 = _merge_default(base, enabled=False)
    assert merged2["enabled"] is False
