import { spawn } from 'node:child_process';
import { createHash, randomBytes, randomUUID, timingSafeEqual } from 'node:crypto';
import { constants } from 'node:fs';
import { access, mkdir, mkdtemp, rm, symlink, writeFile } from 'node:fs/promises';
import { createServer, type IncomingMessage, type Server, type ServerResponse } from 'node:http';
import { homedir, tmpdir } from 'node:os';
import { delimiter, isAbsolute, join, resolve } from 'node:path';
import { createInterface } from 'node:readline';

const endpoint = '/v1/chat/completions';
const executionsEndpoint = '/v1/executions';
const uuidPattern = '[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}';
const executionIdPattern = new RegExp(`^${uuidPattern}$`);
const executionRoute = new RegExp(`^${executionsEndpoint}/(${uuidPattern})(/cancel)?$`);
const loopback = '127.0.0.1';
const maxRequestBytes = 16 * 1024 * 1024;
const maxOutputBytes = 8 * 1024 * 1024;
const maxConcurrentTasks = 4;
const maxRetainedExecutions = 16;
const executionRetentionMs = 5 * 60_000;
const defaultTaskTimeoutMs = 180_000;
const defaultHeartbeatIntervalMs = 5_000;
const maxTimerMs = 2_147_483_647;
const instruction = 'You provide text or structured answers for UniMind. Use only the input provided for this completion. '
  + 'Do not access local files, invoke native Codex tools, execute commands, open network connections, or use other agents. '
  + 'Application function calls, when requested, must be returned as JSON for the application to handle.';

type JsonObject = Record<string, unknown>;
type ToolCall = { id: string; type: 'function'; function: { name: string; arguments: string } };
type Usage = { prompt_tokens: number; completion_tokens: number; total_tokens: number };
type Completion = {
  id: string;
  object: 'chat.completion';
  created: number;
  model: string;
  choices: Array<{
    index: number;
    message: { role: 'assistant'; content: string | null; tool_calls?: ToolCall[] };
    finish_reason: 'stop' | 'tool_calls';
  }>;
  usage: Usage;
};

export type CodexStatus = {
  available: boolean;
  loggedIn: boolean;
  version?: string;
  localProxyUrl?: string;
  error?: string;
};
export type CodexBridgeState = { enabled: boolean; localProxyUrl?: string; token?: string };

type Image = { extension: 'png' | 'jpg'; base64: string };
type Task = { prompt: string; schema?: JsonObject; images?: Image[]; model?: string };
type Phase = 'cli_started_at' | 'first_cli_event_at' | 'first_reasoning_at' | 'cli_completed_at'
  | 'cli_exited_at' | 'response_written_at';
type Stage = 'cli_event' | 'reasoning';
type Trace = {
  execution_id: string;
  build_id?: string;
  block_code?: string;
  attempt_id?: string;
  startedAt: number;
  progress: Partial<Record<Phase, string>>;
};
type Attempt = {
  trace: Trace;
  deadline: number;
  signal?: AbortSignal;
  onText?: (text: string) => void;
  onProgress?: (stage: Stage) => void;
};
type ExecutionOutcome = { status: 'completed'; result: Completion }
  | { status: 'failed' | 'cancelled'; error: ReturnType<typeof errorDetails> };
type Execution = {
  trace: Trace;
  fingerprint?: string;
  controller: AbortController;
  outcome?: ExecutionOutcome;
  expiration?: ReturnType<typeof setTimeout>;
};
type Session = {
  binary: string;
  disabledFeatures: string[];
  server: Server;
  port: number;
  token: string;
  active: Set<AbortController>;
  executions: Map<string, Execution>;
  taskTimeoutMs: number;
  heartbeatIntervalMs: number;
};

class BridgeError extends Error {
  constructor(readonly status: number, message: string, readonly code = 'bridge_error') {
    super(message);
  }
}

let session: Session | undefined;
let starting: Promise<CodexBridgeState> | undefined;
let generation = 0;

function milliseconds(value: string): number | undefined {
  if (!/^[1-9]\d*$/.test(value)) return undefined;
  const number = Number(value);
  return number <= maxTimerMs ? number : undefined;
}

function timerSetting(name: string, defaultValue: number): number {
  const value = process.env[name];
  if (value === undefined) return defaultValue;
  const parsed = milliseconds(value);
  if (parsed === undefined) throw new BridgeError(503, `${name} 必须为有效的正整数毫秒数。`);
  return parsed;
}

function traceHeader(req: IncomingMessage | undefined, key: string): string | undefined {
  const value = req?.headers[`x-unimind-${key}`];
  return typeof value === 'string' && /^[A-Za-z0-9_.:-]{1,128}$/.test(value) ? value : undefined;
}

