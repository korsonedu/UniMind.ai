import { spawn, type ChildProcess } from 'node:child_process';
import { constants } from 'node:fs';
import { access, lstat, mkdir } from 'node:fs/promises';
import { isAbsolute, resolve } from 'node:path';
import { parseArgs } from 'node:util';
import { disableCodexBridge, setCodexBridgeEnabled } from './codex-bridge';

const backendDirectory = resolve(__dirname, '../../../backend');
const usage = '用法 npm --prefix frontend/electron run dev:local-codex -- '
  + '[--bind 127.0.0.1:8000] [--python /虚拟环境/bin/python] [--beat] [--solo | --eager]';

const validateDevelopmentTarget = `
import os
import re
import sys
from urllib.parse import urlsplit
from dotenv import load_dotenv

load_dotenv(dotenv_path=".env")
if os.getenv("DJANGO_ENV", "development").strip().lower() in ("production", "prod"):
    sys.exit(2)
os.environ["DJANGO_ENV"] = "development"
os.environ["DEBUG"] = "1"
os.environ["DJANGO_SETTINGS_MODULE"] = "school_system.settings"

from school_system import celery_app, settings

local_hosts = ('127.0.0.1', 'localhost', '::1')

def local_endpoint(url):
    endpoint = urlsplit(url)
    return endpoint.hostname in local_hosts or (
        endpoint.scheme == 'unix' and not endpoint.netloc and endpoint.path.startswith('/')
    )

def local_result_endpoint(url):
    endpoint = urlsplit(url)
    return local_endpoint(url) or (
        endpoint.scheme in ('db+sqlite', 'db+sqlite+pysqlite', 'file') and not endpoint.netloc
    )

database = settings.DATABASES['default']
db_host = database.get('HOST') or ''
if settings.IS_PROD:
    sys.exit(2)
if database['ENGINE'] != 'django.db.backends.sqlite3' and db_host not in (*local_hosts, '') and not db_host.startswith('/'):
    sys.exit(3)
eager = sys.argv[1] == 'eager'
if not eager and not all(
    local_endpoint(url)
    for broker in (celery_app.conf.broker_read_url, celery_app.conf.broker_write_url)
    for url in broker.split(';')
):
    sys.exit(4)
cache = settings.CACHES['default']
if cache['BACKEND'] == 'django.core.cache.backends.redis.RedisCache' and not all(
    local_endpoint(url) for url in re.split('[;,]', cache['LOCATION'])
):
    sys.exit(5)
result = celery_app.conf.result_backend
local_result_modes = (None, '', 'cache+memory://', 'rpc://', 'disabled://')
if (not eager or os.getenv('CELERY_RESULT_BACKEND')) and result not in local_result_modes:
    if not all(local_result_endpoint(url) for url in result.split(';')):
        sys.exit(6)
`;

class LauncherError extends Error {}

