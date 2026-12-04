import assert from 'node:assert/strict';
import { after, test } from 'node:test';
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { createServer } from 'vite';

globalThis.sessionStorage = { getItem: () => null };
globalThis.localStorage = { getItem: () => 'zh-CN' };
globalThis.document = {
  querySelectorAll: () => [], querySelector: () => null, documentElement: {},
  head: { appendChild() {} }, createElement: () => ({ appendChild() {} }), createTextNode() {},
};
globalThis.location = new URL('http://localhost/');
globalThis.window = { location, addEventListener() {} };

const server = await createServer({ server: { middlewareMode: true, hmr: false }, optimizeDeps: { noDiscovery: true } });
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

function Panel(props) {
  const motherTrees = useWorkbenchMotherTrees(props.projectId);
  return React.createElement(WorkbenchKnowledgeTreePanel, { ...props, motherTrees });
}

function renderPanel(selected, trees = [], projectTitle) {
  const client = new QueryClient();
  client.setQueryData(['workbench', projectId, 'mother-trees'], trees);
  try {
    return renderToStaticMarkup(React.createElement(QueryClientProvider, { client },
      React.createElement(MemoryRouter, null,
        React.createElement(Panel, { projectId, projectTitle, selected }))));
  } finally {
    client.clear();
  }
}

test('快速通道推荐包含阈值，未选或未就绪的资料不计入', () => {
  const html = renderPanel([
    source('a', { word_count: 24_500 }),
    source('b'),
    source('c', { status: 'processing', word_count: 30_000 }),
    source('d', { is_selected: false, word_count: 30_000 }),
  ]);
  assert.match(html, /value="课程资料 a"/);
  assert.match(html, /已选 2 份资料/);
  assert.match(html, /6 个内容单元/);
  assert.match(html, /推荐快速通道（约 15–30 秒）/);
  assert.match(html, /checked=""[^>]*><span>自动（推荐）/);
});

test('资料超过 2 份或 25,000 字时推荐完整母树，空选择可以构建通用主题', () => {
  for (const selected of [[source('a', { word_count: 25_001 })], [source('a'), source('b'), source('c')]]) {
    assert.match(renderPanel(selected), /推荐完整母树（六阶段深度构建）/);
  }
  const html = renderPanel([], [], '学习项目');
  assert.match(html, /value="学习项目"/);
  assert.match(html, /勾选左侧资料即可基于资料构树；也可不选资料直接生成通用主题树/);
  assert.match(html, /<button[^>]+type="submit">构建知识母树/);
});

test('已完成母树显示资料、细点和块数，只提示纳入所选的新资料', () => {
  const html = renderPanel([source('a'), source('b'), source('c', { is_selected: false })], [tree('built')]);
  assert.match(html, /资料驱动/);
  assert.match(html, /4 个块 · 18 个细点 · 已纳入 1 份资料/);
  assert.match(html, /href="\/xiaoyu\/knowledge-builder\/built\?project=42"/);
  assert.match(html, /检测到 1 份新资料 · 增量嫁接更新/);
  assert.doesNotMatch(renderPanel([source('a')], [tree('built')]), /增量嫁接更新/);
});

test('排队和运行中显示进度，构建失败显示错误和可用的续建操作', () => {
  const html = renderPanel([source('b')], [
    tree('queue', { status: 'PENDING', build_track: 'auto', current_stage: '' }),
    tree('working', { status: 'RUNNING', current_stage: 'kernel_clustering' }),
    tree('error', { status: 'FAILED', error_message: '模型调用超时', can_resume: true }),
  ]);
  assert.match(html, /等待构建/);
  assert.match(html, /<span>自动<\/span>/);
  assert.match(html, /多信号核聚块与修补/);
  assert.match(html, /role="alert">模型调用超时/);
  assert.match(html, /断点续建/);
  assert.doesNotMatch(html, /打开图谱|增量嫁接更新/);
});