function createAttempt(activeSession: Session, req?: IncomingMessage): Attempt {
  const startedAt = performance.now();
  const executionId = req?.headers['x-unimind-execution-id'];
  if (executionId !== undefined && (typeof executionId !== 'string' || !executionIdPattern.test(executionId))) {
    throw invalidPayload();
  }
  const requested = req?.headers['x-unimind-attempt-timeout-ms'];
  let timeout = activeSession.taskTimeoutMs;
  if (requested !== undefined) {
    const parsed = typeof requested === 'string' ? milliseconds(requested) : undefined;
    if (parsed === undefined) throw invalidPayload();
    timeout = Math.min(timeout, parsed);
  }
  return {
    deadline: startedAt + timeout,
    trace: {
      execution_id: executionId ?? randomUUID(),
      build_id: traceHeader(req, 'build-id'),
      block_code: traceHeader(req, 'block-code'),
      attempt_id: traceHeader(req, 'attempt-id'),
      startedAt,
      progress: {},
    },
  };
}

function recordPhase(trace: Trace, phase: Phase, details?: JsonObject): boolean {
  if (trace.progress[phase]) return false;
  const { startedAt, progress, ...ids } = trace;
  const timestamp = new Date().toISOString();
  progress[phase] = timestamp;
  console.info('[unimind.codex]', {
    ...ids, event: phase, timestamp, elapsed_ms: Math.round(performance.now() - startedAt), ...details,
  });
  return true;
}

function deadlineError(): BridgeError {
  return new BridgeError(504, '本地 Codex 请求超时。', 'attempt_deadline_exceeded');
}

function cancelledError(): BridgeError {
  return new BridgeError(503, '本地 Codex 请求已取消。', 'cancelled');
}

function abortReason(signal: AbortSignal): BridgeError {
  return signal.reason instanceof BridgeError ? signal.reason : cancelledError();
}

function checkAttempt(attempt: Attempt): void {
  if (attempt.signal?.aborted) throw abortReason(attempt.signal);
  if (performance.now() >= attempt.deadline) throw deadlineError();
}

