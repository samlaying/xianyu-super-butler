# cli-anything-xianyu-super-butler

A stateful CLI + REPL harness for **闲鱼超级管家 (Xianyu Super Butler)** — the
Xianyu/Goofish auto-reply & store-management platform. Built with the
[cli-anything](https://github.com/) methodology.

This CLI drives the **real application** through three honest channels:

1. **HTTP API** — the running FastAPI server (`reply_server:app`, default
   `http://127.0.0.1:8080`). Used for mutations and live operations, and for
   reads when you pass `--live`.
2. **SQLite database** — read-only introspection of `data/xianyu_data.db`
   (overridable via `DB_PATH`). The default for all read commands (fast,
   offline, no credentials).
3. **`global_config.yml`** — read/edit the native config (dotted keys, same
   semantics as the app's own `config.Config`).

## Prerequisites

- **Python 3.10+** (developed against 3.14).
- The **xianyu-super-butler application** itself, for live/HTTP features:
  ```bash
  cd /path/to/xianyu-super-butler
  pip install -r requirements.txt
  python Start.py         # starts the FastAPI server on 0.0.0.0:8080
  ```
  Read commands (`orders list`, `cookies list`, `db …`, `config …`) work offline
  against the DB/config without the server running.

## Installation

```bash
cd agent-harness
pip install -e . --break-system-packages   # omit the flag in a venv
which cli-anything-xianyu-super-butler
cli-anything-xianyu-super-butler --help
```

> On Homebrew Python (externally-managed), `--break-system-packages` is required
> for a global install so the console script lands on `PATH`. In a virtualenv,
> just `pip install -e .`.

## Usage

```bash
# Interactive REPL (default when no subcommand is given)
cli-anything-xianyu-super-butler

# Global options go BEFORE the subcommand:
cli-anything-xianyu-super-butler --software-root /path/to/xianyu-super-butler --json orders status-codes

# Create a harness project (records root/db/config/server)
cli-anything-xianyu-super-butler project new --software-root /path/to/app -o my.json

# Read config (offline)
cli-anything-xianyu-super-butler --config-path /path/to/global_config.yml config get AUTO_REPLY.api.port

# List orders from the local DB (offline)
cli-anything-xianyu-super-butler --db-path /path/to/data/xianyu_data.db --json orders list

# Same, but from the running server (--live) — requires `server login` first
cli-anything-xianyu-super-butler --live orders list
```

### Output modes

Every command supports `--json` for machine-readable output. Read results
include a `source` field (`"db"` or `"api"`) so agents know which channel
answered.

## Command groups

| Group | Commands | Notes |
|---|---|---|
| `project` | new open save info | harness state |
| `config` | get set list | `global_config.yml` (dotted keys) |
| `users` | register login send-code captcha verify | platform accounts |
| `server` | status health start stop login logs | real backend control |
| `cookies` | list add remove enable disable remark auto-confirm qr-login password-login | Xianyu accounts; QR/password acquire a cookie |
| `orders` | list get refresh ship delete analytics status-codes | reads default to DB |
| `reply` | keywords (list/add/remove) · default (get/set) · item (get/set/delete) · ai (get/set/test) | reply rule CRUD |
| `shipping` | cards rules | cards + delivery rules |
| `items` | list delete sync | `sync` pulls existing listings (no new-listing 上架) |
| `db` | tables schema count query | read-only SQLite |
| `backup` | export import | via server |
| `session` | status undo redo history | harness undo/redo |

Reads use the local DB by default; add `--live` to query the running server.
Mutations (`cookies add`, `orders refresh/ship`, `reply ai-test`, `backup …`)
always use the HTTP API — `server login` first.

## Testing

```bash
cd agent-harness
python3 -m pytest cli_anything/xianyu_super_butler/tests/ -v
# Force tests to use the installed command:
CLI_ANYTHING_FORCE_INSTALLED=1 python3 -m pytest cli_anything/xianyu_super_butler/tests/ -v -s
```

See `tests/TEST.md` for the full plan + results, and `../../XIANYU-SUPER-BUTLER.md`
for the architecture SOP.

## Limitations

- Live Xianyu operations (order refresh/ship, AI reply) require the backend
  running with valid cookies and network access to goofish.com — the CLI never
  fakes these.
- DB-side mutations performed through the live API are owned by the server and
  are not harness-undoable; only harness project state is.
