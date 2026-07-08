# XIANYU-SUPER-BUTLER.md — Agent Harness SOP

Software: **闲鱼超级管家 (Xianyu Super Butler)** — a Xianyu/Goofish auto-reply &
store-management platform. Python 3.11+ FastAPI backend + React web UI, deployed
via Docker. Source: `/Users/sam/03-Code/02-Own/xianyu-super-butler`.

This document is the per-software SOP that accompanies the generic
`cli-anything-plugin/HARNESS.md`. It records how the generic methodology was
adapted to this specific application.

---

## 1. What the "real software" is here

The HARNESS methodology (#1 rule: *use the real software, don't reimplement it*)
was written for desktop GUI apps (LibreOffice, Blender, …) where the backend is a
rendering CLI invoked via subprocess. **This application has no renderer.** Its
"real software" is the running **FastAPI server** plus its **data layer**
(`global_config.yml` + SQLite `data/xianyu_data.db`). The CLI harness therefore
drives the real software through three honest channels:

| Channel | Module | What it does | When used |
|---|---|---|---|
| **HTTP API** (real server) | `utils/xianyu_super_butler_backend.py` → `ApiClient` | Bearer-auth REST calls to `reply_server:app` (165 endpoints on `0.0.0.0:8080`) | Mutations + live Xianyu ops (`orders refresh`, `orders ship`, `cookies add/remove/enable`, `reply ai-test`, …) and reads when `--live` is passed |
| **Direct SQLite read** (real DB) | `core/database.py` | Read-only `sqlite3` against `data/xianyu_data.db` (env `DB_PATH`) | Default for all read commands (fast, offline, no creds) |
| **Config store** (real native format) | `core/config_store.py` | Read/write `global_config.yml` (PyYAML, dotted keys — same semantics as the app's `config.Config`) | `config get/set/list` |

We deliberately do **not** import the project's `db_manager` (254 KB, runs
`init_db()` + pulls heavy deps on import) — instead we read the *real database
file* directly with stdlib `sqlite3`. This is honest (it is the actual data) and
keeps the harness dependency-light. Server process control (`server start/stop`)
invokes the real entry point `python Start.py` via subprocess.

**Hard dependency:** the live-server channel requires the real backend running
with its deps installed (`pip install -r requirements.txt`) and valid Xianyu
cookies in the DB. If absent, mutation/`--live` commands fail loudly with install
instructions — never silently fake responses. Read commands still work offline
against the DB/config.

---

## 2. Codebase map (from Phase 1 analysis)

| File | Role |
|---|---|
| `Start.py` | Entry point: migrates DB to `data/`, (optional) Playwright+frontend build, starts `uvicorn` serving `reply_server:app` on `0.0.0.0:8080` in a background thread, then runs `XianyuLive` per enabled cookie. |
| `reply_server.py` (293 KB) | **FastAPI app** `app` (165 routes). Bearer auth via `POST /login` → in-memory `SESSION_TOKENS` (24 h). OpenAPI at `/docs`. |
| `XianyuAutoAsync.py` (446 KB) | Async Xianyu WebSocket client (`XianyuLive`): message receive→reply (keyword→AI→default), order fetch/auto-delivery via Playwright. Import-side-effect-free. |
| `db_manager.py` (254 KB) | SQLite layer (single `DBManager`, `RLock`-guarded, `init_db` on import). DB at env `DB_PATH` (default `data/xianyu_data.db`). |
| `cookie_manager.py` | Thin orchestrator: DB persist + `XianyuLive` task lifecycle. |
| `order_status_handler.py` | Order-status FSM; writes DB, does not call Xianyu. |
| `config.py` / `global_config.yml` | Singleton config loader (dotted keys); the native config format. |

### Data model (SQLite tables by domain)
- **cookies** (`id` TEXT PK = operator label, `value` raw cookie, `user_id`, `auto_confirm`, `remark`, `pause_duration`, `username/password/show_browser`); **cookie_status** (`cookie_id`, `enabled`).
- **orders** (`order_id` PK, `item_id`, `buyer_id`, `spec_*`, `quantity`, `amount`, `order_status`, `cookie_id`, `receiver_*`, `version`, `chat_id`, `system_shipped`).
- **keywords** (`cookie_id`, `keyword`, `reply`, `item_id`, `type`, `image_url`); **default_replies** (`cookie_id` PK, `enabled`, `reply_content`, `reply_once`); **item_replay** (`item_id`, `cookie_id`, `reply_content`).
- **ai_reply_settings** (`cookie_id` PK, `ai_enabled`, `model_name`, `api_key`, `base_url`, `max_discount_*`, `max_bargain_rounds`, `custom_prompts`).
- **cards** (`id` PK, `name`, `type`∈api/text/data/image, …, `delay_seconds`, `is_multi_spec`); **delivery_rules** (`keyword`, `card_id`, `delivery_count`, `enabled`).
- **item_info** (`cookie_id`, `item_id`, `item_title`, `item_price`, …); **notification_channels**; **message_notifications**; **system_settings** (`key` PK); **users**; **risk_control_logs**.

### Order status FSM (codes)
`processing` → `pending_ship` → `shipped` → `completed`; refund branch
`refunding` / `refund_cancelled` (auto-reverts) / `cancelled` (terminal). Stored
in `orders.order_status` as English codes.

### Key HTTP endpoints used by the harness
- Auth: `POST /login` `{username,password}` → `{token}`; `GET /verify`; `POST /logout`.
- Health: `GET /health` (Docker health; 503 if unhealthy).
- Cookies: `GET /cookies`, `GET /cookies/details`, `POST /cookies`, `PUT /cookies/{cid}/status`, `PUT /cookies/{cid}/auto-confirm|remark`, `DELETE /cookies/{cid}`.
- Orders: `GET /api/orders?page&page_size&cookie_id&status`, `GET /api/orders/{id}`, `POST /api/orders/{id}/refresh`, `POST /api/orders/refresh`, `POST /api/orders/manual-ship`, `GET /analytics/orders`.
- Reply/AI: `GET/POST /keywords/{cid}`, `GET/PUT /default-replies/{cid}`, `GET/PUT /ai-reply-settings/{cid}`, `POST /ai-reply-test/{cid}`.
- Shipping: `GET/POST /cards`, `GET/POST /delivery-rules`.
- Items: `GET /items`, `GET /items/{cid}`.
- System/stats/logs: `GET /system-settings`, `GET /admin/stats` (admin), `GET /logs`, `GET /risk-control-logs`.
- Backup: `GET /backup/export`, `POST /backup/import`.

Default admin credentials (created by `db_manager` v1.0 migration): `admin` / `admin123`.

---

## 3. CLI architecture

### Naming
- Software slug (display): `xianyu-super-butler`
- Python namespace: `cli_anything.xianyu_super_butler` (dashes → underscores)
- Console script: `cli-anything-xianyu-super-butler`
- CLI module: `cli_anything.xianyu_super_butler.xianyu_super_butler_cli`

### Interaction model
**Both** — a Click subcommand CLI **and** a stateful REPL (default when invoked
with no subcommand, via `invoke_without_command=True`). Every command supports
`--json` for agent consumption.

### Command groups

| Group | Commands | Default source |
|---|---|---|
| `project` | `new` `open` `save` `info` | — (harness state) |
| `config` | `get` `set` `list` | YAML file |
| `server` | `status` `health` `start` `stop` `login` `logs` | HTTP / subprocess |
| `cookies` | `list` `details` `add` `remove` `enable` `disable` `remark` `auto-confirm` | DB (`--live`→API); mutations→API |
| `orders` | `list` `get` `refresh` `ship` `analytics` `status-codes` | DB (`--live`→API); mutations→API |
| `reply` | `keywords` `default` `ai` `ai-test` | DB (`--live`→API); `ai-test`→API |
| `shipping` | `cards` `rules` | DB (`--live`→API) |
| `items` | `list` `get` | DB (`--live`→API) |
| `db` | `tables` `schema` `query` `count` | SQLite (read-only) |
| `backup` | `export` `import` | API |
| `session` | `status` `undo` `redo` `history` | — (harness state) |
| `repl` | (interactive) | — |

### Global options
`--project PATH`, `--json`, `--dry-run`, `--base-url URL`, `--token TOKEN`,
`--db-path PATH`, `--config-path PATH`, `--software-root PATH`.

### State model
- **Project JSON** (`core/project.py`): `{software, version, software_root, db_path, config_path, server:{base_url,token,username}, notes, created_at}`.
- **Session** (`core/session.py`): in-memory for REPL, file-backed for one-shot; **undo/redo up to 50 snapshots** via `_locked_save_json` (atomic, `fcntl`-locked). `_modified` tracks changes.
- **Auto-save + `--dry-run`** (`@cli.result_callback`): one-shot mutations auto-save the project unless `--dry-run`. Config edits snapshot prior value for undo.
- DB-side mutations performed through the live API are owned by the server and are **not** undoable by the harness (documented).

### Output format
Human-readable (tables/colors via `ReplSkin`) by default; `--json` emits
machine-readable structured JSON. Read results include a `source` field
(`"db"` / `"api"`) so agents know which channel produced them.

---

## 4. Backend integration (`utils/xianyu_super_butler_backend.py`)

- `find_software_root(start)`: walks up from `start` (or CWD) looking for `Start.py` + `reply_server.py` + `global_config.yml`. Raises `RuntimeError` with install instructions if not found.
- `find_db_path(root)`: `os.getenv("DB_PATH")` or `<root>/data/xianyu_data.db`.
- `find_config_path(root)`: `<root>/global_config.yml`.
- `ApiClient(base_url, token=None)`: `requests`-based; `login(user,pw)`, `get/post/put/delete(path, **kw)`; raises `BackendError` (with install/start instructions) on connection failure or non-2xx.
- `server_status(base_url)` / `server_health(api)` / `server_start(root, host, port, pidfile)` / `server_stop(pidfile)` / `server_logs(root, lines)`: real process + health control.

---

## 5. Testing strategy (see `tests/TEST.md`)

- **Unit** (`test_core.py`): config store, database reader, project/session, backend URL/arg construction — synthetic data, no external deps.
- **E2E — data layer** (`test_full_e2e.py`): real SQLite DB created with the real schema + seeded rows; real `global_config.yml` round-trips; verifies queries/counts/format.
- **E2E — CLI subprocess** (`TestCLISubprocess`): `_resolve_cli("cli-anything-xianyu-super-butler")` drives the installed command end-to-end (`--help`, `--json`, `project new`, `config get/set`, `db tables/schema/query`, `orders list`, …).
- **Live server** (`@pytest.mark.live`): real `GET /health` + `POST /login` against a running backend; **requires** the project deps + a reachable server — fails loudly with instructions when absent (documented coverage boundary, never faked).

`_resolve_cli` generalizes the harness formula for multi-dash software names:
fallback module = `cli_anything.xianyu_super_butler.xianyu_super_butler_cli`
(dashes → underscores), so it works for `cli-anything-xianyu-super-butler`.