function launchOptions() {
  let options;
  try {
    options = parseArgs({
      options: {
        help: { type: 'boolean', short: 'h' },
        bind: { type: 'string', default: '127.0.0.1:8000' },
        python: { type: 'string' },
        beat: { type: 'boolean' },
        solo: { type: 'boolean' },
        eager: { type: 'boolean' },
      },
    }).values;
  } catch {
    throw new LauncherError(usage);
  }
  const port = Number(/^(?:127\.0\.0\.1|localhost):(\d{1,5})$/.exec(options.bind)?.[1]);
  if (!Number.isInteger(port) || port < 1 || port > 65_535) {
    throw new LauncherError('Django 地址必须是本机回环地址，例如 127.0.0.1:8000。');
  }
  if (options.eager && (options.beat || options.solo)) {
    throw new LauncherError('--eager 仅用于同步测试，不能与 --beat 或 --solo 同时使用。');
  }
  const virtualenv = process.env.VIRTUAL_ENV || resolve(backendDirectory, '.venv');
  const python = options.python || resolve(virtualenv, process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python');
  if (!isAbsolute(python)) throw new LauncherError('--python 需要虚拟环境内 Python 的绝对路径。');
  return { ...options, python, bind: `127.0.0.1:${port}` };
}

async function checkDevelopmentTarget(python: string, eager: boolean): Promise<void> {
  try {
    await access(python, constants.X_OK);
  } catch {
    throw new LauncherError('未找到可执行的 Python。请创建 backend/.venv，或用 --python 指定虚拟环境。');
  }
  const code = await new Promise<number | null>((done) => {
    const child = spawn(python, ['-c', validateDevelopmentTarget, eager ? 'eager' : 'worker'], {
      cwd: backendDirectory, stdio: 'ignore', windowsHide: true, timeout: 5_000,
    });
    child.once('error', () => done(null));
    child.once('exit', done);
  });
  if (code === 0) return;
  if (code === 2) throw new LauncherError('本地 Codex 启动器需要开发环境。当前 Django 配置为生产环境。');
  if (code === 3) throw new LauncherError('本地 Codex 启动器需要本机数据库，请检查 Django 数据库地址。');
  if (code === 4) throw new LauncherError('本地 Codex 启动器需要本机 Celery broker，请检查 Redis 或 broker 地址。');
  if (code === 5) throw new LauncherError('本地 Codex 启动器需要本机 Django 缓存，请检查 CACHE_REDIS_URL。');
  if (code === 6) throw new LauncherError('本地 Codex 启动器需要本机 Celery 结果存储，请检查 CELERY_RESULT_BACKEND。');
  throw new LauncherError('无法检查本机 Django 配置，请确认 Python 依赖和 backend/.env。');
}

async function beatSchedule(bind: string): Promise<string> {
  const directory = resolve(backendDirectory, '.cache', 'local-codex', bind.replace(':', '-'));
  try {
    await mkdir(directory, { recursive: true, mode: 0o700 });
    const info = await lstat(directory);
    if (!info.isDirectory() || (process.platform !== 'win32' && (info.mode & 0o077))) {
      throw new Error('Insecure schedule directory');
    }
  } catch {
    throw new LauncherError('无法在本机缓存中创建私有 Celery beat 调度目录。');
  }
  return resolve(directory, 'celerybeat-schedule');
}

type ProcessExit = { name: string; code: number };
type ManagedProcess = { child: ChildProcess; finished: Promise<ProcessExit> };
const processGroups = process.platform !== 'win32';

function start(
  name: string, python: string, args: string[], env: NodeJS.ProcessEnv,
): ManagedProcess {
  const child = spawn(python, args, {
    cwd: backendDirectory, env, stdio: ['ignore', 'inherit', 'inherit'],
    detached: processGroups, windowsHide: true,
  });
  const finished = new Promise<ProcessExit>((done) => {
    child.once('error', () => done({ name, code: 1 }));
    child.once('exit', code => done({ name, code: code || 1 }));
  });
  return { child, finished };
}

function signalChild(child: ChildProcess, signal: NodeJS.Signals): void {
  if (!child.pid) return;
  try {
    if (processGroups) process.kill(-child.pid, signal);
    else child.kill(signal);
  } catch {
    // The child and its process group may have exited already.
  }
}

async function stopChildren(children: ManagedProcess[], signal: NodeJS.Signals): Promise<void> {
  if (!children.length) return;
  for (const { child } of children) signalChild(child, signal);
  const finished = Promise.all(children.map(child => child.finished));
  let timer: NodeJS.Timeout | undefined;
  const stopped = await Promise.race([
    finished.then(() => true),
    new Promise<boolean>(done => { timer = setTimeout(() => done(false), 8_000); }),
  ]);
  clearTimeout(timer);
  if (stopped) return;
  for (const { child } of children) signalChild(child, 'SIGKILL');
  await finished;
}

async function main(): Promise<number> {
  const options = launchOptions();
  if (options.help) {
    console.log(usage);
    console.log('默认启动 Django 和真实 Celery worker。--beat 同时启动 Celery beat，--eager 仅用于同步测试。');
    return 0;
  }
  const children: ManagedProcess[] = [];
  let signal: NodeJS.Signals | undefined;
  let notifyStop: () => void = () => {};
  const stop = new Promise<void>(done => { notifyStop = done; });
  const onInterrupt = () => { signal = 'SIGINT'; notifyStop(); };
  const onTerminate = () => { signal = 'SIGTERM'; notifyStop(); };
  process.once('SIGINT', onInterrupt);
  process.once('SIGTERM', onTerminate);

  try {
    await checkDevelopmentTarget(options.python, options.eager === true);
    const schedule = options.beat && await beatSchedule(options.bind);
    if (!signal) {
      const bridge = await setCodexBridgeEnabled(true);
      if (!bridge.enabled || !bridge.localProxyUrl || !bridge.token) {
        throw new LauncherError('未能启动本地 Codex 桥接。');
      }
      if (!signal) {
        const env: NodeJS.ProcessEnv = {
          ...process.env,
          DJANGO_SETTINGS_MODULE: 'school_system.settings',
          DJANGO_ENV: 'development',
          DEBUG: '1',
          UNIMIND_LEARNING_RUNTIME: 'ulr',
          UNIMIND_LOCAL_CODEX_BRIDGE_ENABLED: '1',
          UNIMIND_LOCAL_CODEX_INSTANCE_URL: bridge.localProxyUrl,
          UNIMIND_LOCAL_CODEX_INSTANCE_TOKEN: bridge.token,
          CELERY_TASK_ALWAYS_EAGER: options.eager ? '1' : '0',
          MEM0_TELEMETRY: process.env.MEM0_TELEMETRY ?? 'false',
        };
        children.push(start('Django', options.python, ['manage.py', 'runserver', options.bind, '--noreload'], env));
        if (!options.eager) {
          const celery = ['-m', 'celery', '-A', 'school_system', 'worker', '--loglevel=INFO'];
          if (options.solo) celery.push('--pool=solo');
          children.push(start('Celery worker', options.python, celery, env));
        }
        if (schedule) {
          children.push(start('Celery beat', options.python, ['-m', 'celery', '-A', 'school_system',
            'beat', '--loglevel=INFO', '--schedule', schedule], env));
        }
        console.log(`正在启动本机 Codex 实例。Django 将监听 http://${options.bind}。`);
        const exited = await Promise.race([stop, ...children.map(child => child.finished)]);
        if (exited) {
          console.error(`${exited.name} 已退出，正在停止本机 Codex 实例。`);
          return exited.code;
        }
      }
    }
    return signal === 'SIGINT' ? 130 : 143;
  } finally {
    disableCodexBridge();
    await stopChildren(children, signal || 'SIGTERM');
    process.removeListener('SIGINT', onInterrupt);
    process.removeListener('SIGTERM', onTerminate);
  }
}

void main().then(code => {
  process.exitCode = code;
}, (error: unknown) => {
  console.error(error instanceof LauncherError ? error.message : '无法启用本地 Codex。请确认已安装 Codex CLI 并使用 ChatGPT 登录。');
  process.exitCode = 1;
});
