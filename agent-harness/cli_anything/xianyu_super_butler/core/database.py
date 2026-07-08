"""database.py — read-only introspection of the app's SQLite database.

We open the *real* database file (``data/xianyu_data.db``, overridable via the
``DB_PATH`` env var, same convention as ``db_manager``) with stdlib ``sqlite3``
in read-only URI mode. We never import the application's 254 KB ``db_manager``
(avoiding its import-time side effects and heavy deps); instead we query the real
data directly and defensively.
"""

from __future__ import annotations

import os
import sqlite3
from typing import Any, Dict, List, Optional


class DatabaseError(Exception):
    """Raised on database problems (missing file, bad query, etc.)."""


# Canonical schema (mirrors db_manager.init_db). Used by tests to seed a realistic
# DB and by the CLI to render friendly column info. Keyed by table name.
KNOWN_SCHEMA: Dict[str, List[str]] = {
    "cookies": [
        "id", "value", "user_id", "auto_confirm", "remark", "pause_duration",
        "username", "password", "show_browser", "created_at",
    ],
    "cookie_status": ["cookie_id", "enabled", "updated_at"],
    "orders": [
        "order_id", "item_id", "buyer_id", "spec_name", "spec_value", "quantity",
        "amount", "order_status", "cookie_id", "is_bargain", "receiver_name",
        "receiver_phone", "receiver_address", "version", "chat_id",
        "system_shipped", "created_at", "updated_at",
    ],
    "keywords": ["cookie_id", "keyword", "reply", "item_id", "type", "image_url"],
    "default_replies": [
        "cookie_id", "enabled", "reply_content", "reply_image_url",
        "reply_once", "created_at", "updated_at",
    ],
    "item_replay": ["id", "item_id", "cookie_id", "reply_content", "created_at", "updated_at"],
    "ai_reply_settings": [
        "cookie_id", "ai_enabled", "model_name", "api_key", "base_url",
        "max_discount_percent", "max_discount_amount", "max_bargain_rounds",
        "custom_prompts", "created_at", "updated_at",
    ],
    "cards": [
        "id", "name", "type", "api_config", "text_content", "data_content",
        "image_url", "description", "enabled", "delay_seconds", "is_multi_spec",
        "spec_name", "spec_value", "user_id", "created_at", "updated_at",
    ],
    "delivery_rules": [
        "id", "keyword", "card_id", "delivery_count", "enabled", "description",
        "delivery_times", "user_id", "created_at", "updated_at",
    ],
    "item_info": [
        "id", "cookie_id", "item_id", "item_title", "item_description",
        "item_category", "item_price", "item_detail", "is_multi_spec",
        "multi_quantity_delivery", "created_at", "updated_at",
    ],
    "system_settings": ["key", "value", "description", "updated_at"],
    "users": ["id", "username", "email", "password_hash", "is_active", "created_at", "updated_at"],
    "notification_channels": [
        "id", "name", "type", "config", "enabled", "created_at", "updated_at",
    ],
    "message_notifications": [
        "id", "cookie_id", "channel_id", "enabled", "created_at", "updated_at",
    ],
    "risk_control_logs": [
        "id", "cookie_id", "event_type", "event_description", "processing_result",
        "processing_status", "error_message", "created_at", "updated_at",
    ],
}

# Order status codes (mirrors order_status_handler.status_mapping)
ORDER_STATUS_CODES = [
    "processing", "pending_ship", "shipped", "completed",
    "refunding", "refund_cancelled", "cancelled",
]
ORDER_STATUS_LABELS = {
    "processing": "处理中",
    "pending_ship": "待发货",
    "shipped": "已发货",
    "completed": "已完成",
    "refunding": "退款中",
    "refund_cancelled": "退款撤销",
    "cancelled": "已关闭",
    "unknown": "未知",
}


