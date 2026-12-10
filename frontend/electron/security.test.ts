import assert from 'node:assert/strict';
import test from 'node:test';
import { isLoopbackSource, sameOrigin, validResource, validSource } from './security';
import { entryUrl, previewMode, PREVIEW_NAME } from './entry';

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

test('development uses synthetic data only when explicitly requested', () => {
  const runtime = { isPackaged: false, name: PREVIEW_NAME, env: {} };
  assert.equal(previewMode(runtime), false);
  assert.equal(entryUrl(runtime, '/notes'), 'http://127.0.0.1:5173');

  const preview = { ...runtime, env: { UNIMIND_DESKTOP_PREVIEW: '1' } };
  assert.equal(previewMode(preview), true);
  assert.equal(entryUrl(preview, '/notes'), 'http://127.0.0.1:5175/api/ai/dsh-preview/student-b/');

  const custom = { ...runtime, env: { UNIMIND_DESKTOP_URL: 'http://127.0.0.1:4173/test' } };
  assert.equal(entryUrl(custom, '/notes'), 'http://127.0.0.1:4173/test');
});

test('packaged Preview uses the online login and ignores development settings', () => {
  const runtime = { isPackaged: true, name: PREVIEW_NAME, env: {} };
  assert.equal(previewMode(runtime), true);
  assert.equal(entryUrl(runtime, '/notes'), 'https://unimind-ai.com/login?next=%2Fnotes');

  const developmentEnv = { UNIMIND_DESKTOP_PREVIEW: '1', UNIMIND_DESKTOP_URL: 'http://127.0.0.1:5175/api/ai/dsh-preview/student-b/' };
  assert.equal(entryUrl({ ...runtime, env: developmentEnv }, '/notes'), 'https://unimind-ai.com/login?next=%2Fnotes');

  const custom = { ...runtime, env: { ...developmentEnv, UNIMIND_PREVIEW_SITE_URL: 'https://preview.example.test' } };
  assert.equal(entryUrl(custom, '/courses'), 'https://preview.example.test/login?next=%2Fcourses');
});

test('the packaged release ignores Preview settings', () => {
  const runtime = {
    isPackaged: true,
    name: 'UniMind',
    env: { UNIMIND_DESKTOP_PREVIEW: '1', UNIMIND_PREVIEW_SITE_URL: 'https://preview.example.test' },
  };
  assert.equal(previewMode(runtime), false);
  assert.equal(entryUrl(runtime, '/xiaoyu'), 'https://unimind-ai.com/login?next=%2Fxiaoyu');
});
