#!/usr/bin/env python3
"""UniMind 本地/Worktree 开发环境自愈、进程清理与联调冒烟自检脚本。"""
from __future__ import annotations

import argparse
import os
import shutil
import socket
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path


def _run(cmd: list[str], cwd: Path | None = None, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, cwd=cwd, text=True, capture_output=True, check=check)


def resolve_repo_paths(repo_root: Path) -> tuple[Path, Path]:
    """返回 (当前工作树根目录, 主仓库根目录)。"""
    git_dir_out = _run(["git", "-C", str(repo_root), "rev-parse", "--git-common-dir"]).stdout.strip()
    common_git = Path(git_dir_out)
    if not common_git.is_absolute():
        common_git = (repo_root / common_git).resolve()
    main_root = common_git.parent
    return repo_root.resolve(), main_root.resolve()


def ensure_worktree_symlinks(worktree_root: Path, main_root: Path) -> None:
    """在 git worktree 中自动补齐缺失的依赖目录软链。"""
    if worktree_root == main_root:
        return
    for rel in ("backend/.venv", "frontend/node_modules", "browser-extension/node_modules"):
        target = worktree_root / rel
        source = main_root / rel
        if not target.exists() and source.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            target.symlink_to(source)
            print(f"[autofix] symlinked {rel} -> {source}")


