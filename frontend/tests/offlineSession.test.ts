import test from 'node:test';
import assert from 'node:assert/strict';
import { keepNativeSession, isNativeOffline, setNativeOffline, subscribeOffline } from '../src/lib/offlineSession.ts';
test('native cached identity survives unreachable server, reachable 401 revokes it; web remains gated', () => {
  assert.equal(keepNativeSession(true,true,true),true);
  assert.equal(keepNativeSession(true,true,true,401),false);
  assert.equal(keepNativeSession(true,true,true,403),false);
  assert.equal(keepNativeSession(false,true,true),false);
  assert.equal(keepNativeSession(true,true,false),false);
  assert.equal(keepNativeSession(true,false,true),false);
  assert.equal(keepNativeSession(true,true,true,500),true);
});
test('offline subscriptions observe state and unsubscribe cleanly', () => {
  let changes = 0;
  const unsubscribe = subscribeOffline(() => { changes++; });
  setNativeOffline(true);
  assert.equal(isNativeOffline(), true);
  unsubscribe();
  setNativeOffline(false);
  assert.equal(changes, 1);
});
