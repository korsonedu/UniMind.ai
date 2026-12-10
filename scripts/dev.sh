#!/usr/bin/env bash
# UniMind 本地开发一键启动（macOS Terminal，支持主仓库与任意 git worktree）
# 用法: bash scripts/dev.sh
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="$ROOT/backend/.venv/bin/python"
if [ ! -x "$PY" ]; then
    PY="$(command -v python3)"
fi

"$PY" "$ROOT/scripts/dev_preflight.py" --repo "$ROOT" --cleanup-stale

WORKER_NAME="unimind-dev-$(basename "$ROOT")@%h"

osascript -e "
tell application \"Terminal\"
    activate
    -- Tab 1: Django
    do script \"cd '$ROOT/backend' && source .venv/bin/activate && echo '[1/3] Django runserver' && python3 manage.py runserver 127.0.0.1:8000\"
    -- Tab 2: Celery (macOS Python 3.12 需用 --pool=threads，并订阅全部优先级队列)
    do script \"cd '$ROOT/backend' && source .venv/bin/activate && echo '[2/3] Celery worker' && celery -A school_system worker --pool=threads --concurrency=4 -Q high_priority,default,low_priority -l info -n '$WORKER_NAME'\"
    -- Tab 3: Frontend
    do script \"cd '$ROOT/frontend' && echo '[3/3] Frontend dev' && npm run dev -- --host 127.0.0.1 --port 5173\"
end tell
"
