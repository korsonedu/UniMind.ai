import test from 'node:test';
import assert from 'node:assert/strict';
import { nativeCacheKey } from '../src/lib/offlineCacheKey.ts';
import { readFileSync } from 'node:fs';
import { stripTypeScriptTypes } from 'node:module';
import vm from 'node:vm';

// Exercise the production cache with native storage/network boundaries replaced.
// Node's built-in TS stripping keeps this runnable without a browser or bundler.
function cacheHarness() {
  const persisted = new Map<string, string>();
  const reads: string[] = [];
  let origin = 'https://server-a.example';
  let delay: ((key: string) => Promise<{ value: string | null }>) | null = null;
  const source = stripTypeScriptTypes(readFileSync(new URL('../src/lib/offlineData.ts', import.meta.url), 'utf8'))
    .replace(/^import .*;\r?\n/gm, '').replace(/^export /gm, '');
  const cache = vm.runInNewContext(`${source}\n;({ loadOfflineCache, resetOfflineCache, queueNoteSave })`, {
    Date, Map, Set, Promise, AbortController, crypto, setTimeout, clearTimeout,
    navigator: { onLine: true }, window: { dispatchEvent: () => {} }, CustomEvent: class {},
    isNativePlatform: () => true, getServerOrigin: () => origin, nativeCacheKey,
    t: (message: string) => message,
    Preferences: {
      get: async ({ key }: { key: string }) => { reads.push(key); return delay ? delay(key) : { value: persisted.get(key) ?? null }; },
      set: async ({ key, value }: { key: string; value: string }) => { persisted.set(key, value); },
    },
  });
  return { cache, persisted, reads, origin: (value: string) => { origin = value; }, delay: (value: typeof delay) => { delay = value; } };
}

test('native storage isolates accounts and server origins', () => {
  const keys = [nativeCacheKey(1, 'http://localhost'), nativeCacheKey(2, 'http://localhost'), nativeCacheKey(1, 'https://unimind-ai.com')];
  assert.equal(new Set(keys).size, keys.length);
  for (const id of [-1, 0, NaN, Infinity, 1.5, Number.MAX_SAFE_INTEGER + 1]) assert.throws(() => nativeCacheKey(id, 'http://localhost'));
});

test('late native reads cannot hydrate data into another server origin', async () => {
  const harness = cacheHarness();
  let complete!: (value: { value: string | null }) => void;
  harness.delay(() => new Promise(resolve => { complete = resolve; }));
  const first = harness.cache.loadOfflineCache(7);
  harness.origin('https://server-b.example');
  const second = harness.cache.loadOfflineCache(7);
  harness.delay(null);
  complete({ value: JSON.stringify({ version: 1, userId: 7, notes: [{ title: 'Secret A' }], notebooks: [], tags: [], practice: {}, outbox: [], updatedAt: '' }) });
  assert.equal(await first, null);
  assert.equal((await second).notes.length, 0);
  assert.ok(harness.reads.at(-1)?.includes(encodeURIComponent('https://server-b.example')));
});

test('an origin change cancels a pending write instead of writing into the new server partition', async () => {
  const harness = cacheHarness();
  await harness.cache.loadOfflineCache(7);
  const write = harness.cache.queueNoteSave(7, 1, 1, { title: 'Pending' });
  harness.origin('https://server-b.example');
  await assert.rejects(write);
  assert.equal(harness.persisted.size, 0);
  harness.cache.resetOfflineCache();
});
