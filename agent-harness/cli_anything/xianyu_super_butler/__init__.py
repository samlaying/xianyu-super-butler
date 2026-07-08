"""cli-anything harness for 闲鱼超级管家 (Xianyu Super Butler).

A stateful CLI + REPL that drives the real Xianyu auto-reply/management server:
its HTTP API (FastAPI ``reply_server:app``), its SQLite database, and its
``global_config.yml``. See README.md and XIANYU-SUPER-BUTLER.md.
"""

__version__ = "1.0.0"
SOFTWARE = "xianyu-super-butler"
