import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { after, before, beforeEach, test } from 'node:test';
import { createServer } from 'vite';

// Run: PLAYWRIGHT_MODULE=/path/to/playwright node --test tests/agentConversationErrors.browser.mjs
// Isolated hook tests: real React, stream reader and recovery storage; no backend/model calls.
const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_MODULE || 'playwright');
const entry = `
import React from 'react';
import { createRoot } from 'react-dom/client';
import { toast } from 'sonner';
import { useAgentConversation } from '/src/hooks/useAgentConversation.ts';
import { useAuthStore } from '/src/store/useAuthStore.ts';
import { readRecovery, recoveryScope } from '/src/lib/conversationRecovery.ts';
import api from '/src/lib/api.ts';
const findBot = bots => bots[0];
api.get = async url => ({data: url.startsWith('/ai/chat-requests/') ? window.receipt : []});
api.post = async () => ({data: {}});
useAuthStore.setState({user: {id: 1}});
window.errors = [];
window.requests = [];
window.settled = [];
window.doneCalls = 0;
window.saved = () => readRecovery(recoveryScope(1, 1));
toast.error = message => window.errors.push(message);
window.fetch = async (_url, init) => {
  if (window.httpError) return Response.json(window.httpError.body, {status: window.httpError.status});
  if (window.networkError) throw new TypeError('Failed to fetch');
  let controller;
  const body = new ReadableStream({start(c) { controller = c; }});
  init.signal.addEventListener('abort', () => controller.error(new DOMException('Stopped', 'AbortError')));
  window.requests.push({init, controller});
  return new Response(body);
};
function Harness() {
  window.chat = useAgentConversation({
    findBot,
    getExtraPayload: () => window.extraPayload,
    onDone: () => ++window.doneCalls,
    onRunSettled: (id, outcome) => window.settled.push({id, outcome}),
  });
  return null;
}
window.root = createRoot(document.getElementById('root'));
window.root.render(React.createElement(Harness));
`;
let server, browser, context, page;
before(async () => {
  server = await createServer({
    server: {host: '127.0.0.1', port: 0},
    plugins: [{
      name: 'conversation-errors-test',
      configureServer(server) {
        server.middlewares.use('/__chat-errors', (_req, res) => {
          res.setHeader('Content-Type', 'text/html');
          res.end('<div id="root"></div><script type="module" src="/@vite/client"></script><script type="module" src="/__error-harness.js"></script>');
        });
      },
      resolveId(id) { if (id === '/__error-harness.js') return id; },
      load(id) { if (id === '/__error-harness.js') return entry; },
    }],
  });
  await server.listen();
  browser = await chromium.launch({headless: true, channel: process.env.BROWSER_CHANNEL || 'chrome'});
});
after(async () => {
  await context?.close();
  await browser?.close();
  await server?.close();
});
beforeEach(async () => {
  await context?.close();
  context = await browser.newContext({locale: 'zh-CN'});
  page = await context.newPage();
  page.on('pageerror', error => console.error(error));
  page.setDefaultTimeout(5000);
  await page.goto(`${server.resolvedUrls.local[0]}__chat-errors`);
  await page.waitForFunction(() => !!window.chat);
  await page.evaluate(() => {
    window.chat.setBot({id: 1, name: '小宇', bot_type: 'planner'});
    window.chat.setInitialized(true);
  });
  await page.waitForFunction(() => !!window.saved().lastConversationId);
});
async function send() {
  await page.evaluate(() => {
    window.chat.setInput('原问题');
    window.sendPromise = window.chat.doSend('原问题');
  });
}
async function emit(payload) {
  await page.evaluate(payload => window.requests[0].controller.enqueue(
    new TextEncoder().encode('data: ' + JSON.stringify(payload) + '\n\n'),
  ), payload);
}
async function finish() {
  await page.evaluate(() => window.sendPromise);
  await page.waitForFunction(() => !window.chat.loading);
}
async function state() {
  return page.evaluate(() => ({
    errors: window.errors, messages: window.chat.messages, draft: window.chat.input,
    sessions: window.chat.sessions, activeSessionId: window.chat.activeSessionId,
    outcome: window.settled.map(row => row.outcome), doneCalls: window.doneCalls,
    saved: window.saved().conversations[window.chat.conversationId],
  }));
}
test('SSE error displays once, removes the failed empty session and restores the saved draft', async () => {
  await send();
  await page.waitForFunction(() => window.requests.length === 1 && window.chat.sessions.length === 1);
  await emit({type: 'text_delta', delta: '临时回复'});
  await emit({done: true, is_error: true, full_content: '内容访问范围尚未配置，请联系管理员。'});
  await finish();
  const result = await state();
  assert.deepEqual(result.errors, ['内容访问范围尚未配置，请联系管理员。']);
  assert.deepEqual(result.messages, []);
  assert.deepEqual(result.sessions, []);
  assert.equal(result.activeSessionId, null);
  assert.equal(result.draft, '原问题');
  assert.equal(result.saved.draft, '原问题');
  assert.equal(result.saved.pending, undefined);
  assert.deepEqual(result.outcome, ['error']);
  assert.equal(result.doneCalls, 0);
});
test('a second device reads the completed turn without resubmitting it', async () => {
  await page.evaluate(() => {
    window.receipt = {status: 'completed', response: {conversation_id: 'remote', message_id: 46, full_content: '已完成'}};
    window.chat.handleLoadSession(window.chat.groupIntoSessions([{
      role: 'user', id: 45, content: '原问题', conversation_id: 'remote', metadata: {runtime_request_id: crypto.randomUUID()},
    }])[0]);
  });
  await page.waitForFunction(() => window.chat.messages.at(-1)?.id === 46);
  assert.deepEqual((await state()).messages.map(row => row.content), ['原问题', '已完成']);
  assert.equal(await page.evaluate(() => window.requests.length), 0);
});
test('a failed desktop task keeps its request ID across a reload', async () => {
  await page.evaluate(() => { window.extraPayload = { project_folder_id: 'folder' }; });
  await send();
  await page.waitForFunction(() => window.requests.length === 1);
  const id = await page.evaluate(() => JSON.parse(window.requests[0].init.body).request_id);
  await emit({done: true, is_error: true, full_content: '模型响应超时'});
  await finish();
  await page.reload();
  await page.waitForFunction(() => !!window.chat);
  await page.evaluate(() => {
    window.extraPayload = { project_folder_id: 'folder' };
    window.chat.setBot({id: 1, name: '小宇', bot_type: 'planner'});
    window.chat.setInitialized(true);
  });
  await page.waitForFunction(() => window.chat.input === '原问题');
  assert.equal(await page.evaluate(() => window.requests.length), 0);
  await send();
  await page.waitForFunction(() => window.requests.length === 1);
  assert.equal(await page.evaluate(() => JSON.parse(window.requests[0].init.body).request_id), id);
  await emit({done: true, full_content: '完成', message_id: 42});
  await finish();
  assert.equal((await state()).saved.pending, undefined);
});
test('SSE error without text uses the localized fallback', async () => {
  await send();
  await page.waitForFunction(() => window.requests.length === 1);
  await emit({done: true, is_error: true});
  await finish();
  assert.deepEqual((await state()).errors, ['请求失败，请稍后重试。']);
});
test('premature EOF displays the stream error', async () => {
  await send();
  await page.waitForFunction(() => window.requests.length === 1);
  await page.evaluate(() => window.requests[0].controller.close());
  await finish();
  assert.deepEqual((await state()).errors, ['回复流已中断。']);
  assert.equal((await state()).draft, '原问题');
});
for (const status of [403, 503]) {
  test(`HTTP ${status} displays the response detail`, async () => {
    await page.evaluate(status => { window.httpError = {status, body: {detail: '请求未完成，请重试。'}}; }, status);
    await send();
    await finish();
    assert.deepEqual((await state()).errors, ['请求未完成，请重试。']);
    assert.equal((await state()).draft, '原问题');
  });
}
test('network failure displays the error once', async () => {
  await page.evaluate(() => { window.networkError = true; });
  await send();
  await finish();
  assert.deepEqual((await state()).errors, ['Failed to fetch']);
});
test('AbortError does not display an error', async () => {
  await send();
  await page.waitForFunction(() => window.requests.length === 1);
  await page.evaluate(() => window.requests[0].controller.error(new DOMException('Stopped', 'AbortError')));
  await finish();
  assert.deepEqual((await state()).errors, []);
});
test('cancelled request on unmount does not display an error', async () => {
  await send();
  await page.waitForFunction(() => window.requests.length === 1);
  await page.evaluate(() => window.root.unmount());
  await page.evaluate(() => window.sendPromise);
  assert.equal(await page.evaluate(() => window.requests[0].init.signal.aborted), true);
  assert.deepEqual(await page.evaluate(() => window.errors), []);
});
test('error in a background conversation does not flash a toast in the new conversation', async () => {
  await send();
  await page.waitForFunction(() => window.requests.length === 1);
  await page.evaluate(() => window.chat.handleReset(false));
  await emit({done: true, is_error: true, full_content: '旧会话错误'});
  await finish();
  assert.deepEqual((await state()).errors, []);
  assert.deepEqual((await state()).outcome, ['error']);
});
test('failure rolls back to existing history and keeps a newly typed draft', async () => {
  await page.evaluate(() => window.chat.handleLoadSession(window.chat.groupIntoSessions([
    {role: 'assistant', content: '已有回复', conversation_id: 'existing'},
  ])[0]));
  await send();
  await page.waitForFunction(() => window.requests.length === 1);
  await page.evaluate(() => window.chat.setInput('下一条草稿'));
  await emit({done: true, is_error: true, full_content: '请求失败'});
  await finish();
  const result = await state();
  assert.deepEqual(result.messages.map(row => row.content), ['已有回复']);
  assert.equal(result.sessions.length, 1);
  assert.equal(result.activeSessionId, result.sessions[0].id);
  assert.equal(result.sessions[0].conversationId, 'existing');
  assert.equal(result.draft, '下一条草稿');
  assert.equal(result.saved.draft, '下一条草稿');
  assert.deepEqual(result.errors, ['请求失败']);
});
test('successful stream completes without an error and keeps the response', async () => {
  await send();
  await page.waitForFunction(() => window.requests.length === 1);
  await emit({done: true, full_content: '完整回答', message_id: 42});
  await finish();
  const result = await state();
  assert.deepEqual(result.errors, []);
  assert.deepEqual(result.messages.map(row => row.content), ['原问题', '完整回答']);
  assert.equal(result.draft, '');
  assert.equal(result.saved.pending, undefined);
  assert.deepEqual(result.outcome, ['completed']);
  assert.equal(result.doneCalls, 1);
});
test('a visual tool round and a retried draft both keep the earlier explanation', async () => {
  const explanation = '先写速率方程。';
  const conclusion = '因此速率变为四倍。';
  const unfinished = '未完成的草稿';
  await send();
  await page.waitForFunction(() => window.requests.length === 1);
  await emit({type: 'text_delta', delta: explanation});
  await page.waitForFunction(text => window.chat.messages.some(row => row.content === text), explanation);
  const assistantId = (await state()).messages.find(row => row.content === explanation)._id;
  const step = {type: 'step', run_id: 'ulr', call_id: 'visual', round: 1, name: 'present_learning_visual', label: '展示学习内容'};
  await emit({...step, status: 'running'});
  await emit({...step, status: 'succeeded'});
  await page.waitForFunction(() => window.chat.messages.some(row => row.toolStep?.status === 'succeeded'));
  assert.equal((await state()).messages.find(row => row._id === assistantId).content, explanation);
  await emit({type: 'text_delta', delta: `\n\n${unfinished}`});
  await page.waitForFunction(text => window.chat.messages.some(row => row.content.endsWith(text)), unfinished);
  await emit({type: 'text_reset', content: explanation});
  await page.waitForFunction(text => window.chat.messages.some(row => row.content === text), explanation);
  assert.equal((await state()).messages.find(row => row._id === assistantId).content, explanation);
  const final = `${explanation}\n\n${conclusion}`;
  await emit({type: 'text_delta', delta: `\n\n${conclusion}`});
  await page.waitForFunction(text => window.chat.messages.some(row => row.content === text), final);
  await emit({done: true, full_content: final, message_id: 42});
  await finish();
  const replies = (await state()).messages.filter(row => row.role === 'assistant' && !row.toolStep);
  assert.deepEqual(replies.map(row => [row._id, row.id, row.content]), [[assistantId, 42, final]]);
});

