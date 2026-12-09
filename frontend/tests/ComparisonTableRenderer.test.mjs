import assert from 'node:assert/strict';
import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { after, test } from 'node:test';
import { fileURLToPath } from 'node:url';
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { createServer } from 'vite';

globalThis.sessionStorage = { getItem: () => null };
globalThis.localStorage = { getItem: () => 'zh-CN' };
globalThis.document = {
  compatMode: 'CSS1Compat', querySelectorAll: () => [], querySelector: () => null, documentElement: {},
  head: { appendChild() {} }, createElement: () => ({ appendChild() {} }), createTextNode() {},
};
globalThis.location = new URL('http://localhost/');
globalThis.window = { location, addEventListener() {} };

const cacheDir = await mkdtemp(join(tmpdir(), 'unimind-comparison-table-'));
const server = await createServer({
  root: fileURLToPath(new URL('..', import.meta.url)),
  configFile: false,
  cacheDir,
  resolve: { alias: { '@': fileURLToPath(new URL('../src', import.meta.url)) } },
  esbuild: { jsx: 'automatic' },
  server: { middlewareMode: true, hmr: false },
  optimizeDeps: { noDiscovery: true },
});
after(async () => {
  await server.close();
  await rm(cacheDir, { recursive: true, force: true });
});
const { ComparisonTableRenderer } = await server.ssrLoadModule('/src/pages/xiaoyu/visuals/ComparisonTableRenderer.tsx');

const columns = ['浓度变化', '速率变化', '正确级数', '你的级数'];
const rows = [{ dimension: '溴离子', cells: ['减半', '四倍', '−2', '2 ✗'], pitfall: '检查指数符号' }];

function renderTable(headers, data = rows) {
  return renderToStaticMarkup(React.createElement(ComparisonTableRenderer, {
    payload: { title: '反应速率', columns: headers, rows: data },
  }));
}

test('历史卡片移除重复的维度表头，级数和提示仍显示在原列', () => {
  const valid = renderTable(columns);
  for (const header of ['对比维度', ' Dimension ', 'Test', 'Species']) {
    assert.equal(renderTable([header, ...columns]), valid);
  }
  const headings = Array.from(valid.matchAll(/<th scope="col">(.*?)<\/th>/g), match => match[1]);
  const cells = Array.from(valid.matchAll(/<td[^>]*>(.*?)<\/td>/g), match => match[1].replace(/<[^>]+>/g, ''));
  assert.deepEqual(headings, ['对比维度', ...columns, '⚠️ 易混防坑']);
  assert.deepEqual(cells, ['减半', '四倍', '−2', '2 ✗', '检查指数符号']);
});

test('学生步骤表把公式放在维度列，并把状态和原因放在各自的表头下', () => {
  const data = [{ dimension: 'm1: T1 − m1g = m1a', cells: ['Correct', 'Consistent sign convention.'] }];
  const expected = renderTable(['Status', 'Why'], data);
  for (const header of ["Student's step", 'Student’s step']) {
    assert.equal(renderTable([header, 'Status', 'Why'], data), expected);
  }
  assert.match(expected, /<th scope="row">m1: T1 − m1g = m1a<\/th><td>.*?<p>Correct<\/p>.*?<\/td><td>.*?<p>Consistent sign convention\.<\/p>/);
});

test('真正错位或各行列数不同的卡片不会渲染出错误的列对应关系', () => {
  assert.equal(renderTable(['其他数据', ...columns]), '');
  assert.equal(renderTable(['对比维度', ...columns], [...rows, {
    dimension: '其他离子', cells: ['a', 'b', 'c', 'd', 'e'],
  }]), '');
  assert.equal(renderTable(columns.slice(1)), '');
});
