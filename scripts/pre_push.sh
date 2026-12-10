#!/usr/bin/env bash
# UniMind 本地推送前智能快速自检脚本
# 用法:
#   bash scripts/pre_push.sh          # 按 git diff 只检查本次改动的模块（极速）
#   bash scripts/pre_push.sh --full   # 全量检查（后端 + 前端 + 插件）
set -euo pipefail

export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

FULL_MODE=0
if [ "${1:-}" = "--full" ]; then
  FULL_MODE=1
fi

START_TS=$(date +%s)

# 收集变更文件（相对 origin/main 或 HEAD~1 + 本地工作区改动）
get_changed_files() {
  local base_ref=""
  if git rev-parse --verify origin/main >/dev/null 2>&1; then
    base_ref="$(git merge-base origin/main HEAD 2>/dev/null || echo origin/main)"
  elif git rev-parse --verify HEAD~1 >/dev/null 2>&1; then
    base_ref="HEAD~1"
  fi

  {
    if [ -n "$base_ref" ]; then
      git diff --name-only "$base_ref"...HEAD 2>/dev/null || git diff --name-only "$base_ref" HEAD 2>/dev/null || true
    fi
    git diff --name-only 2>/dev/null || true
    git diff --name-only --cached 2>/dev/null || true
    git ls-files --others --exclude-standard 2>/dev/null || true
  } | sort -u | sed '/^$/d'
}

CHANGED_FILES="$(get_changed_files)"
RUN_BACKEND=0
RUN_FRONTEND=0
RUN_EXTENSION=0

if [ "$FULL_MODE" -eq 1 ]; then
  RUN_BACKEND=1
  RUN_FRONTEND=1
  RUN_EXTENSION=1
  echo "==> [全量模式] 检查 backend / frontend / browser-extension"
else
  if echo "$CHANGED_FILES" | grep -Eq '^(backend/|scripts/smoke_qa\.sh|requirements\.txt)'; then
    RUN_BACKEND=1
  fi
  if echo "$CHANGED_FILES" | grep -Eq '^frontend/'; then
    RUN_FRONTEND=1
  fi
  if echo "$CHANGED_FILES" | grep -Eq '^browser-extension/'; then
    RUN_EXTENSION=1
  fi

  if [ "$RUN_BACKEND" -eq 0 ] && [ "$RUN_FRONTEND" -eq 0 ] && [ "$RUN_EXTENSION" -eq 0 ]; then
    echo "[OK] 本次变更未涉及 backend / frontend / browser-extension，无需运行耗时检查。"
    exit 0
  fi
  echo "==> [增量模式] 检测到改动模块: backend=$RUN_BACKEND frontend=$RUN_FRONTEND extension=$RUN_EXTENSION"
fi

# ── 1. Backend 检查 ──────────────────────────────────────
if [ "$RUN_BACKEND" -eq 1 ]; then
  echo ""
  echo ">>> [Backend] Django check + migration 漂移检查"
  (
    cd "$ROOT_DIR/backend"
    if [ -f ".venv/bin/activate" ]; then
      # shellcheck disable=SC1091
      source .venv/bin/activate
    fi

    python3 manage.py check
    python3 manage.py makemigrations --check --dry-run

    # 检测是否安装 pytest-xdist，自动启用多核并行 + 复用测试库
    PYTEST_ARGS=("--reuse-db" "-q")
    if python3 -c "import xdist" >/dev/null 2>&1; then
      PYTEST_ARGS=("-n" "auto" "--dist" "loadscope" "--reuse-db" "-q")
    fi

    if [ "$FULL_MODE" -eq 1 ]; then
      echo ">>> [Backend] 全量 pytest (${PYTEST_ARGS[*]})"
      python3 -m pytest "${PYTEST_ARGS[@]}"
    else
      # 仅对本次改动涉及的 Django app 跑对应测试
      APPS=$(echo "$CHANGED_FILES" | grep '^backend/' | cut -d/ -f2 | sort -u)
      TEST_TARGETS=()
      for app in $APPS; do
        if [ -d "$app" ] && find "$app" -maxdepth 3 -name "*test*.py" | grep -q .; then
          TEST_TARGETS+=("$app")
        fi
      done
      if [ "${#TEST_TARGETS[@]}" -gt 0 ]; then
        echo ">>> [Backend] 增量 pytest: ${TEST_TARGETS[*]} (${PYTEST_ARGS[*]})"
        python3 -m pytest "${PYTEST_ARGS[@]}" "${TEST_TARGETS[@]}"
      else
        echo ">>> [Backend] 无对应 app 测试目录，跳过 pytest"
      fi
    fi
  )
fi

# ── 2. Frontend 检查 ─────────────────────────────────────
if [ "$RUN_FRONTEND" -eq 1 ]; then
  echo ""
  echo ">>> [Frontend] TypeScript 类型检查 + Lint + 构建"
  (
    cd "$ROOT_DIR/frontend"
    npx tsc -b

    if [ "$FULL_MODE" -eq 1 ]; then
      npm run lint
    else
      CHANGED_FE_LINT=$(echo "$CHANGED_FILES" | grep -E '^frontend/src/.*\.(ts|tsx|js|jsx)$' | sed 's|^frontend/||' || true)
      if [ -n "$CHANGED_FE_LINT" ]; then
        # shellcheck disable=SC2086
        npx eslint $CHANGED_FE_LINT
      fi
    fi

    npm run build
  )
fi

# ── 3. Browser Extension 检查 ────────────────────────────
if [ "$RUN_EXTENSION" -eq 1 ]; then
  echo ""
  echo ">>> [Browser Extension] Typecheck + Vitest"
  (
    cd "$ROOT_DIR/browser-extension"
    npm run typecheck
    npm test
  )
fi

END_TS=$(date +%s)
echo ""
echo "[OK] 本地推送前自检全部通过！总耗时 $((END_TS - START_TS))s"