def _parse_env_lines(env_path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw in env_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        values[key.strip()] = val.strip()
    return values


def _set_env_value(env_path: Path, key: str, value: str) -> None:
    lines = env_path.read_text(encoding="utf-8").splitlines()
    updated = False
    new_lines: list[str] = []
    for line in lines:
        if line.startswith(f"{key}="):
            new_lines.append(f"{key}={value}")
            updated = True
        else:
            new_lines.append(line)
    if not updated:
        new_lines.append(f"{key}={value}")
    env_path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")


def ensure_backend_env(worktree_root: Path, main_root: Path) -> None:
    """确保 backend/.env 存在，且开发期必需项（如 UNIMIND_CONTENT_INSTITUTION_ID）已就绪。"""
    env_path = worktree_root / "backend/.env"
    main_env = main_root / "backend/.env"
    if not env_path.exists():
        if not main_env.exists():
            raise SystemExit(f"[ERROR] 缺少 {env_path}，且主仓库 {main_env} 也不存在")
        shutil.copy2(main_env, env_path)
        print(f"[autofix] copied backend/.env from {main_env}")

    env_map = _parse_env_lines(env_path)
    django_env = env_map.get("DJANGO_ENV", "development").lower()
    if django_env in ("", "development", "dev", "local"):
        if not env_map.get("UNIMIND_CONTENT_INSTITUTION_ID"):
            _set_env_value(env_path, "UNIMIND_CONTENT_INSTITUTION_ID", "global")
            print("[autofix] set UNIMIND_CONTENT_INSTITUTION_ID=global in backend/.env (avoid dev 403)")
        if not main_env.exists() or main_env == env_path:
            pass
        elif not _parse_env_lines(main_env).get("UNIMIND_CONTENT_INSTITUTION_ID"):
            _set_env_value(main_env, "UNIMIND_CONTENT_INSTITUTION_ID", "global")
            print("[autofix] synced UNIMIND_CONTENT_INSTITUTION_ID=global to main backend/.env")

    for required_key in ("LLM_API_KEY", "REDIS_URL"):
        if not env_map.get(required_key):
            print(f"[WARN] backend/.env 中 {required_key} 为空，相关功能可能不可用")


def ensure_dev_db_and_migrations(worktree_root: Path, main_root: Path, seed_from: Path | None) -> None:
    """确保 db.sqlite3 存在并同步全部迁移。"""
    backend_dir = worktree_root / "backend"
    venv_python = backend_dir / ".venv/bin/python"
    if not venv_python.exists():
        raise SystemExit(f"[ERROR] 找不到 {venv_python}，请先运行 bash scripts/bootstrap_backend.sh")

    db_path = backend_dir / "db.sqlite3"
    if not db_path.exists():
        candidate = (seed_from / "backend/db.sqlite3") if seed_from else (main_root / "backend/db.sqlite3")
        if candidate.exists():
            shutil.copy2(candidate, db_path)
            print(f"[autofix] initialized backend/db.sqlite3 from {candidate}")
            media_src = candidate.parent / "media"
            media_dst = backend_dir / "media"
            if media_src.exists() and not media_dst.exists():
                shutil.copytree(media_src, media_dst)
                print(f"[autofix] initialized backend/media from {media_src}")

    subprocess.run([str(venv_python), "manage.py", "migrate", "--noinput"], cwd=backend_dir, check=True)
    subprocess.run([str(venv_python), "manage.py", "check"], cwd=backend_dir, check=True)
    print("[ok] Django migrate & check passed")


def check_redis_alive(host: str = "127.0.0.1", port: int = 6379) -> None:
    """确认本地 Redis 可连；若不可连则报错提示。"""
    try:
        with socket.create_connection((host, port), timeout=2):
            print(f"[ok] Redis reachable at {host}:{port}")
    except OSError as exc:
        raise SystemExit(f"[ERROR] Redis {host}:{port} 不可连 ({exc})，请先启动 redis-server")


def cleanup_stale_processes(worktree_root: Path) -> None:
    """清理本机占着 8000/5173 或旧 worktree 挂在默认 Redis 上的陈旧 Celery/后端/前端进程。"""
    for port in (8000, 5173):
        res = _run(["lsof", "-t", f"-iTCP:{port}", "-sTCP:LISTEN"], check=False)
        for pid in res.stdout.split():
            if pid.isdigit():
                subprocess.run(["kill", pid], check=False)
                print(f"[cleanup] stopped listener PID {pid} on port {port}")

    # 仅清理 UniMind 的旧 Celery worker，避免多 worktree 共用 6379 抢任务（保留独立端口 6399 的调试实例）
    ps_res = _run(["ps", "-axo", "pid=,command="], check=False)
    for line in ps_res.stdout.splitlines():
        line = line.strip()
        if not line or "celery" not in line or "school_system" not in line:
            continue
        if "kb-debug@%h" in line:
            continue
        pid_str = line.split(None, 1)[0]
        if pid_str.isdigit():
            subprocess.run(["kill", pid_str], check=False)
            print(f"[cleanup] stopped stale Celery worker PID {pid_str}")


def run_smoke_check(worktree_root: Path, demo_email: str, backend_port: int, frontend_port: int) -> None:
    """对已启动的前后端与 Celery 执行真实冒烟验证，提前拦截 403/500/Celery 异常。"""
    frontend_url = f"http://127.0.0.1:{frontend_port}/xiaoyu"
    try:
        with urllib.request.urlopen(frontend_url, timeout=5) as resp:
            if resp.status != 200:
                raise SystemExit(f"[FAIL] Frontend {frontend_url} returned {resp.status}")
            print(f"[ok] Frontend {frontend_url} -> 200")
    except urllib.error.URLError as exc:
        raise SystemExit(f"[FAIL] Frontend {frontend_url} unreachable: {exc}")

    backend_dir = worktree_root / "backend"
    venv_python = backend_dir / ".venv/bin/python"
    venv_celery = backend_dir / ".venv/bin/celery"

    ping = _run([str(venv_celery), "-A", "school_system", "inspect", "ping", "-t", "3"], cwd=backend_dir, check=False)
    if ping.returncode != 0 or "pong" not in ping.stdout:
        raise SystemExit(f"[FAIL] Celery ping failed:\n{ping.stdout}\n{ping.stderr}")
    online_nodes = ping.stdout.count("OK")
    print(f"[ok] Celery ping passed ({online_nodes} node online)")
    if online_nodes > 1:
        print("[WARN] 检测到多个 Celery 节点同时在线，可能与其它 worktree 抢任务！")

    # 通过 DRF APIClient + 真实 settings/DB 验证 demo 账号核心路由（含 403 检查）
    smoke_code = f"""
import sys
from rest_framework.test import APIClient
from users.models import User
from ai_assistant.models import ConversationProject

u = User.objects.filter(email={demo_email!r}).first()
if not u:
    print('[FAIL] demo user not found:', {demo_email!r})
    sys.exit(1)
c = APIClient()
c.force_authenticate(user=u)
checks = ['/api/users/me/', '/api/ai/projects/', '/api/notes/notebooks/', '/api/knowledge-builder/']
proj = ConversationProject.objects.filter(user=u).order_by('id').first()
if proj:
    checks.append(f'/api/ai/projects/{{proj.id}}/learning/')
for path in checks:
    r = c.get(path, HTTP_HOST='127.0.0.1:{backend_port}')
    print(f'  GET {{path}} -> {{r.status_code}}')
    if r.status_code >= 400:
        print('  BODY:', r.content.decode('utf-8', 'ignore')[:300])
        sys.exit(2)
"""
    res = _run([str(venv_python), "manage.py", "shell", "-c", smoke_code], cwd=backend_dir, check=False)
    print(res.stdout.strip())
    if res.returncode != 0:
        raise SystemExit(f"[FAIL] Backend route smoke check failed:\n{res.stderr}")
    print("[ok] All core API smoke checks returned 2xx")


def main() -> None:
    parser = argparse.ArgumentParser(description="UniMind 本地/Worktree 开发环境自愈与检查")
    parser.add_argument("--repo", default=str(Path(__file__).resolve().parent.parent), help="目标仓库或 worktree 根目录")
    parser.add_argument("--seed-from", default=None, help="可选：初始化 db.sqlite3/media 的源目录")
    parser.add_argument("--cleanup-stale", action="store_true", help="清理占用的 8000/5173 与旧 Celery 进程")
    parser.add_argument("--smoke-check", action="store_true", help="检查已启动的前后端及 Celery 冒烟健康状态")
    parser.add_argument("--demo-email", default="demo@unimind.ai")
    parser.add_argument("--backend-port", type=int, default=8000)
    parser.add_argument("--frontend-port", type=int, default=5173)
    args = parser.parse_args()

    worktree_root, main_root = resolve_repo_paths(Path(args.repo))
    print(f"[info] worktree={worktree_root} (main={main_root})")

    if args.cleanup_stale:
        cleanup_stale_processes(worktree_root)

    ensure_worktree_symlinks(worktree_root, main_root)
    ensure_backend_env(worktree_root, main_root)
    check_redis_alive()
    ensure_dev_db_and_migrations(worktree_root, main_root, Path(args.seed_from) if args.seed_from else None)

    if args.smoke_check:
        run_smoke_check(worktree_root, args.demo_email, args.backend_port, args.frontend_port)


if __name__ == "__main__":
    main()
