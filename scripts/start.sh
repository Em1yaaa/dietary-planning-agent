#!/usr/bin/env sh
set -eu
PROJECT_ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$PROJECT_ROOT"
.venv/bin/python -m uvicorn app.api:app --host 0.0.0.0 --port 8000
