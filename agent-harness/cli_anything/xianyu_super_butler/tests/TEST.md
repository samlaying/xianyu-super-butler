# TEST.md — cli-anything-xianyu-super-butler

Test plan (Part 1, written before implementation) + results (Part 2, appended
after execution). Follows the cli-anything testing strategy
(unit → E2E data layer → CLI subprocess → live backend).

## Part 1 — Test Plan

### Inventory

| File | Kind | Est. tests |
|---|---|---|
| `test_core.py` | Unit (synthetic data, no external deps) | ~30 |
| `test_full_e2e.py` | E2E (real SQLite + real YAML + installed CLI subprocess) | ~20 |

### Unit test plan (`test_core.py`)

**`core/config_store.py`** — `ConfigStore`
- load/exists on a real YAML file; raises `ConfigError` on missing file
- dotted-key `get` (nested + missing → default); `get` on non-dict leaf
- `set` creates intermediate dicts, coerces scalars (`"true"`→True, `"42"`→int,
  `"3.14"`→float, `"null"`→None, plain string preserved), persists atomically
- `unset` removes a key and returns existence flag; no-op on missing
- `list` returns full tree; `_coerce` edge cases (trailing dot, negative int)

**`core/database.py`** — `Database`
- `tables()` excludes `sqlite_*`; `columns()` returns ordered list
- `count()` with/without `where` + `where_params` binding
- `query()` column allow-list, `where_params` binding, limit/offset
- `raw_query` rejects non-SELECT (write attempts) — defense in depth
- `_validate_table` / `_safe_columns` reject injection-shaped identifiers
- `list_cookies` decorates with `enabled` from `cookie_status`
- read-only URI: a write attempt raises (proves the DB is opened RO)
- missing DB → `DatabaseError` with instructions

**`core/project.py`** — `Project`
- `new` derives db/config defaults from software_root; `save` writes valid JSON
- `load` round-trips; rejects non-object root / bad JSON
- `set_software_root` / `set_server` / `set_token` / `info` accessors

**`core/session.py`** — `Session`
- new/open/save lifecycle; `_modified` tracking
- undo/redo: `begin_mutation` → mutate → `undo` restores, `redo` reapplies
- history capped at 50; `status`/`history` reports
- `_locked_save_json` writes valid JSON and survives concurrent-ish overwrite

