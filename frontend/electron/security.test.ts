import assert from 'node:assert/strict';
import test from 'node:test';
import { isLoopbackSource, parseAskLink, sameOrigin, validResource, validSource } from './security';
import { selectionBarPosition, selectionEnabled, selectionGesture, selectionText } from './selection';

test('the in-app selection bar follows the desktop preferences', () => {
  assert.equal(selectionEnabled({ floatingAssistant: true }), false);
  assert.equal(selectionEnabled({ floatingAssistant: true, floatingSelectionBar: false }), false);
  assert.equal(selectionEnabled({ floatingAssistant: false, floatingSelectionBar: true }), false);
  assert.equal(selectionEnabled({ floatingAssistant: true, floatingSelectionBar: true }), true);
});

test('selection requires a drag or double click and nonempty text', () => {
  const start = { x: 8, y: 9 };
  assert.equal(selectionGesture(start, { x: 9, y: 9 }, 1), false);
  assert.equal(selectionGesture(start, start, 2), true);
  assert.equal(selectionGesture(start, { x: 8, y: 17 }, 1), true);
  for (const value of [null, '\n ']) assert.equal(selectionText(value), '');
  assert.equal(selectionText('字'), '字');
  assert.equal(selectionText('  划词\n第二行 '), '划词\n第二行');
  assert.equal(selectionText('文'.repeat(5000)).length, 4000);
});

test('ask links carry bounded text and validated page context to the floating draft', () => {
  const text = '一句话\n第二行 & test';
  const pageTitle = '页面标题';
  const pageUrl = 'https://example.test/read?q=math#formula';
  const params = new URLSearchParams({ text, title: pageTitle, url: pageUrl });
  assert.deepEqual(parseAskLink(`unimind://ask?${params}`), {
    text, quickContext: { source: 'desktop_deep_link', selected_text: text, page_title: pageTitle, page_url: pageUrl },
  });
  const long = parseAskLink(`unimind://ask?text=${'x'.repeat(5000)}&title=${'y'.repeat(300)}`);
  assert.equal(long?.text?.length, 4000);
  assert.equal(long?.quickContext?.page_title?.length, 240);
  for (const value of [
    'unimind://ask?text=', 'unimind://ask?text=x&text=y', 'unimind://ask?text=x&action=run',
    'unimind://ask?text=%E9', 'unimind://ask?text=x%00y', 'unimind://ask?text=x#fragment',
    'unimind://ask/path?text=x', 'unimind://name@ask?text=x', 'unimind://ask:42?text=x',
    ...['javascript:alert(1)', 'file:///tmp/x', 'https://user:pass@example.test', 'https://exam\\ple.test']
      .map(url => `unimind://ask?text=x&url=${encodeURIComponent(url)}`),
  ]) assert.equal(parseAskLink(value), undefined, value);
});

test('the selection bar stays next to the pointer within the current screen', () => {
  const workArea = { x: -800, y: 25, width: 800, height: 600 };
  assert.deepEqual(selectionBarPosition({ x: -400, y: 300 }, workArea, 220, 56), { x: -510, y: 302 });
  assert.deepEqual(selectionBarPosition({ x: -5, y: 620 }, workArea, 220, 56), { x: -220, y: 562 });
  assert.deepEqual(selectionBarPosition({ x: -799, y: 25 }, workArea, 220, 56), { x: -800, y: 27 });
});

test('navigation stays on the app origin', () => {
  const source = 'https://unimind-ai.com/xiaoyu';
  assert.equal(sameOrigin(source, 'https://unimind-ai.com/login'), true);
  for (const target of [
    'https://unimind-ai.com.evil.test/',
    'https://evil.test/',
    'file:///etc/passwd',
    'javascript:alert(1)',
    'https://name@unimind-ai.com/',
  ]) {
    assert.equal(sameOrigin(source, target), false, target);
  }
});

test('resources open only safe web urls', () => {
  const source = 'http://127.0.0.1:5175/xiaoyu';
  for (const target of [
    'https://unimind-ai.com/media/course.pdf',
    'https://files.example.test/course.pdf',
    'http://127.0.0.1:5175/media/image.png',
  ]) {
    assert.equal(validResource(source, target, true), true, target);
  }
  for (const target of [
    'file:///etc/passwd',
    'javascript:alert(1)',
    'https://name:secret@example.test/',
    'http://example.test/file',
    'http://127.0.0.1:8000/admin/',
    'mailto:test@example.test',
  ]) {
    assert.equal(validResource(source, target, true), false, target);
  }
});

test('http sources are development loopback only', () => {
  assert.equal(validSource('https://unimind-ai.com/', false), true);
  assert.equal(validSource('http://127.0.0.1:5175/xiaoyu', true), true);
  assert.equal(validSource('http://127.0.0.1:5175/xiaoyu', false), false);
  assert.equal(validSource('http://example.test/', true), false);
  assert.equal(validSource('https://name:secret@unimind-ai.com/', true), false);
});

test('Codex execution is limited to loopback renderer origins', () => {
  for (const url of ['http://127.0.0.1:5173/billing', 'https://localhost:5173/', 'http://[::1]:5173/']) {
    assert.equal(isLoopbackSource(url), true, url);
  }
  for (const url of ['https://unimind-ai.com/', 'https://localhost.example.test/', 'http://name@localhost/', 'file:///tmp/index.html']) {
    assert.equal(isLoopbackSource(url), false, url);
  }
});