class Database:
    """Read-only handle to the application's SQLite database."""

    def __init__(self, path: Optional[str] = None):
        self.path = os.path.abspath(path) if path else None

    # -- path resolution ----------------------------------------------------
    @staticmethod
    def resolve_default(root: Optional[str] = None) -> str:
        env = os.environ.get("DB_PATH")
        if env:
            return os.path.abspath(env)
        base = root or os.getcwd()
        return os.path.abspath(os.path.join(base, "data", "xianyu_data.db"))

    def exists(self) -> bool:
        return bool(self.path) and os.path.isfile(self.path)

    def _connect(self) -> sqlite3.Connection:
        if not self.path:
            raise DatabaseError("Database path not set")
        if not self.exists():
            raise DatabaseError(
                f"Database file not found: {self.path}\n"
                "  Start the application once (python Start.py) to initialize it, "
                "or set DB_PATH."
            )
        uri = "file:" + _uri_path(self.path) + "?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=5.0)
        conn.row_factory = sqlite3.Row
        return conn

    # -- introspection ------------------------------------------------------
    def tables(self) -> List[str]:
        """Return user tables (excluding sqlite_*)."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()
        return [r["name"] for r in rows]

    def columns(self, table: str) -> List[str]:
        self._validate_table(table)
        with self._connect() as conn:
            rows = conn.execute(f'PRAGMA table_info("{table}")').fetchall()
        return [r["name"] for r in rows]

    def count(self, table: str, where: Optional[str] = None,
              where_params: Optional[List[Any]] = None) -> int:
        self._validate_table(table)
        sql = f'SELECT COUNT(*) AS c FROM "{table}"'
        params: List[Any] = list(where_params or [])
        if where:
            sql += f" WHERE {where}"
        with self._connect() as conn:
            row = conn.execute(sql, params).fetchone()
        return int(row["c"]) if row else 0

    def query(
        self,
        table: str,
        columns: Optional[List[str]] = None,
        where: Optional[str] = None,
        where_params: Optional[List[Any]] = None,
        order: Optional[str] = None,
        limit: int = 100,
        offset: int = 0,
    ) -> List[Dict[str, Any]]:
        """Read rows from a table. Only safe columns are selectable."""
        self._validate_table(table)
        safe_cols = self._safe_columns(table, columns)
        sql = f'SELECT {", ".join(safe_cols)} FROM "{table}"'
        params: List[Any] = list(where_params or [])
        if where:
            sql += f" WHERE {where}"
        if order:
            sql += f" ORDER BY {order}"
        sql += " LIMIT ? OFFSET ?"
        params.extend([int(limit), int(offset)])
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    def raw_query(self, sql: str, params: Optional[List[Any]] = None) -> List[Dict[str, Any]]:
        """Execute an arbitrary SELECT (read-only enforced). Returns rows as dicts."""
        stripped = sql.strip().lower()
        if not stripped.startswith("select") and not stripped.startswith("with") and not stripped.startswith("pragma"):
            raise DatabaseError("raw_query allows SELECT / WITH / PRAGMA only")
        with self._connect() as conn:
            # SQLite read-only URI rejects writes; defense in depth here too.
            rows = conn.execute(sql, params or []).fetchall()
        return [dict(r) for r in rows]

    # -- high-level domain reads (used by CLI commands) ---------------------
    def list_orders(
        self, cookie_id: Optional[str] = None, status: Optional[str] = None, limit: int = 100
    ) -> List[Dict[str, Any]]:
        where, params = [], []
        if cookie_id:
            where.append("cookie_id = ?"); params.append(cookie_id)
        if status:
            where.append("order_status = ?"); params.append(status)
        w = " AND ".join(where) if where else None
        cols = [
            "order_id", "item_id", "buyer_id", "spec_name", "quantity", "amount",
            "order_status", "cookie_id", "is_bargain", "created_at", "updated_at",
        ]
        # Only select columns that actually exist in this DB (defensive).
        try:
            return self.query("orders", columns=cols, where=w, where_params=params,
                              order="created_at DESC", limit=limit)
        except sqlite3.OperationalError:
            # Fall back to whatever common columns exist.
            present = set(self.columns("orders"))
            fallback = [c for c in cols if c in present]
            return self.query("orders", columns=fallback or ["order_id", "order_status"],
                              where=w, where_params=params, order="created_at DESC", limit=limit)

    def get_order(self, order_id: str) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute(
                'SELECT * FROM orders WHERE order_id = ? LIMIT 1', (order_id,)
            ).fetchone()
        return dict(row) if row else None

    def list_cookies(self) -> List[Dict[str, Any]]:
        rows = self.query(
            "cookies",
            columns=["id", "user_id", "auto_confirm", "remark", "pause_duration",
                     "username", "show_browser", "created_at"],
            order="created_at DESC",
            limit=1000,
        )
        # decorate with enabled status if available
        statuses = {}
        try:
            for r in self.query("cookie_status", columns=["cookie_id", "enabled"]):
                statuses[r["cookie_id"]] = bool(r["enabled"])
        except sqlite3.OperationalError:
            pass
        for r in rows:
            r["enabled"] = statuses.get(r["id"], True)
        return rows

    # -- validation ---------------------------------------------------------
    def _validate_table(self, table: str) -> None:
        if not table.isidentifier():
            raise DatabaseError(f"Invalid table name: {table!r}")

    def _safe_columns(self, table: str, columns: Optional[List[str]]) -> List[str]:
        if not columns:
            return ["*"]
        bad = [c for c in columns if not c.replace(".", "").isidentifier() and c != "*"]
        if bad:
            raise DatabaseError(f"Invalid column(s): {bad}")
        return columns


def _uri_path(abs_path: str) -> str:
    # sqlite3 URI requires an extra leading slash on POSIX absolute paths.
    if os.name == "nt":  # pragma: no cover - windows
        return "/" + abs_path.replace("\\", "/")
    return abs_path
