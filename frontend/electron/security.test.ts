import assert from 'node:assert/strict';
import test from 'node:test';
import { isLoopbackSource, sameOrigin, validResource, validSource } from './security';
import { nativeSelectionEnabled, selectionBarPosition, selectionEnabled, selectionGesture, selectionText } from './selection';

test('selection is opt-in and accessibility only gates the macOS helper', () => {
  assert.equal(selectionEnabled({ floatingAssistant: true }), false);
  assert.equal(selectionEnabled({ floatingAssistant: false, floatingSelectionBar: true }), false);
  const enabled = selectionEnabled({ floatingAssistant: true, floatingSelectionBar: true });
  assert.equal(enabled, true);
  assert.equal(nativeSelectionEnabled('darwin', enabled, false), false);
  assert.equal(nativeSelectionEnabled('darwin', false, true), false);
  assert.equal(nativeSelectionEnabled('darwin', enabled, true), true);
  assert.equal(nativeSelectionEnabled('win32', enabled, true), false);
});

test('selection requires a drag or double click and at least two characters', () => {
  const start = { x: 8, y: 9 };
  assert.equal(selectionGesture(start, { x: 9, y: 9 }, 1), false);
  assert.equal(selectionGesture(start, start, 2), true);
  assert.equal(selectionGesture(start, { x: 8, y: 17 }, 1), true);
  for (const value of [null, '\n ', '字', '😀']) assert.equal(selectionText(value), '');
  assert.equal(selectionText('  划词\n第二行 '), '划词\n第二行');
  assert.equal(selectionText('文'.repeat(5000)).length, 4000);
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
