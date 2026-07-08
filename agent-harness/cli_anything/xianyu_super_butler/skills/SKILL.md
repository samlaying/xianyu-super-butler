---
name: cli-anything-xianyu-super-butler
description: >-
  Agent-usable stateful CLI + REPL for 闲鱼超级管家 (Xianyu Super Butler), the
  Xianyu/Goofish auto-reply & store-management platform. Drives the real FastAPI
  server (HTTP API), its SQLite database, and global_config.yml. Reads default to
  the local DB (offline); mutations use the running server. Every command
  supports --json.
---

# cli-anything-xianyu-super-butler

A command-line harness that lets AI agents operate **闲鱼超级管家** without the
web UI: query orders/cookies/reply rules from the local SQLite DB, edit
`global_config.yml`, and drive the running server's REST API (refresh/ship
orders, toggle accounts, AI-reply test). Built with the cli-anything methodology.

## Installation

```bash
cd agent-harness
pip install -e . --break-system-packages   # venv: drop the flag
which cli-anything-xianyu-super-butler
```

**Prerequisites**
- Python 3.10+
- The application itself, for live/HTTP features:
  ```bash
  pip install -r requirements.txt && python Start.py   # serves :8080
  ```
- Read commands work offline against the DB/config without the server.

## Usage

```bash
# REPL (default when no subcommand is given)
cli-anything-xianyu-super-butler

# Global options go BEFORE the subcommand
cli-anything-xianyu-super-butler --software-root /path/to/app --json orders status-codes

# JSON output for agents
cli-anything-xianyu-super-butler --db-path /path/to/data/xianyu_data.db --json orders list
```

Global options: `--json`, `--project PATH`, `--dry-run`, `--software-root`,
`--db-path`, `--config-path`, `--base-url`, `--token`.

## Command Groups

| Group | Commands | Notes |
|---|---|---|
| `project` | `new` `open` `save` `info` | harness project file |
| `config` | `get` `set` `list` | `global_config.yml`, dotted keys (e.g. `AUTO_REPLY.api.port`) |
| `users` | `register` `login` `send-code` `captcha` `verify` | platform accounts (register needs email code) |
| `server` | `status` `health` `start` `stop` `login` `logs` | control the real backend |
| `cookies` | `list` `add` `remove` `enable` `disable` `remark` `auto-confirm` `qr-login` `password-login` | Xianyu accounts; QR/password acquire a cookie |
| `orders` | `list` `get` `refresh` `ship` `delete` `analytics` `status-codes` | reads default to DB; `--live` → API |
| `reply` | `keywords list/add/remove` · `default get/set` · `item get/set/delete` · `ai get/set/test` | reply rule CRUD |
| `shipping` | `cards` `rules` | cards + delivery rules |
| `items` | `list` `delete` `sync` | `sync` pulls existing Xianyu listings (no new-listing 上架) |
| `db` | `tables` `schema` `count` `query` | read-only SQLite |
| `backup` | `export` `import` | via server |
| `session` | `status` `undo` `redo` `history` | harness undo/redo (≤50) |

**Reads default to the local SQLite DB** (fast, offline, no creds). Add `--live`
to query the running server's HTTP API. **Mutations** (`cookies add/remove`,
`orders refresh/ship`, `reply ai-test`, `backup …`) always use the HTTP API —
run `server login` first.

## Output

Every command supports `--json`. Read results include a `"source"` field
(`"db"` or `"api"`) so agents know which channel answered. Exit code 0 =
success; non-zero with an `{"ok": false, "error": "…"}` JSON payload on failure.

## Examples

```bash
# Offline audit of pending orders
cli-anything-xianyu-super-butler --db-path data/xianyu_data.db --json orders list --status pending_ship

# Inspect an account's reply keywords
cli-anything-xianyu-super-butler --json reply keywords shop-A

# Edit config (coerces "false" -> bool, "20" -> int)
cli-anything-xianyu-super-butler --config-path global_config.yml config set AUTO_REPLY.enabled false

# Go live: start server, log in, refresh + ship
cli-anything-xianyu-super-butler server start --port 8080
cli-anything-xianyu-super-butler --project my.json server login
cli-anything-xianyu-super-butler --json --live orders refresh --all
cli-anything-xianyu-super-butler --json --live orders ship --order-id ORD-1001 --order-id ORD-1002
```

## For AI Agents

1. **Always use `--json`** for parseable output.
2. **Check `source`** in read results — `"db"` works offline, `"api"` reflects
   the live server.
3. **Mutations need the server** — if you get a `BackendError` mentioning
   connection refused, run `server start` then `server login` (default
   `admin`/`admin123`) first.
4. **Prefer the DB for reads** — it's faster and needs no auth; switch to
   `--live` only when you need real-time Xianyu data.
5. **Verify** with `db count` / `orders get` after mutations.

## State Management

- Undo/redo up to 50 levels (harness project state); `session undo`/`redo`.
- DB/server-side mutations are owned by the server and are not harness-undoable.

## More Information

- README: `cli_anything/xianyu_super_butler/README.md`
- Test coverage: `cli_anything/xianyu_super_butler/tests/TEST.md`
- Architecture SOP: `agent-harness/XIANYU-SUPER-BUTLER.md`
- Methodology: `cli-anything-plugin/HARNESS.md`

## Version

1.0.0
