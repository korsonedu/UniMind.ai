import { randomUUID } from 'node:crypto';
import { existsSync } from 'node:fs';
import { mkdir, mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import { get } from 'node:http';
import { tmpdir } from 'node:os';
import { delimiter, dirname, join } from 'node:path';
import { TextDecoder } from 'node:util';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  getCodexStatus,
  runCodexChatCompletion,
  runCodexTask,
  setCodexBridgeEnabled,
} from '../electron/codex-bridge';

const version = '99.0.0';
const fixtureAuth = 'test-only-auth-value';
const reply = '本机桥接测试通过';
const messages = [{ role: 'user', content: '请给出一句话。' }];
const tool = {
  type: 'function',
  function: {
    name: 'lookup',
    parameters: {
      type: 'object', properties: { id: { type: 'integer' } }, required: ['id'], additionalProperties: false,
    },
  },
};

function heldToolRequest() {
  return {
    messages: [{ role: 'user', content: 'simulate-tool-call simulate-hold-result' }],
    tools: [tool], tool_choice: 'required', stream: true,
  };
}

interface Invocation {
  args: string[];
  cwd: string;
  prompt: string;
  inheritedProviderOverrides: boolean;
  authHomeIsolated: boolean;
  authAndLockLinked: boolean;
}

describe.skipIf(process.platform === 'win32')('desktop Codex bridge', () => {
  let fixture: string;
  let trace: string;
  let codexHome: string;
  let streamRelease: string;
  let streamEnded: string;

  beforeEach(async () => {
    fixture = await mkdtemp(join(tmpdir(), 'unimind-codex-test-'));
    const bin = join(fixture, 'bin');
    codexHome = join(fixture, '.codex');
    trace = join(fixture, 'invocations.jsonl');
    streamRelease = join(fixture, 'stream-release');
    streamEnded = join(fixture, 'stream-ended');
    await mkdir(bin);
    await mkdir(codexHome);
    await writeFile(join(codexHome, 'AGENTS.md'), 'test-only Codex instructions');
    await writeFile(join(codexHome, 'config.toml'), '# test-only Codex config');
    vi.stubEnv('HOME', fixture);
    vi.stubEnv('CODEX_HOME', codexHome);
    vi.stubEnv('PATH', [bin, dirname(process.execPath)].join(delimiter));
    vi.spyOn(console, 'info').mockImplementation(() => {});

    await writeFile(join(bin, 'codex'), `#!/usr/bin/env node
const fs = require('node:fs');
const path = require('node:path');
const args = process.argv.slice(2);
if (args.includes('--version')) {
  console.log(${JSON.stringify(`codex-cli ${version}`)});
} else if (args.includes('login') && args.includes('status')) {
  const auth = path.join(${JSON.stringify(codexHome)}, 'auth.json');
  if (!fs.existsSync(auth)) {
    console.log('Not logged in');
    process.exitCode = 1;
  } else {
    const { auth_mode } = JSON.parse(fs.readFileSync(auth, 'utf8'));
    console.log(auth_mode === 'chatgpt' ? 'Logged in using ChatGPT' : 'Logged in using an API key');
  }
} else if (args.includes('--help')) {
  console.log('--json --ephemeral --ignore-user-config --ignore-rules --sandbox --disable --output-schema --output-last-message --skip-git-repo-check --no-daemon');
} else if (args.includes('features') && args.includes('list')) {
  console.log('shell_tool stable true');
  console.log('hooks stable true');
  console.log('plugins stable true');
  console.log('view_image stable true');
} else if (args.includes('exec')) {
  let prompt = '';
  process.stdin.setEncoding('utf8');
  process.stdin.on('data', (chunk) => { prompt += chunk; });
  process.stdin.on('end', () => {
    const inheritedProviderOverrides = Boolean(process.env.OPENAI_API_KEY || process.env.OPENAI_BASE_URL);
    const originalHome = ${JSON.stringify(codexHome)};
    const localHome = process.env.CODEX_HOME;
    const authHomeIsolated = localHome !== originalHome && fs.realpathSync(process.env.HOME) === process.cwd()
      && !['AGENTS.md', 'config.toml'].some(file => fs.existsSync(path.join(localHome, file)));
    const authAndLockLinked = ['auth.json', 'auth.lock'].every(file => {
      const target = path.join(localHome, file);
      return fs.lstatSync(target).isSymbolicLink() && fs.readlinkSync(target) === path.join(originalHome, file);
    }) && fs.existsSync(path.join(localHome, 'auth.json'));
    fs.appendFileSync(${JSON.stringify(trace)}, JSON.stringify({ args, cwd: process.cwd(), prompt, inheritedProviderOverrides, authHomeIsolated, authAndLockLinked }) + '\\n');
    if (prompt.includes('simulate-cli-failure')) {
      console.error(${JSON.stringify(fixtureAuth)});
      process.exitCode = 1;
      return;
    }
    let text = ${JSON.stringify(reply)};
    if (prompt.includes('simulate-incomplete-tool-call')) {
      text = JSON.stringify({ content: '', tool_calls: [{ name: 'lookup', arguments: '{"id":' }] });
    } else if (prompt.includes('simulate-tool-call')) {
      text = JSON.stringify({ content: '', tool_calls: [{ name: 'lookup', arguments: '{"id":7}' }] });
    } else if (args.includes('--output-schema')) {
      text = '{"answer":"ok"}';
    }
    const outputIndex = args.indexOf('--output-last-message');
    if (outputIndex >= 0) fs.writeFileSync(args[outputIndex + 1], text);
    const item = { type: 'agent_message', id: 'item_0', phase: 'final_answer', text };
    const emitResult = () => console.log(JSON.stringify({ type: 'item.completed', item }));
    const finish = () => console.log(JSON.stringify({ type: 'turn.completed', usage: { input_tokens: 7, output_tokens: 3 } }));
    const holdResult = prompt.includes('simulate-hold-result');
    if (holdResult) {
      console.log(JSON.stringify({ type: 'item.started', item: { type: 'reasoning', text: ${JSON.stringify(fixtureAuth)} } }));
    } else {
      emitResult();
    }
    if (holdResult || prompt.includes('simulate-live-stream')) {
      const started = Date.now();
      const timer = setInterval(() => {
        if (!fs.existsSync(${JSON.stringify(streamRelease)}) && Date.now() - started < 2200) return;
        clearInterval(timer);
        fs.writeFileSync(${JSON.stringify(streamEnded)}, '');
        if (holdResult) emitResult();
        finish();
      }, 10);
    } else {
      finish();
    }
  });
} else {
  process.exitCode = 2;
}
`, { mode: 0o755 });
  });

  afterEach(async () => {
    try {
      await setCodexBridgeEnabled(false);
    } finally {
      vi.unstubAllEnvs();
      vi.restoreAllMocks();
      await rm(fixture, { recursive: true, force: true });
    }
  });

  async function login() {
    await writeFile(join(codexHome, 'auth.json'), JSON.stringify({ auth_mode: 'chatgpt', access_token: fixtureAuth }));
  }

  async function enableBridge() {
    await login();
    const bridge = await setCodexBridgeEnabled(true);
    expect(bridge.enabled).toBe(true);
    if (!bridge.localProxyUrl || !bridge.token) throw new Error('Bridge URL or bearer is missing');
    const endpoint = new URL('/v1/chat/completions', bridge.localProxyUrl);
    expect(endpoint.protocol).toBe('http:');
    expect(endpoint.hostname).toBe('127.0.0.1');
    expect(Number(endpoint.port)).toBeGreaterThan(0);
    return { endpoint, token: bridge.token };
  }

  async function post(endpoint: URL, payload: object, token?: string, extraHeaders?: Record<string, string>) {
    const headers: Record<string, string> = { 'Content-Type': 'application/json', ...extraHeaders };
    if (token) headers.Authorization = `Bearer ${token}`;
    return fetch(endpoint.href, { method: 'POST', headers, body: JSON.stringify(payload) });
  }

  async function invocations(): Promise<Invocation[]> {
    return (await readFile(trace, 'utf8')).trim().split('\n').map(line => JSON.parse(line));
  }

  it('detects login without exposing the auth file or bridge bearer in status', async () => {
    expect(await getCodexStatus()).toMatchObject({ available: true, loggedIn: false, version });
    await writeFile(join(codexHome, 'auth.json'), JSON.stringify({ auth_mode: 'apikey' }));
    expect(await getCodexStatus()).toMatchObject({ available: true, loggedIn: false, version });
    const { token } = await enableBridge();
    const status = await getCodexStatus();
    expect(status).toMatchObject({ available: true, loggedIn: true, version });
    expect(JSON.stringify(status)).not.toContain(fixtureAuth);
    expect(JSON.stringify(status)).not.toContain(token);
  });

  it('authenticates local requests and runs completion in a disposable read-only session', async () => {
    vi.stubEnv('OPENAI_API_KEY', 'test-only-env-key');
    vi.stubEnv('OPENAI_BASE_URL', 'https://test-provider.invalid/v1');
    const { endpoint, token } = await enableBridge();
    for (const invalid of [undefined, 'wrong-test-token']) {
      const rejected = await post(endpoint, { messages }, invalid);
      expect(rejected.status).toBe(401);
      await rejected.text();
    }
    const crossOrigin = await post(endpoint, { messages }, token, { Origin: 'https://other.example' });
    expect(crossOrigin.status).toBe(401);
    expect(crossOrigin.headers.has('Access-Control-Allow-Origin')).toBe(false);
    await crossOrigin.text();
    expect(existsSync(trace)).toBe(false);

    const response = await post(endpoint, { messages }, token);
    expect(response.status).toBe(200);
    const completion = await response.json();
    expect(completion).toMatchObject({
      object: 'chat.completion',
      choices: [{ message: { role: 'assistant', content: reply }, finish_reason: 'stop' }],
    });
    const [invocation] = await invocations();
    expect(invocation.args).toEqual(expect.arrayContaining([
      '--json', '--ephemeral', '--skip-git-repo-check', '--ignore-user-config', '--ignore-rules', '--sandbox',
      'approval_policy="never"', 'web_search="disabled"', 'mcp_servers={}',
    ]));
    expect(invocation.args[invocation.args.indexOf('--sandbox') + 1]).toBe('read-only');
    const disabled = invocation.args.flatMap((arg, index) => arg === '--disable' ? [invocation.args[index + 1]] : []);
    expect(disabled).toEqual(expect.arrayContaining(['shell_tool', 'hooks', 'plugins', 'view_image']));
    expect(invocation.prompt).toContain(messages[0].content);
    expect(invocation.prompt).not.toContain(token);
    expect(invocation.inheritedProviderOverrides).toBe(false);
    expect(invocation.authHomeIsolated).toBe(true);
    expect(invocation.authAndLockLinked).toBe(true);
    expect(existsSync(invocation.cwd)).toBe(false);
    expect(JSON.stringify(completion)).not.toContain(fixtureAuth);
  });

  it('streams OpenAI-style SSE chunks before the CLI exits and ends with [DONE]', async () => {
    const { endpoint, token } = await enableBridge();
    const response = await post(endpoint, {
      messages: [{ role: 'user', content: 'simulate-live-stream' }],
      stream: true,
    }, token);
    expect(response.status).toBe(200);
    expect(response.headers.get('Content-Type')).toMatch(/^text\/event-stream\b/);
    const reader = response.body?.getReader();
    if (!reader) throw new Error('Streaming response is missing its body');
    const decoder = new TextDecoder();
    let body = '';
    try {
      while (!body.includes(reply)) {
        const chunk = await reader.read();
        if (chunk.done) break;
        body += decoder.decode(chunk.value, { stream: true });
      }
      expect(body).toContain(reply);
      expect(existsSync(streamEnded)).toBe(false);
    } finally {
      await writeFile(streamRelease, '');
    }
    while (true) {
      const chunk = await reader.read();
      if (chunk.done) break;
      body += decoder.decode(chunk.value, { stream: true });
    }
    body += decoder.decode();
    const data = body.split('\n\n').filter(frame => frame.startsWith('data: ')).map(frame => frame.slice(6));
    expect(data.pop()).toBe('[DONE]');
    const chunks = data.map(line => JSON.parse(line));
    expect(chunks.every(chunk => chunk.object === 'chat.completion.chunk')).toBe(true);
    expect(chunks.map(chunk => chunk.choices[0]?.delta?.content ?? '').join('')).toBe(reply);
    expect(chunks.some(chunk => chunk.choices[0]?.finish_reason === 'stop')).toBe(true);
  });

  it('keeps structured SSE live and exposes CLI activity before any tool parameters', async () => {
    vi.stubEnv('UNIMIND_CODEX_HEARTBEAT_INTERVAL_MS', '30');
    const { endpoint, token } = await enableBridge();
    const response = await post(endpoint, heldToolRequest(), token);
    expect(response.status).toBe(200);
    expect(response.headers.get('Content-Type')).toMatch(/^text\/event-stream\b/);
    const reader = response.body?.getReader();
    if (!reader) throw new Error('Streaming response is missing its body');
    const decoder = new TextDecoder();
    let body = '';
    try {
      while ((body.match(/: keep-alive/g)?.length ?? 0) < 2 || !body.includes('"stage":"reasoning"')) {
        const chunk = await reader.read();
        if (chunk.done) break;
        body += decoder.decode(chunk.value, { stream: true });
      }
      expect((body.match(/: keep-alive/g)?.length ?? 0)).toBeGreaterThanOrEqual(2);
      expect(body).toContain('event: unimind.progress\ndata: {"type":"unimind.progress","stage":"reasoning"}');
      expect(body).not.toContain('tool_calls');
      expect(body).not.toContain(fixtureAuth);
      expect(existsSync(streamEnded)).toBe(false);
    } finally {
      await writeFile(streamRelease, '');
    }
    while (true) {
      const chunk = await reader.read();
      if (chunk.done) break;
      body += decoder.decode(chunk.value, { stream: true });
    }
    const data = body.split('\n\n').filter(frame => frame.startsWith('data: ')).map(frame => frame.slice(6));
    expect(data.pop()).toBe('[DONE]');
    const chunks = data.map(line => JSON.parse(line));
    expect(chunks[0].choices[0].delta.tool_calls[0].function.arguments).toBe('{"id":7}');
    expect(chunks[1].choices[0].finish_reason).toBe('tool_calls');
  });

  it('keeps a detached execution through query disconnects and reuses repeated submissions', async () => {
    const { endpoint, token } = await enableBridge();
    const executions = new URL('/v1/executions', endpoint);
    const executionId = randomUUID();
    const query = new URL(`${executions.pathname}/${executionId}`, endpoint);
    const headers = {
      'X-UniMind-Execution-Id': executionId, 'X-UniMind-Build-Id': '15',
      'X-UniMind-Block-Code': 'B01', 'X-UniMind-Attempt-Id': 'attempt-1',
    };
    const request = heldToolRequest();
    const started = await post(executions, request, token, headers);
    expect(started.status).toBe(202);
    expect(await started.json()).toEqual({ execution_id: executionId, status: 'in_progress' });
    const auth = { Authorization: `Bearer ${token}` };
    const status = async () => (await fetch(query, { headers: auth })).json();
    try {
      await expect.poll(status).toMatchObject({ status: 'in_progress', progress: { first_reasoning_at: expect.any(String) } });
      const unauthorized = await fetch(query);
      expect(unauthorized.status).toBe(401);
      await unauthorized.json();
      await new Promise<void>((resolve, reject) => {
        get(query, { headers: auth }, response => {
          response.destroy();
          resolve();
        }).on('error', reject);
      });
      const duplicate = await post(executions, request, token, headers);
      expect(await duplicate.json()).toEqual({ execution_id: executionId, status: 'in_progress' });
      const conflict = await post(executions, { messages }, token, headers);
      expect(conflict.status).toBe(409);
      await conflict.json();
      expect(await invocations()).toHaveLength(1);
      expect(existsSync(streamEnded)).toBe(false);
    } finally {
      await writeFile(streamRelease, '');
    }
    await expect.poll(status).toMatchObject({
      status: 'completed',
      progress: { cli_completed_at: expect.any(String), cli_exited_at: expect.any(String) },
      result: { choices: [{ finish_reason: 'tool_calls', message: {
        tool_calls: [{ function: { arguments: '{"id":7}' } }],
      } }] },
    });
    expect(console.info).toHaveBeenCalledWith('[unimind.codex]', expect.objectContaining({
      execution_id: executionId, build_id: '15', block_code: 'B01', attempt_id: 'attempt-1',
      event: 'cli_exited_at', exit_code: 0,
    }));
  });

  it('cancels the CLI explicitly and prevents a late submission for a cancelled ID', async () => {
    const { endpoint, token } = await enableBridge();
    const executions = new URL('/v1/executions', endpoint);
    const started = await post(executions, heldToolRequest(), token);
    const { execution_id: executionId } = await started.json();
    const query = new URL(`${executions.pathname}/${executionId}`, endpoint);
    const auth = { Authorization: `Bearer ${token}` };
    const status = async () => (await fetch(query, { headers: auth })).json();
    await expect.poll(status).toMatchObject({ status: 'in_progress', progress: { first_reasoning_at: expect.any(String) } });
    const [invocation] = await invocations();
    const cancellation = await post(new URL(`${query.pathname}/cancel`, endpoint), {}, token);
    expect(await cancellation.json()).toMatchObject({ status: 'cancelled', error: { code: 'cancelled' } });
    await expect.poll(() => existsSync(invocation.cwd)).toBe(false);
    expect(existsSync(streamEnded)).toBe(false);
    expect(await status()).toMatchObject({ status: 'cancelled', progress: { cli_exited_at: expect.any(String) } });

    const lateId = randomUUID();
    const earlyCancel = await post(new URL(`${executions.pathname}/${lateId}/cancel`, endpoint), {}, token);
    expect(await earlyCancel.json()).toMatchObject({ execution_id: lateId, status: 'cancelled' });
    const late = await post(executions, heldToolRequest(), token, { 'X-UniMind-Execution-Id': lateId });
    expect(await late.json()).toEqual({ execution_id: lateId, status: 'cancelled' });
    expect(await invocations()).toHaveLength(1);
  });

  it('enforces the bridge hard deadline during SSE heartbeats', async () => {
    vi.stubEnv('UNIMIND_CODEX_ATTEMPT_HARD_TIMEOUT_MS', '500');
    vi.stubEnv('UNIMIND_CODEX_HEARTBEAT_INTERVAL_MS', '30');
    const { endpoint, token } = await enableBridge();
    const response = await post(endpoint, heldToolRequest(), token, { 'X-UniMind-Attempt-Timeout-Ms': '15000' });
    expect(response.status).toBe(200);
    const body = await response.text();
    expect((body.match(/: keep-alive/g)?.length ?? 0)).toBeGreaterThan(1);
    expect(body).toContain('"code":"attempt_deadline_exceeded"');
    expect(body).not.toContain('[DONE]');
    expect(existsSync(streamEnded)).toBe(false);
    const [invocation] = await invocations();
    expect(existsSync(invocation.cwd)).toBe(false);
  });

  it('keeps running handles when the terminal execution cache fills up', async () => {
    const { endpoint, token } = await enableBridge();
    const executions = new URL('/v1/executions', endpoint);
    const started = await post(executions, heldToolRequest(), token);
    const { execution_id: runningId } = await started.json();
    const running = new URL(`${executions.pathname}/${runningId}`, endpoint);
    const auth = { Authorization: `Bearer ${token}` };
    const status = async () => (await fetch(running, { headers: auth })).json();
    await expect.poll(status).toMatchObject({ status: 'in_progress', progress: { first_reasoning_at: expect.any(String) } });
    const [invocation] = await invocations();
    try {
      const terminalIds = Array.from({ length: 16 }, () => randomUUID());
      for (const id of terminalIds) {
        const response = await post(new URL(`${executions.pathname}/${id}/cancel`, endpoint), {}, token);
        expect(await response.json()).toMatchObject({ status: 'cancelled' });
      }
      const evicted = await fetch(new URL(`${executions.pathname}/${terminalIds[0]}`, endpoint), { headers: auth });
      expect(evicted.status).toBe(404);
      await evicted.json();
      expect(await status()).toMatchObject({ status: 'in_progress' });
    } finally {
      const cancelled = await post(new URL(`${running.pathname}/cancel`, endpoint), {}, token);
      await cancelled.json();
      await expect.poll(() => existsSync(invocation.cwd)).toBe(false);
    }
  });

  it('fails a detached execution on half a tool argument object without publishing a result', async () => {
    const { endpoint, token } = await enableBridge();
    const executions = new URL('/v1/executions', endpoint);
    const started = await post(executions, {
      ...heldToolRequest(), messages: [{ role: 'user', content: 'simulate-incomplete-tool-call' }],
    }, token);
    const { execution_id: executionId } = await started.json();
    const query = new URL(`${executions.pathname}/${executionId}`, endpoint);
    const status = async () => (await fetch(query, { headers: { Authorization: `Bearer ${token}` } })).json();
    await expect.poll(status).toMatchObject({ status: 'failed', error: { code: 'invalid_json', status: 502 } });
    expect(await status()).not.toHaveProperty('result');
  });

  it('translates model tool-call output to an advertised OpenAI function', async () => {
    await enableBridge();
    const result = await runCodexChatCompletion({
      messages: [{ role: 'user', content: 'simulate-tool-call' }],
      tools: [{
        type: 'function',
        function: {
          name: 'lookup',
          parameters: {
            type: 'object',
            properties: { id: { type: 'integer' } },
            required: ['id'],
            additionalProperties: false,
          },
        },
      }],
    });
    expect(result).toMatchObject({
      choices: [{
        finish_reason: 'tool_calls',
        message: {
          role: 'assistant',
          tool_calls: [{ type: 'function', function: { name: 'lookup', arguments: '{"id":7}' } }],
        },
      }],
    });
  });

  it('provides direct IPC-style completions and structured tasks', async () => {
    await enableBridge();
    expect(await runCodexChatCompletion({ messages })).toMatchObject({
      choices: [{ message: { role: 'assistant', content: reply } }],
    });
    const output = await runCodexTask({
      prompt: '按结构返回。',
      schema: {
        type: 'object',
        properties: { answer: { type: 'string' } },
        required: ['answer'],
        additionalProperties: false,
      },
    });
    expect(JSON.parse(output)).toEqual({ answer: 'ok' });
    const [, structured] = await invocations();
    const schemaPath = structured.args[structured.args.indexOf('--output-schema') + 1];
    expect(schemaPath).toBeTruthy();
    expect(existsSync(schemaPath)).toBe(false);
    expect(existsSync(structured.cwd)).toBe(false);
  });

  it('returns a sanitized diagnostic and cleans up after the CLI fails', async () => {
    const { endpoint, token } = await enableBridge();
    const response = await post(endpoint, {
      messages: [{ role: 'user', content: 'simulate-cli-failure' }],
    }, token);
    expect(response.status).toBe(502);
    expect(await response.text()).not.toContain(fixtureAuth);
    const [invocation] = await invocations();
    expect(existsSync(invocation.cwd)).toBe(false);
  });

  it('replaces the bearer when restarted', async () => {
    const first = await enableBridge();
    expect(await setCodexBridgeEnabled(false)).toMatchObject({ enabled: false });
    const second = await enableBridge();
    expect(second.token).not.toBe(first.token);
    const response = await post(second.endpoint, { messages }, first.token);
    expect(response.status).toBe(401);
    await response.text();
  });
});