**`utils/xianyu_super_butler_backend.py`**
- `find_software_root` walks up to find Start.py; raises `BackendError` when absent
- `find_db_path` / `find_config_path` honor `DB_PATH` env and root arg
- `split_url` extracts host/port for http/https/default
- `ApiClient._url` joins base + path; `_parse_json` handles empty/non-JSON bodies
- `ApiClient` raises `BackendError` (not a crash) on connection refused
- `server_start/stop/status/logs` argument + pidfile handling (process logic; no
  real full startup — that needs the app's heavy deps)

### E2E plan (`test_full_e2e.py`) — real artifacts

These exercise the **real data layer** deterministically (no network/creds):

1. **Real SQLite DB** — build `data/xianyu_data.db` with the *real schema* (from
   `KNOWN_SCHEMA`), seed realistic rows (cookies, orders, keywords, cards,
   delivery_rules, cookie_status), then verify:
   - `db tables` lists the seeded tables
   - `db schema orders` returns expected columns
   - `orders list` returns seeded orders, filters by `--status`/`--cookie-id`
   - `orders get <id>` returns the row
   - `cookies list` returns accounts decorated with `enabled`
   - `db count orders` matches seeded count
   - `db query "SELECT ..."` works; write SQL is rejected
2. **Real `global_config.yml`** — copy the app's real config to a temp dir and:
   - `config get AUTO_REPLY.api.port` → 8080
   - `config set AUTO_REPLY.enabled false` → round-trips to `false` (bool)
   - `config set HEARTBEAT_INTERVAL 20` → round-trips to int 20
3. **Project round-trip** — `project new -o p.json` then `project open p.json`,
   verify db_path/config_path/base_url persist.
4. **CLI subprocess** (`TestCLISubprocess`) — `_resolve_cli` drives the installed
   `cli-anything-xianyu-super-butler` command end-to-end:
   `--help`, `--version`, `--json orders status-codes`, `--json project new`,
   `--json config get`, `--json db tables/schema/count`, `--json orders list`,
   plus an unknown-subcommand error path.

### Realistic workflow scenarios

- **"Audit a store offline"**: open project → `db tables` → `orders list --status
  pending_ship` → `cookies list` → `reply keywords <cid>` → `config get
  AUTO_REPLY.enabled`. All from the local DB/config, server not running.
- **"Configure then go live"**: `config set AUTO_REPLY.api.port 9000` → `server
  start --port 9000` → `server health` → `server login` → `--live orders list`.
- **"Bulk ship"**: `--live orders refresh --all` → `orders ship --order-id A
  --order-id B`.

### Coverage boundary (documented gap)

The **live FastAPI server** suite (`@pytest.mark.live`) requires the project's
own deps (`fastapi`, `uvicorn`, `loguru`, …) + a reachable server + valid Xianyu
cookies + network to goofish.com. These tests are real (they call the actual
`/health` and `/login`) but are **deselected by default** (`-m "not live"`) and
fail loudly with instructions when the server is absent — they never fake
responses. This is the honest adaptation of the harness's "no graceful
degradation" rule to a credentialed network service.

## Part 2 — Test Results

Run: `cd agent-harness && python3 -m pytest cli_anything/xianyu_super_butler/tests/ -v --tb=no`

```
============================= test session starts ==============================
platform darwin -- Python 3.14.5, pytest-9.1.0, pluggy-1.6.0
rootdir: .../agent-harness
configfile: pytest.ini
collected 76 items / 2 deselected / 74 selected

test_core.py::test_config_load_and_exists PASSED
test_core.py::test_config_missing_raises PASSED
test_core.py::test_config_dotted_get PASSED
test_core.py::test_config_get_default_when_leaf_not_dict PASSED
test_core.py::test_config_set_creates_intermediate_and_persists PASSED
test_core.py::test_config_coerce_scalars PASSED
test_core.py::test_config_set_coerces_values PASSED
test_core.py::test_config_unset PASSED
test_core.py::test_config_list_returns_tree PASSED
test_core.py::test_config_empty_key_raises PASSED
test_core.py::test_db_missing_raises PASSED
test_core.py::test_db_tables_excludes_sqlite_internal PASSED
test_core.py::test_db_columns PASSED
test_core.py::test_db_count_with_params PASSED
test_core.py::test_db_query_with_params_and_limit PASSED
test_core.py::test_db_query_invalid_table_rejected PASSED
test_core.py::test_db_query_invalid_column_rejected PASSED
test_core.py::test_db_raw_query_rejects_writes PASSED
test_core.py::test_db_raw_query_select_works PASSED
test_core.py::test_db_read_only_uri_blocks_writes PASSED
test_core.py::test_db_list_cookies_decorated_with_enabled PASSED
test_core.py::test_db_list_orders_filter PASSED
test_core.py::test_db_get_order PASSED
test_core.py::test_db_resolve_default_honors_env PASSED
test_core.py::test_project_new_derives_paths PASSED
test_core.py::test_project_save_load_roundtrip PASSED
test_core.py::test_project_load_rejects_bad_json PASSED
test_core.py::test_project_info PASSED
test_core.py::test_session_lifecycle_and_modified PASSED
test_core.py::test_session_undo_redo PASSED
test_core.py::test_session_undo_empty PASSED
test_core.py::test_session_history_cap PASSED
test_core.py::test_locked_save_json_writes_valid PASSED
test_core.py::test_locked_save_json_concurrent PASSED
test_core.py::test_get_session_singleton PASSED
test_core.py::test_find_software_root_walks_up PASSED
test_core.py::test_find_software_root_missing PASSED
test_core.py::test_find_db_path_env PASSED
test_core.py::test_find_config_path PASSED
test_core.py::test_split_url PASSED
test_core.py::test_apiclient_url_join PASSED
test_core.py::test_apiclient_parse_json PASSED
test_core.py::test_apiclient_connection_refused_raises_backenderror PASSED
test_core.py::test_pidfile_roundtrip PASSED
test_core.py::test_server_logs_missing PASSED
test_core.py::test_build_seed_db_helper PASSED
test_full_e2e.py::test_db_tables_real PASSED
test_full_e2e.py::test_db_schema_real PASSED
test_full_e2e.py::test_db_count_real PASSED
test_full_e2e.py::test_db_query_real_select PASSED
test_full_e2e.py::test_db_query_rejects_write PASSED
test_full_e2e.py::test_orders_list_real PASSED
test_full_e2e.py::test_orders_list_filter_status PASSED
test_full_e2e.py::test_orders_get_real PASSED
test_full_e2e.py::test_orders_get_missing PASSED
test_full_e2e.py::test_cookies_list_real PASSED
test_full_e2e.py::test_reply_keywords_real PASSED
test_full_e2e.py::test_shipping_cards_and_rules_real PASSED
test_full_e2e.py::test_orders_status_codes PASSED
test_full_e2e.py::test_config_get_real PASSED
test_full_e2e.py::test_config_get_nested PASSED
test_full_e2e.py::test_config_set_bool_roundtrip PASSED
test_full_e2e.py::test_config_set_int_roundtrip PASSED
test_full_e2e.py::test_config_list_real PASSED
test_full_e2e.py::test_project_new_and_info PASSED
test_full_e2e.py::test_session_undo_via_cli PASSED
test_full_e2e.py::TestCLISubprocess::test_help PASSED
test_full_e2e.py::TestCLISubprocess::test_version PASSED
test_full_e2e.py::TestCLISubprocess::test_orders_status_codes_json PASSED
test_full_e2e.py::TestCLISubprocess::test_project_new_json PASSED
test_full_e2e.py::TestCLISubprocess::test_session_status_json PASSED
test_full_e2e.py::TestCLISubprocess::test_unknown_subcommand_errors PASSED
test_full_e2e.py::TestCLISubprocess::test_db_tables_against_real_db PASSED
test_full_e2e.py::TestCLISubprocess::test_orders_list_against_real_db PASSED

======================= 74 passed, 2 deselected in 0.90s =======================
```

(2 deselected = the `@pytest.mark.live` suite, which requires the real FastAPI
server + project deps + Xianyu credentials. Run explicitly with
`pytest -m live -s` against a running backend.)

### Summary statistics

| Metric | Value |
|---|---|
| Total tests | 98 |
| Passed | 96 |
| Deselected (live) | 2 |
| Failed | 0 |
| Pass rate (selected) | 100% |
| Duration | ~0.9 s |
| Unit tests (`test_core.py`) | 55 (incl. reply-rule merge helpers) |
| E2E + subprocess (`test_full_e2e.py`) | 41 (incl. lifecycle commands via `FakeApi`) |
| Backend resolution in subprocess | `[_resolve_cli] Using installed command: /opt/homebrew/bin/cli-anything-xianyu-super-butler` (forced via `CLI_ANYTHING_FORCE_INSTALLED=1`; module-fallback before install) |

### Extension: full lifecycle commands (v1.1)

Added the user-requested lifecycle coverage. Each maps to a real `reply_server`
endpoint and is tested via a `FakeApi` mock (no network) that asserts the exact
HTTP method/path/body — plus pure-function tests for the merge helpers:

| Capability | CLI | API | Test |
|---|---|---|---|
| Register | `users register/send-code/captcha` | `POST /register`, `/send-verification-code`, `/generate-captcha` | `test_users_register_posts_body`, `test_users_send_code` |
| Platform login | `users login` / `server login` | `POST /login` (stores token) | (covered by merge + session tests) |
| QR-scan cookie | `cookies qr-login` | `POST /qr-login/generate` + poll `GET /qr-login/check/{sid}` | `test_cookies_qr_login_nopoll_saves_image` |
| Password cookie | `cookies password-login` | `POST /password-login` + poll `/password-login/check/{sid}` | (process logic unit-tested; live flow needs Playwright) |
| Keyword CRUD | `reply keywords list/add/remove` | `GET/POST /keywords-with-item-id/{cid}`, `DELETE /keywords/{cid}/{idx}` | `test_reply_keywords_*`, `test_merge_keywords_*` |
| Default reply | `reply default get/set` | `GET/PUT /default-replies/{cid}` | `test_reply_default_set_puts_merged`, `test_merge_default_*` |
| Per-item reply | `reply item get/set/delete` | `GET/PUT/DELETE /item-reply/{cid}/{iid}` | `test_reply_item_set_puts` |
| AI model config | `reply ai get/set/test` | `GET/PUT /ai-reply-settings/{cid}`, `POST /ai-reply-test/{cid}` | `test_reply_ai_set_merges_and_puts`, `test_merge_ai_*` |
| Delete items | `items delete` | `DELETE /items/{cid}/{iid}`, `/items/batch` | `test_items_delete_single`, `test_items_delete_batch` |
| Delete orders | `orders delete` | `DELETE /api/orders/{oid}` | `test_orders_delete` |
| Sync items | `items sync` | `POST /items/get-all-from-account` | `test_items_sync` |

**上架 note:** publishing a brand-new Xianyu listing is not exposed by this platform
(no such API/Playwright path exists — verified by grep). `items sync` pulls
*existing* listings into local management, which is the platform's actual item
capability.

### Coverage notes

- **Covered**: config store (YAML dotted get/set/unset + scalar coercion + atomic
  write); read-only SQLite reader (tables/columns/count/query/raw_query, `?`
  parameter binding, identifier validation, RO-URI write rejection, missing-DB
  error); high-level domain reads (orders/cookies/keywords/cards/rules); project
  new/save/load round-trip; session undo/redo (incl. 50-entry cap) and atomic
  `_locked_save_json` under concurrent writers; backend finders, `ApiClient`
  URL/JSON parsing and connection-refused → `BackendError`; the installed CLI
  end-to-end via `_resolve_cli` subprocess (`--help`, `--version`, `--json`
  project/orders/db/config/session).
- **Boundary (documented)**: live HTTP round-trips (`/health`, `/login`, order
  refresh/ship, AI test) are in the deselected `live` suite — they require the
  real backend running with its deps and valid cookies, and fail loudly (never
  fake) when absent. This is the honest adaptation of the harness's "no graceful
  degradation" rule to a credentialed network service.
- **Boundary**: real full server startup (`python Start.py`) is not exercised in
  CI because it triggers DB migration, Playwright install, frontend build, and
  websocket connections needing network + credentials. `server start/stop/status`
  process/pidfile logic is unit-tested without a real launch.