test('queued turns keep their order and context without clearing a newer draft', async () => {
  await send();
  await page.waitForFunction(() => window.requests.length === 1);
  await page.evaluate(() => {
    for (const text of ['第二条', '第三条']) {
      window.extraPayload = { workbench_source_ids: [text] };
      window.chat.setInput(text);
      void window.chat.doSend(text);
    }
    window.extraPayload = {};
    window.chat.setInput('还在输入');
  });
  await page.waitForFunction(() => window.chat.queuedTexts?.length === 2);
  assert.equal(await page.evaluate(() => window.requests.length), 1);
  for (let i = 0; i < 3; ++i) {
    await page.waitForFunction(n => window.requests.length === n, i + 1);
    await page.evaluate(i => window.requests[i].controller.enqueue(new TextEncoder().encode(
      'data: ' + JSON.stringify({done: true, full_content: '回复' + i, message_id: 50 + i}) + '\n\n')), i);
  }
  await finish();
  const result = await state();
  assert.equal(result.draft, '还在输入');
  assert.deepEqual(result.messages.map(row => row.content), ['原问题', '回复0', '第二条', '回复1', '第三条', '回复2']);
  const sent = await page.evaluate(() => window.requests.map(r => JSON.parse(r.init.body)));
  assert.deepEqual(sent.slice(1).map(body => body.workbench_source_ids), [['第二条'], ['第三条']]);
  assert.equal(new Set(sent.map(body => body.request_id)).size, 3);
});

