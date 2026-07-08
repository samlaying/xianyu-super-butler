#!/bin/sh
# Container entrypoint for xianyu-super-butler.
# Start.py handles: DB migration, (optional) frontend/playwright checks, and
# launching uvicorn (FastAPI on :8080) + the XianyuLive websocket tasks.
set -e
cd /app

# Ensure runtime dirs exist (Start.py also creates these; be defensive).
mkdir -p /app/data /app/logs /app/backups /app/static/uploads/images

# Launch the app in the foreground (PID 1).
exec python3 -u Start.py