function object(value: unknown): value is JsonObject {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function parseObject(value: string): JsonObject {
  const decoded: unknown = JSON.parse(value);
  if (!object(decoded)) throw new TypeError('Expected a JSON object');
  return decoded;
}

function codexPaths(): string[] {
  return [
    ...new Set([
      ...(process.env.PATH ?? '').split(delimiter),
      '/opt/homebrew/bin',
      '/usr/local/bin',
      join(homedir(), '.npm-global', 'bin'),
      join(homedir(), '.local', 'bin'),
      ...(process.platform === 'win32' && process.env.APPDATA ? [join(process.env.APPDATA, 'npm')] : []),
    ].filter(isAbsolute)),
  ];
}

function codexEnvironment(cwd: string, isolatedHome?: string): NodeJS.ProcessEnv {
  // CLI authentication reads its own local store. Provider keys and host config overrides are never inherited.
  const env: NodeJS.ProcessEnv = { PATH: codexPaths().join(delimiter), HOME: homedir(), PWD: cwd };
  for (const key of [
    'CODEX_HOME', 'USERPROFILE', 'APPDATA', 'LOCALAPPDATA', 'SystemRoot', 'SystemDrive',
    'HOMEDRIVE', 'HOMEPATH', 'TMP', 'TEMP', 'TMPDIR', 'LANG', 'LC_ALL', 'LC_CTYPE',
  ]) {
    if (process.env[key]) env[key] = process.env[key];
  }
  if (isolatedHome) {
    env.CODEX_HOME = isolatedHome;
    env.HOME = cwd;
    if (process.platform === 'win32') env.USERPROFILE = cwd;
  }
  return env;
}

async function findCodexBinary(): Promise<string | undefined> {
  const executable = process.platform === 'win32' ? 'codex.exe' : 'codex';
  const architecture = { x64: 'x86_64', arm64: 'aarch64' }[process.arch as 'x64' | 'arm64'];
  for (const path of codexPaths()) {
    const candidates = [join(path, executable)];
    if (process.platform === 'win32' && architecture) {
      const npmPackage = join(path, 'node_modules', '@openai');
      const triple = `${architecture}-pc-windows-msvc`;
      candidates.push(
        join(npmPackage, `codex-win32-${process.arch}`, 'vendor', triple, 'bin', executable),
        join(npmPackage, 'codex', 'node_modules', '@openai', `codex-win32-${process.arch}`, 'vendor', triple, 'bin', executable),
        join(npmPackage, 'codex', 'vendor', triple, 'bin', executable),
      );
    }
    for (const candidate of candidates) {
      try {
        await access(candidate, constants.X_OK);
        return candidate;
      } catch {
        // A packaged app often has a shorter PATH than an interactive shell.
      }
    }
  }
}

function probe(binary: string, args: string[]): Promise<string> {
  return new Promise(resolveProbe => {
    const cwd = homedir();
    const child = spawn(binary, args, {
      cwd, env: codexEnvironment(cwd), stdio: ['ignore', 'pipe', 'pipe'],
      timeout: 5_000, killSignal: 'SIGKILL', windowsHide: true,
    });
    let output = '';
    const add = (chunk: string) => {
      output += chunk;
      if (output.length > 64 * 1024) child.kill('SIGKILL');
    };
    child.stdout.setEncoding('utf8').on('data', add);
    child.stderr.setEncoding('utf8').on('data', add);
    child.on('error', () => resolveProbe(''));
    child.on('close', code => resolveProbe(code === 0 ? output : ''));
  });
}

async function inspectCodex(): Promise<{ status: CodexStatus; binary?: string; disabledFeatures?: string[] }> {
  const binary = await findCodexBinary();
  if (!binary) return { status: { available: false, loggedIn: false, error: '未找到本机 Codex CLI。' } };

  const [versionOutput, loginOutput, help, features] = await Promise.all([
    probe(binary, ['--version']),
    probe(binary, ['--no-daemon', '-c', 'cli_auth_credentials_store="file"', 'login', 'status']),
    probe(binary, ['--no-daemon', 'exec', '--help']),
    probe(binary, ['--no-daemon', 'features', 'list']),
  ]);
  const version = /^codex-cli ([\w.+-]{1,64})\s*$/m.exec(versionOutput)?.[1];
  const loggedIn = /^Logged in using ChatGPT\s*$/m.test(loginOutput);
  const featureNames = new Set(features.split('\n').map(line => /^([a-z][a-z_\d]*)\s+.+\s+(?:true|false)\s*$/.exec(line)?.[1]));
  const disabled = capabilityFlags.filter(feature => featureNames.has(feature));
  const supported = featureNames.has('shell_tool') && [
    '--ignore-user-config', '--ignore-rules', '--ephemeral', '--skip-git-repo-check',
    '--sandbox', '--disable', '--json', '--output-schema',
  ].every(flag => help.includes(flag));
  const error = !version || !supported
    ? '本机 Codex CLI 版本不支持安全的桌面桥接，请更新 Codex CLI。'
    : loggedIn ? undefined : '请在本机 Codex CLI 中使用 ChatGPT 账号登录。';
  return { status: { available: true, loggedIn, version, error }, binary, disabledFeatures: disabled };
}

function proxyUrl(activeSession: Session): string {
  return `http://${loopback}:${activeSession.port}${endpoint}`;
}

export async function getCodexStatus(): Promise<CodexStatus> {
  const { status } = await inspectCodex();
  return { ...status, ...(session ? { localProxyUrl: proxyUrl(session) } : {}) };
}

function bridgeState(activeSession: Session): CodexBridgeState {
  return { enabled: true, localProxyUrl: proxyUrl(activeSession), token: activeSession.token };
}

export function disableCodexBridge(): void {
  generation += 1;
  starting = undefined;
  if (!session) return;
  const current = session;
  session = undefined;
  for (const controller of current.active) controller.abort(cancelledError());
  for (const execution of current.executions.values()) clearTimeout(execution.expiration);
  current.executions.clear();
  current.server.close();
  current.server.closeAllConnections();
}

async function startBridge(requestedGeneration: number): Promise<CodexBridgeState> {
  const { status, binary, disabledFeatures } = await inspectCodex();
  if (requestedGeneration !== generation) return { enabled: false };
  if (status.error || !binary || !disabledFeatures) throw new BridgeError(503, status.error ?? '本机 Codex CLI 无法启动。');
  const taskTimeoutMs = timerSetting('UNIMIND_CODEX_ATTEMPT_HARD_TIMEOUT_MS', defaultTaskTimeoutMs);
  const heartbeatIntervalMs = timerSetting('UNIMIND_CODEX_HEARTBEAT_INTERVAL_MS', defaultHeartbeatIntervalMs);
  const token = randomBytes(32).toString('base64url');
  const server = createServer({ headersTimeout: 10_000, requestTimeout: 30_000 }, (req, res) => {
    if (!session || session.server !== server) {
      sendError(res, new BridgeError(503, '本地 Codex 桥接未启用。'));
      return;
    }
    void handleRequest(session, req, res);
  });

  await new Promise<void>((resolveListen, reject) => {
    server.once('error', () => reject(new BridgeError(503, '无法启动本地 Codex 桥接。')));
    server.listen(0, loopback, resolveListen);
  });
  const address = server.address();
  if (requestedGeneration !== generation || !address || typeof address === 'string') {
    server.close();
    return { enabled: false };
  }
  session = {
    binary, disabledFeatures, server, port: address.port, token, active: new Set(),
    executions: new Map(), taskTimeoutMs, heartbeatIntervalMs,
  };
  return bridgeState(session);
}

export async function setCodexBridgeEnabled(enabled: boolean): Promise<CodexBridgeState> {
  if (!enabled) {
    disableCodexBridge();
    return { enabled: false };
  }
  if (session) return bridgeState(session);
  if (starting) return starting;
  const pending = startBridge(generation);
  starting = pending;
  try {
    return await pending;
  } finally {
    if (starting === pending) starting = undefined;
  }
}

function invalidPayload(): BridgeError {
  return new BridgeError(400, '本地 Codex 收到无效的 Chat Completions 请求。', 'invalid_request');
}

function tooLarge(): BridgeError {
  return new BridgeError(413, '本地 Codex 请求内容过大。');
}

function boundedValue(value: unknown): void {
  let encoded: string | undefined;
  try {
    encoded = JSON.stringify(value);
  } catch {
    throw invalidPayload();
  }
  if (encoded !== undefined && Buffer.byteLength(encoded) > maxRequestBytes) throw tooLarge();
}

function readImage(part: JsonObject): Image {
  const url = object(part.image_url) && part.image_url.url;
  const match = typeof url === 'string' && /^data:image\/(png|jpeg);base64,([A-Za-z0-9+/]+={0,2})$/.exec(url);
  if (!match) throw new BridgeError(400, '本地 Codex 只接受内嵌的 PNG 或 JPEG 图片。');
  return { extension: match[1] === 'png' ? 'png' : 'jpg', base64: match[2] };
}

function parseMessages(messages: unknown): { messages: JsonObject[]; images: Image[] } {
  if (!Array.isArray(messages) || messages.length === 0) throw invalidPayload();
  const images: Image[] = [];
  const safeMessages = messages.map(message => {
    if (!object(message) || typeof message.role !== 'string'
      || !['system', 'developer', 'user', 'assistant', 'tool'].includes(message.role)) throw invalidPayload();
    let content: unknown = message.content;
    if (Array.isArray(content)) {
      content = content.map(part => {
        if (!object(part)) throw invalidPayload();
        if (part.type === 'text' && typeof part.text === 'string') return { type: 'text', text: part.text };
        if (part.type !== 'image_url') throw invalidPayload();
        images.push(readImage(part));
        return { type: 'text', text: `[Attached image ${images.length}]` };
      });
    } else if (typeof content !== 'string' && !(message.role === 'assistant' && content == null)) {
      throw invalidPayload();
    }
    const safeMessage: JsonObject = { role: message.role, content: content ?? null };
    if (message.role === 'assistant' && Array.isArray(message.tool_calls)) {
      safeMessage.tool_calls = message.tool_calls;
    }
    if (message.role === 'tool' && typeof message.tool_call_id === 'string') {
      safeMessage.tool_call_id = message.tool_call_id;
    }
    return safeMessage;
  });
  return { messages: safeMessages, images };
}

function parseFunctions(tools: unknown, toolChoice: unknown) {
  if (tools === undefined || tools === null) return [];
  if (!Array.isArray(tools)) throw invalidPayload();
  const functions = tools.map(tool => {
    if (!object(tool) || tool.type !== 'function' || !object(tool.function)
      || typeof tool.function.name !== 'string' || !/^[A-Za-z0-9_-]{1,64}$/.test(tool.function.name)) {
      throw invalidPayload();
    }
    return tool.function as JsonObject & { name: string };
  });
  if (toolChoice === 'none') return [];
  if (object(toolChoice)) {
    const name = object(toolChoice.function) && toolChoice.function.name;
    const selected = functions.filter(func => func.name === name);
    if (selected.length !== 1) throw invalidPayload();
    return selected;
  }
  return functions;
}

function functionSchema(names: string[]): JsonObject {
  return {
    type: 'object',
    properties: {
      content: { type: 'string' },
      tool_calls: {
        type: 'array',
        items: {
          type: 'object',
          properties: { name: { type: 'string', enum: names }, arguments: { type: 'string' } },
          required: ['name', 'arguments'],
          additionalProperties: false,
        },
      },
    },
    required: ['content', 'tool_calls'],
    additionalProperties: false,
  };
}

function prepareCompletion(payload: unknown) {
  boundedValue(payload);
  if (!object(payload)) throw invalidPayload();
  const { messages, images } = parseMessages(payload.messages);
  const functions = parseFunctions(payload.tools, payload.tool_choice);
  const functionNames = functions.map(func => func.name);
  const required = payload.tool_choice === 'required' || object(payload.tool_choice);
  if (required && functions.length === 0) throw invalidPayload();
  const format = payload.response_format;
  const json = object(format) && (format.type === 'json_object' || format.type === 'json_schema');
  const model = payload.model ?? 'codex';
  if (typeof model !== 'string' || !/^[a-zA-Z0-9][A-Za-z0-9_.:-]{0,127}$/.test(model)) throw invalidPayload();
  let schema: JsonObject | undefined;
  if (functionNames.length) schema = functionSchema(functionNames);
  else if (object(format) && format.type === 'json_schema') {
    if (!object(format.json_schema) || !object(format.json_schema.schema)) throw invalidPayload();
    schema = format.json_schema.schema;
  }

  const constraints = functionNames.length
    ? 'Return a JSON object with content (string) and tool_calls (array). Each tool call has name and arguments, '
      + 'where arguments is a serialized JSON object. '
      + (required ? 'Return at least one application tool call.' : 'Use an empty array when no tool is needed.')
    : json ? 'Return a single JSON object as the final answer.' : 'Answer the last request using the supplied conversation.';
  const task: Task = {
    prompt: `${constraints}\n\n${JSON.stringify({ messages, ...(functionNames.length ? { functions } : {}) })}`,
    images, schema, model: model === 'codex' ? undefined : model,
  };
  return { task, model, functionNames, required, json, stream: payload.stream === true };
}

const capabilityFlags = [
  'shell_tool', 'apps', 'hooks', 'plugins', 'code_mode', 'code_mode_host', 'browser_use',
  'computer_use', 'multi_agent', 'multi_agent_v2', 'multi_agent_v3', 'image_generation', 'memories',
  'chronicle', 'goals', 'runtime_agent_instances', 'skill_search', 'skill_mcp_dependency_install',
  'unified_exec', 'tool_suggest', 'responses_websockets', 'view_image',
];

async function prepareCodexHome(cwd: string): Promise<string> {
  const originalHome = resolve(process.env.CODEX_HOME || join(homedir(), '.codex'));
  const isolatedHome = join(cwd, 'codex-home');
  try {
    await mkdir(isolatedHome, { mode: 0o700 });
    // Codex resolves the credential symlink on refresh. Share its native lock as well
    // so concurrent CLI sessions still coordinate writes to the original auth store.
    for (const file of ['auth.json', 'auth.lock']) {
      await symlink(join(originalHome, file), join(isolatedHome, file), 'file');
    }
  } catch {
    throw new BridgeError(503, '无法为本地 Codex 建立隔离的凭据目录。请检查系统的文件符号链接权限。');
  }
  return isolatedHome;
}

function requireCapacity(activeSession: Session): void {
  if (activeSession !== session) throw new BridgeError(503, '本地 Codex 桥接未启用。', 'upstream_5xx');
  if (activeSession.active.size >= maxConcurrentTasks) {
    throw new BridgeError(429, '本地 Codex 正在处理其他请求。', 'capacity');
  }
}

function cliError(): BridgeError {
  return new BridgeError(502, '本地 Codex 执行失败，请检查本机登录状态和可用配额。', 'upstream_5xx');
}

async function runTask(activeSession: Session, task: Task, attempt: Attempt): Promise<{ text: string; usage: Usage }> {
  requireCapacity(activeSession);
  checkAttempt(attempt);
  const controller = new AbortController();
  const requestSignal = attempt.signal;
  const abort = () => controller.abort(requestSignal && abortReason(requestSignal));
  requestSignal?.addEventListener('abort', abort, { once: true });
  const running = { ...attempt, signal: controller.signal };
  const timer = setTimeout(() => controller.abort(deadlineError()), Math.ceil(attempt.deadline - performance.now()));
  activeSession.active.add(controller);
  let cwd: string | undefined;
  let result: { text: string; usage: Usage };
  let cleanupFailed = false;
  try {
    cwd = await mkdtemp(join(tmpdir(), 'unimind-codex-'));
    checkAttempt(running);
    const isolatedHome = await prepareCodexHome(cwd);
    const args = [
      '--no-daemon', 'exec', '--ignore-user-config', '--ignore-rules', '--ephemeral', '--skip-git-repo-check',
      '--sandbox', 'read-only', '--json', '--color', 'never', '--strict-config',
      '-c', 'approval_policy="never"',
      '-c', 'cli_auth_credentials_store="file"',
      '-c', 'forced_login_method="chatgpt"',
      '-c', 'web_search="disabled"',
      '-c', 'project_doc_max_bytes=0',
      '-c', 'mcp_servers={}',
      '-c', `developer_instructions=${JSON.stringify(instruction)}`,
      ...activeSession.disabledFeatures.flatMap(feature => ['--disable', feature]),
    ];
    if (task.model) args.push('--model', task.model);
    if (task.schema) {
      const path = join(cwd, 'response-schema.json');
      await writeFile(path, JSON.stringify(task.schema), { mode: 0o600 });
      args.push('--output-schema', path);
    }
    for (const [index, image] of (task.images ?? []).entries()) {
      const path = join(cwd, `image-${index + 1}.${image.extension}`);
      await writeFile(path, Buffer.from(image.base64, 'base64'), { mode: 0o600 });
      args.push('--image', path);
    }
    args.push('-');
    checkAttempt(running);
    result = await invokeTask(activeSession.binary, args, cwd, isolatedHome, task.prompt, running);
  } catch (error) {
    checkAttempt(running);
    if (error instanceof BridgeError) throw error;
    throw cliError();
  } finally {
    try {
      if (cwd) await rm(cwd, { recursive: true, force: true });
    } catch {
      cleanupFailed = true;
    }
    clearTimeout(timer);
    requestSignal?.removeEventListener('abort', abort);
    activeSession.active.delete(controller);
  }
  if (cleanupFailed) {
    checkAttempt(running);
    throw new BridgeError(502, '无法清理本地 Codex 临时目录。', 'upstream_5xx');
  }
  return result;
}

function invokeTask(
  binary: string,
  args: string[],
  cwd: string,
  isolatedHome: string,
  prompt: string,
  attempt: Attempt & { signal: AbortSignal },
): Promise<{ text: string; usage: Usage }> {
  return new Promise((resolveTask, reject) => {
    const { signal, onText, onProgress, trace } = attempt;
    const child = spawn(binary, args, {
      cwd, env: codexEnvironment(cwd, isolatedHome), stdio: ['pipe', 'pipe', 'ignore'], windowsHide: true,
      detached: process.platform !== 'win32',
    });
    const lines = createInterface({ input: child.stdout, crlfDelay: Infinity });
    let failure: BridgeError | undefined;
    let finalText = '';
    let finalId: string | undefined;
    let emitted = '';
    let outputBytes = 0;
    let usage: Usage | undefined;
    const fail = (error: BridgeError) => {
      if (failure) return;
      failure = error;
      try {
        if (process.platform === 'win32' || !child.pid) child.kill('SIGKILL');
        else process.kill(-child.pid, 'SIGKILL');
      } catch {
        // The job may already have exited.
      }
    };
    const abort = () => fail(abortReason(signal));
    signal.addEventListener('abort', abort, { once: true });
    child.on('spawn', () => recordPhase(trace, 'cli_started_at'));
    child.on('error', () => fail(cliError()));
    child.stdin.on('error', () => fail(cliError()));
    child.stdout.on('data', (chunk: Buffer) => {
      outputBytes += chunk.length;
      if (outputBytes > maxOutputBytes) fail(cliError());
    });
    lines.on('line', line => {
      if (failure || outputBytes > maxOutputBytes) return;
      try {
        checkAttempt(attempt);
        const event = parseObject(line);
        if (recordPhase(trace, 'first_cli_event_at')) onProgress?.('cli_event');
        if (event.type === 'turn.failed') throw cliError();
        if (event.type === 'turn.completed' && object(event.usage)) {
          const input = event.usage.input_tokens;
          const output = event.usage.output_tokens;
          if (typeof input !== 'number' || typeof output !== 'number'
            || !Number.isSafeInteger(input) || !Number.isSafeInteger(output) || input < 0 || output < 0) {
            throw cliError();
          }
          usage = { prompt_tokens: input, completion_tokens: output, total_tokens: input + output };
          recordPhase(trace, 'cli_completed_at', usage);
        }
        if (!['item.updated', 'item.completed', 'item.started'].includes(String(event.type))) return;
        const item = event.item;
        if (!object(item)) throw cliError();
        if (item.type === 'reasoning') {
          if (recordPhase(trace, 'first_reasoning_at')) onProgress?.('reasoning');
          return;
        }
        // The CLI emits harmless warning items on some versions. Suppress their raw text.
        if (item.type === 'error') return;
        if (item.type !== 'agent_message') throw cliError();
        if (typeof item.text !== 'string' || item.phase === 'commentary') return;
        if (finalId && finalId !== item.id) throw cliError();
        if (event.type === 'item.completed') finalText = item.text;
        if (onText && item.phase === 'final_answer') {
          if (!item.text.startsWith(emitted)) throw cliError();
          if (typeof item.id === 'string') finalId = item.id;
          const delta = item.text.slice(emitted.length);
          if (delta) onText(delta);
          emitted = item.text;
        }
      } catch (error) {
        fail(error instanceof BridgeError ? error : cliError());
      }
    });
    child.on('close', (code, exitSignal) => {
      signal.removeEventListener('abort', abort);
      lines.close();
      recordPhase(trace, 'cli_exited_at', { exit_code: code, exit_signal: exitSignal, error_category: failure?.code });
      if (failure || code !== 0 || !usage || !finalText || !finalText.startsWith(emitted)) {
        reject(failure ?? cliError());
        return;
      }
      try {
        checkAttempt(attempt);
        const remaining = finalText.slice(emitted.length);
        if (remaining) onText?.(remaining);
        resolveTask({ text: finalText, usage });
      } catch (error) {
        reject(error);
      }
    });
    if (signal.aborted) abort();
    child.stdin.end(prompt);
  });
}

function completionMessage(text: string, options: ReturnType<typeof prepareCompletion>): Completion['choices'][number]['message'] {
  try {
    if (options.functionNames.length) {
      const result = parseObject(text);
      if (typeof result.content !== 'string' || !Array.isArray(result.tool_calls)
        || (options.required && result.tool_calls.length === 0)) throw invalidPayload();
      const toolCalls = result.tool_calls.map((tool): ToolCall => {
        if (!object(tool) || typeof tool.name !== 'string' || !options.functionNames.includes(tool.name)
          || typeof tool.arguments !== 'string') throw invalidPayload();
        parseObject(tool.arguments);
        return {
          id: `call_${randomUUID().replaceAll('-', '')}`,
          type: 'function',
          function: { name: tool.name, arguments: tool.arguments },
        };
      });
      return {
        role: 'assistant',
        content: result.content || (toolCalls.length ? null : ''),
        ...(toolCalls.length ? { tool_calls: toolCalls } : {}),
      };
    }
    if (options.json) parseObject(text);
    return { role: 'assistant', content: text };
  } catch {
    throw new BridgeError(502, '本地 Codex 返回的结构化结果无效。', 'invalid_json');
  }
}

function requireSession(): Session {
  if (!session) throw new BridgeError(503, '本地 Codex 桥接未启用。');
  return session;
}

async function complete(
  activeSession: Session,
  options: ReturnType<typeof prepareCompletion>,
  attempt: Attempt,
) {
  const result = await runTask(activeSession, options.task, {
    ...attempt, onText: options.json || options.functionNames.length ? undefined : attempt.onText,
  });
  const message = completionMessage(result.text, options);
  checkAttempt(attempt);
  return { message, usage: result.usage };
}

function completionIdentity(model: string) {
  return { id: `chatcmpl-${randomUUID()}`, created: Math.floor(Date.now() / 1000), model };
}

function completionResponse(
  identity: ReturnType<typeof completionIdentity>,
  { message, usage }: Awaited<ReturnType<typeof complete>>,
): Completion {
  return {
    ...identity, object: 'chat.completion',
    choices: [{ index: 0, message, finish_reason: message.tool_calls ? 'tool_calls' : 'stop' }],
    usage,
  };
}

export async function runCodexChatCompletion(payload: unknown): Promise<Completion> {
  const activeSession = requireSession();
  const options = prepareCompletion(payload);
  return completionResponse(completionIdentity(options.model), await complete(activeSession, options, createAttempt(activeSession)));
}

export async function runCodexTask(payload: unknown): Promise<string> {
  const activeSession = requireSession();
  boundedValue(payload);
  if (!object(payload) || typeof payload.prompt !== 'string' || !payload.prompt.trim()
    || (payload.schema !== undefined && !object(payload.schema))) throw invalidPayload();
  const attempt = createAttempt(activeSession);
  const { text } = await runTask(activeSession, { prompt: payload.prompt, schema: payload.schema }, attempt);
  checkAttempt(attempt);
  return text;
}

function bearerAuthorized(req: IncomingMessage, token: string): boolean {
  const actual = Buffer.from(req.headers.authorization ?? '');
  const expected = Buffer.from(`Bearer ${token}`);
  return actual.length === expected.length && timingSafeEqual(actual, expected);
}

function errorDetails(error: unknown) {
  const failure = error instanceof BridgeError
    ? error : new BridgeError(502, '本地 Codex 执行失败。', 'upstream_5xx');
  return { message: failure.message, code: failure.code, status: failure.status };
}

function sendJson(res: ServerResponse, status: number, body: unknown): void {
  if (res.destroyed) return;
  res.writeHead(status, { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' });
  res.end(JSON.stringify(body));
}

function sendError(res: ServerResponse, error: unknown): void {
  const body = { error: errorDetails(error) };
  if (res.destroyed) return;
  if (res.headersSent) {
    res.end(`data: ${JSON.stringify(body)}\n\n`);
    return;
  }
  sendJson(res, body.error.status, body);
}

async function readPayload(req: IncomingMessage): Promise<JsonObject> {
  const chunks: Buffer[] = [];
  let length = 0;
  if (Number(req.headers['content-length']) > maxRequestBytes) throw tooLarge();
  for await (const chunk of req.iterator({ destroyOnReturn: false })) {
    const bytes = Buffer.from(chunk as Buffer);
    length += bytes.length;
    if (length > maxRequestBytes) throw tooLarge();
    chunks.push(bytes);
  }
  try {
    return parseObject(Buffer.concat(chunks, length).toString('utf8'));
  } catch {
    throw invalidPayload();
  }
}

function retainExecution(activeSession: Session, execution: Execution): void {
  if (activeSession.executions.size >= maxRetainedExecutions) {
    // Only finished executions can be evicted. Running tasks retain their handles.
    const evicted = [...activeSession.executions.values()].find(entry => entry.outcome);
    if (!evicted) throw new BridgeError(429, '本地 Codex 正在处理其他请求。', 'capacity');
    clearTimeout(evicted.expiration);
    activeSession.executions.delete(evicted.trace.execution_id);
  }
  activeSession.executions.set(execution.trace.execution_id, execution);
}

function finishExecution(activeSession: Session, execution: Execution, outcome: ExecutionOutcome): void {
  if (execution.outcome) return;
  execution.outcome = outcome;
  if (activeSession !== session) return;
  execution.expiration = setTimeout(() => {
    activeSession.executions.delete(execution.trace.execution_id);
  }, executionRetentionMs).unref();
}

function submitExecution(activeSession: Session, payload: JsonObject, attempt: Attempt): Execution {
  const fingerprint = createHash('sha256').update(JSON.stringify(payload)).digest('hex');
  const executionId = attempt.trace.execution_id;
  const existing = activeSession.executions.get(executionId);
  if (existing) {
    if (existing.fingerprint && existing.fingerprint !== fingerprint) {
      throw new BridgeError(409, '此执行 ID 已用于另一请求。', 'execution_conflict');
    }
    return existing;
  }

  const options = prepareCompletion(payload);
  requireCapacity(activeSession);
  checkAttempt(attempt);
  const controller = new AbortController();
  const execution = { trace: attempt.trace, fingerprint, controller };
  const identity = completionIdentity(options.model);
  retainExecution(activeSession, execution);
  void complete(activeSession, options, { ...attempt, signal: controller.signal }).then(
    output => finishExecution(activeSession, execution, { status: 'completed', result: completionResponse(identity, output) }),
    failure => {
      const error = errorDetails(failure);
      finishExecution(activeSession, execution, { status: error.code === 'cancelled' ? 'cancelled' : 'failed', error });
    },
  );
  return execution;
}

function executionResponse(execution: Execution) {
  return {
    execution_id: execution.trace.execution_id,
    progress: execution.trace.progress,
    ...(execution.outcome ?? { status: 'in_progress' }),
  };
}

function cancelExecution(activeSession: Session, executionId: string): Execution {
  let execution = activeSession.executions.get(executionId);
  if (!execution) {
    // An interrupted submission may still be arriving. Reserve its ID to stop a late start.
    const { trace } = createAttempt(activeSession);
    execution = { trace: { ...trace, execution_id: executionId }, controller: new AbortController() };
    retainExecution(activeSession, execution);
  }
  if (!execution.outcome) {
    const reason = cancelledError();
    execution.controller.abort(reason);
    finishExecution(activeSession, execution, { status: 'cancelled', error: errorDetails(reason) });
  }
  return execution;
}

function trackResponse(res: ServerResponse, trace: Trace): void {
  res.once('finish', () => recordPhase(trace, 'response_written_at', { http_status: res.statusCode }));
}

async function streamCompletion(
  activeSession: Session,
  res: ServerResponse,
  options: ReturnType<typeof prepareCompletion>,
  identity: ReturnType<typeof completionIdentity>,
  attempt: Attempt,
): Promise<void> {
  requireCapacity(activeSession);
  checkAttempt(attempt);
  res.writeHead(200, {
    'Content-Type': 'text/event-stream', 'Cache-Control': 'no-store', 'X-Accel-Buffering': 'no',
  });
  res.flushHeaders();
  const keepAlive = () => {
    if (!res.destroyed) res.write(': keep-alive\n\n');
  };
  keepAlive();
  const heartbeat = setInterval(keepAlive, activeSession.heartbeatIntervalMs);
  const stopHeartbeat = () => clearInterval(heartbeat);
  res.once('close', stopHeartbeat);

  try {
    let started = false;
    const writeChunk = (delta: JsonObject, finish: string | null = null, usage?: Usage) => {
      if (res.destroyed) return;
      started = true;
      res.write(`data: ${JSON.stringify({
        ...identity, object: 'chat.completion.chunk',
        choices: [{ index: 0, delta, finish_reason: finish }], ...(usage ? { usage } : {}),
      })}\n\n`);
    };
    const { message, usage } = await complete(activeSession, options, {
      ...attempt,
      onText(content) {
        if (!started) writeChunk({ role: 'assistant' });
        writeChunk({ content });
      },
      onProgress(stage) {
        if (!res.destroyed) {
          res.write(`event: unimind.progress\ndata: ${JSON.stringify({ type: 'unimind.progress', stage })}\n\n`);
        }
      },
    });
    if (!started) {
      writeChunk({
        role: 'assistant',
        ...(message.content ? { content: message.content } : {}),
        ...(message.tool_calls ? { tool_calls: message.tool_calls.map((tool, index) => ({ ...tool, index })) } : {}),
      });
    }
    writeChunk({}, message.tool_calls ? 'tool_calls' : 'stop', usage);
    res.end('data: [DONE]\n\n');
  } finally {
    stopHeartbeat();
    res.off('close', stopHeartbeat);
  }
}

async function handleRequest(activeSession: Session, req: IncomingMessage, res: ServerResponse): Promise<void> {
  const controller = new AbortController();
  res.once('close', () => controller.abort(cancelledError()));
  try {
    const isCompletion = req.method === 'POST' && req.url === endpoint;
    const isSubmission = req.method === 'POST' && req.url === executionsEndpoint;
    const match = executionRoute.exec(req.url ?? '');
    const isExecutionAction = match && req.method === (match[2] ? 'POST' : 'GET');
    if (!isCompletion && !isSubmission && !isExecutionAction) {
      throw new BridgeError(404, '接口不存在。', 'not_found');
    }
    if (req.headers.host !== `${loopback}:${activeSession.port}` || req.headers.origin
      || !bearerAuthorized(req, activeSession.token)) {
      throw new BridgeError(401, '本地 Codex 桥接访问令牌无效。', 'unauthorized');
    }
    if (isExecutionAction) {
      const execution = match[2] ? cancelExecution(activeSession, match[1]) : activeSession.executions.get(match[1]);
      if (!execution) throw new BridgeError(404, '此本地 Codex 执行不存在或已过期。', 'not_found');
      if (execution.outcome) trackResponse(res, execution.trace);
      sendJson(res, 200, executionResponse(execution));
      return;
    }

    const attempt = createAttempt(activeSession, req);
    const payload = await readPayload(req);
    res.setHeader('X-UniMind-Execution-Id', attempt.trace.execution_id);
    if (isSubmission) {
      const execution = submitExecution(activeSession, payload, attempt);
      sendJson(res, 202, { execution_id: execution.trace.execution_id, status: execution.outcome?.status ?? 'in_progress' });
      return;
    }

    const options = prepareCompletion(payload);
    const identity = completionIdentity(options.model);
    attempt.signal = controller.signal;
    trackResponse(res, attempt.trace);
    if (options.stream) {
      await streamCompletion(activeSession, res, options, identity, attempt);
    } else {
      sendJson(res, 200, completionResponse(identity, await complete(activeSession, options, attempt)));
    }
  } catch (error) {
    if (!req.complete && !res.headersSent && !res.destroyed) {
      res.setHeader('Connection', 'close');
      req.resume();
    }
    sendError(res, error);
  }
}
