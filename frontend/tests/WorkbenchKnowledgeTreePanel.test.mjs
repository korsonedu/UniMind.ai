import assert from 'node:assert/strict';
import { after, test } from 'node:test';
import { fileURLToPath } from 'node:url';
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { createServer } from 'vite';

globalThis.sessionStorage = { getItem: () => null };
globalThis.localStorage = { getItem: () => 'zh-CN' };
globalThis.document = {
  querySelectorAll: () => [], querySelector: () => null, documentElement: {},
  head: { appendChild() {} }, createElement: () => ({ appendChild() {} }), createTextNode() {},
};
globalThis.location = new URL('http://localhost/');
globalThis.window = { location, addEventListener() {} };

const server = await createServer({
  root: fileURLToPath(new URL('../', import.meta.url)),
  server: { middlewareMode: true, hmr: false, ws: false },
  optimizeDeps: { noDiscovery: true },
});
after(() => server.close());
const { useWorkbenchMotherTrees } = await server.ssrLoadModule('/src/lib/workbenchMotherTree.ts');
const { WorkbenchKnowledgeTreePanel } = await server.ssrLoadModule('/src/components/workbench/WorkbenchKnowledgeTreePanel.tsx');
const projectId = 42;
const source = (id, overrides) => ({
  id, status: 'ready', is_selected: true, title: `课程资料 ${id}`, word_count: 500, unit_count: 3, ...overrides,
});
const tree = (id, overrides) => ({
  id, subject: `主题 ${id}`, status: 'COMPLETED', current_stage: 'completed',
  build_track: 'fast', grounding_mode: 'source_grounded', source_ids: ['a'],
  stats: { block_count: 4, atom_count: 18, layer_count: 2 }, error_message: '', can_resume: false, ...overrides,
});

function Panel({ selected }) {
  const motherTrees = useWorkbenchMotherTrees(projectId);
  return React.createElement(WorkbenchKnowledgeTreePanel, {
    selected, motherTrees, onOpenIntake() {}, onOpenGraph() {},
  });
}

function renderPanel(selected, trees = []) {
  const client = new QueryClient();
  client.setQueryData(['workbench', projectId, 'mother-trees'], trees);
  try {
    return renderToStaticMarkup(React.createElement(QueryClientProvider, { client },
      React.createElement(Panel, { selected })));
  } finally {
    client.clear();
  }
}

test('新建入口以按钮打开构建向导，右栏不再显示一套构建表单', () => {
  assert.match(renderPanel([]), /<button[^>]+>构建知识图谱<\/button>/);
  const html = renderPanel([source('a')], [tree('built')]);
  assert.match(html, /<button[^>]+>新建知识图谱<\/button>/);
  assert.doesNotMatch(html, /<form|<input|<select/);
});

test('已完成母树显示资料、细点和块数，只提示纳入所选的新资料', () => {
  const html = renderPanel([source('a'), source('b'), source('c', { is_selected: false })], [tree('built')]);
  assert.match(html, /资料驱动/);
  assert.match(html, /4 个块 · 18 个细点 · 已纳入 1 份资料/);
  assert.match(html, /<button[^>]+>打开图谱<\/button>/);
  assert.doesNotMatch(html, /href="[^"]*\/xiaoyu\/knowledge-builder/);
  assert.match(html, /检测到 1 份新资料 · 增量嫁接更新/);
  assert.doesNotMatch(renderPanel([source('a')], [tree('built')]), /增量嫁接更新/);
});

test('排队和运行中显示进度，构建失败显示错误和可用的续建操作', () => {
  const html = renderPanel([source('b')], [
    tree('queue', { status: 'PENDING', build_track: 'auto', current_stage: '' }),
    tree('dispatch', { status: 'RUNNING', current_stage: 'dispatch' }),
    tree('graph', { status: 'RUNNING', current_stage: 'blocks_and_graph' }),
    tree('internals', { status: 'RUNNING', current_stage: 'block_internals', planned_blocks: 4, completed_blocks: 2 }),
    tree('publication', { status: 'RUNNING', current_stage: 'publication' }),
    tree('error', { status: 'FAILED', error_message: '模型调用超时', can_resume: true }),
    tree('paused', { status: 'PAUSED', stop_reason: 'worker_time_window', planned_blocks: 4, completed_blocks: 3, can_resume: true }),
    tree('cancelled', { status: 'CANCELLED', stop_reason: 'user_cancelled', planned_blocks: 4, completed_blocks: 1 }),
  ]);
  assert.match(html, /等待构建/);
  assert.match(html, /<span>自动<\/span>/);
  assert.match(html, /正在识别学科结构/);
  assert.match(html, /正在规划知识块与块间关系/);
  assert.match(html, /正在生成块内知识点与学习步骤/);
  assert.match(html, /正在发布知识图谱/);
  assert.match(html, /role="alert">模型调用超时/);
  assert.match(html, /断点续建/);
  assert.match(html, /已保存 2 \/ 4 个知识块/);
  assert.match(html, /本轮执行时间已到，构建已暂停/);
  assert.match(html, /已保存 3 \/ 4 个知识块/);
  assert.match(html, /构建已取消/);
  assert.match(html, /取消构建/);
  assert.match(html, /<button[^>]+>补充需求并重建<\/button>/);
  assert.doesNotMatch(html, /打开图谱|增量嫁接更新/);
});
