#!/usr/bin/env bash
# 安装本地 git pre-push hook，推送前自动跑 scripts/pre_push.sh
# 临时跳过可用: git push --no-verify
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
HOOK_PATH="$ROOT_DIR/.git/hooks/pre-push"

cat > "$HOOK_PATH" <<'HOOK'
#!/usr/bin/env bash
set -euo pipefail
ROOT_DIR="$(git rev-parse --show-toplevel)"
echo "[pre-push] 正在运行本地推送前自检（如需临时跳过请用 git push --no-verify）..."
bash "$ROOT_DIR/scripts/pre_push.sh"
HOOK

chmod +x "$HOOK_PATH"
echo "[OK] 已安装 .git/hooks/pre-push（推送前将自动运行增量自检）"