test('a pending receipt recovers the same answer without a second POST', async () => {
  await send();
  await page.waitForFunction(() => window.requests.length === 1);
  const id = await page.evaluate(() => {
    window.receipt = {status: 'completed', response: {done: true, conversation_id: window.chat.conversationId,
      full_content: '原回复', message_id: 60}};
    return JSON.parse(window.requests[0].init.body).request_id;
  });
  await emit({done: true, is_error: true, pending_request_id: id});
  await finish();
  assert.deepEqual((await state()).messages.map(row => row.content), ['原问题', '原回复']);
  assert.deepEqual((await state()).errors, []);
  assert.equal(await page.evaluate(() => window.requests.length), 1);
});

test('a new turn waits for the remote receipt and keeps its own request ID', async () => {
  const previous = await page.evaluate(() => {
    const id = crypto.randomUUID();
    window.receipt = {status: 'pending'};
    window.chat.handleLoadSession(window.chat.groupIntoSessions([{
      role: 'user', id: 21, content: '上一个问题', conversation_id: 'remote', metadata: {runtime_request_id: id},
    }])[0]);
    return id;
  });
  await page.waitForFunction(() => window.chat.conversationId === 'remote');
  await send();
  await page.waitForFunction(() => window.requests.length === 1);
  await emit({done: true, is_error: true, pending_request_id: previous});
  await page.evaluate(() => {
    window.receipt = {status: 'completed', response: {done: true, user_message: {message_id: 21},
      conversation_id: 'remote', full_content: '上一个回复', message_id: 22}};
  });
  await page.waitForFunction(() => window.requests.length === 2);
  const ids = await page.evaluate(() => window.requests.map(r => JSON.parse(r.init.body).request_id));
  assert.equal(ids[0], ids[1]);
  assert.notEqual(ids[0], previous);
  await page.evaluate(() => window.requests[1].controller.enqueue(new TextEncoder().encode(
    'data: {"done":true,"message_id":24,"full_content":"新回复"}\n\n')));
  await finish();
  assert.deepEqual((await state()).messages.map(row => row.content), ['上一个问题', '上一个回复', '原问题', '新回复']);
});
