import { getServerOrigin, isNativePlatform } from './serverConfig';

// A space switch reloads the shell so no live query,
// conversation, draft or stream can silently continue in the other space.
const key = 'unimind-active-workspace';
const nativeKey = () => `${key}:${getServerOrigin()}`;

export function activeWorkspace(): string {
  return sessionStorage.getItem(key) || (isNativePlatform() ? localStorage.getItem(nativeKey()) : null) || 'personal';
}

export function setActiveWorkspace(id: number | null) {
  if (id === null) sessionStorage.removeItem(key);
  else sessionStorage.setItem(key, String(id));
  if (isNativePlatform()) {
    if (id === null) localStorage.removeItem(nativeKey());
    else localStorage.setItem(nativeKey(), String(id));
  }
}

export function spaceStorageKey(name: string) {
  const space = activeWorkspace();
  return space === 'personal' ? name : `${name}:workspace:${space}`;
}

// Commit in the new document. Cancelling beforeunload keeps the editor and its requests in the old space.
const pendingKey = key + ':navigation';
export function navigateToWorkspace(id: number | null, path: string, replace = false) {
  const [base, search] = path.split('?');
  const target = base + '?space-switch=' + crypto.getRandomValues(new Uint32Array(2)).join('-') + (search ? '&' + search : '');
  sessionStorage.setItem(pendingKey, JSON.stringify({ id, target }));
  if (replace) window.location.replace(target);
  else window.location.assign(target);
}

if (typeof window !== 'undefined' && window.location.search.startsWith('?space-switch=')) {
  const pending = JSON.parse(sessionStorage.getItem(pendingKey) || 'null');
  if (pending?.target === window.location.pathname + window.location.search) {
    sessionStorage.removeItem(pendingKey);
    setActiveWorkspace(pending.id);
    const url = new URL(window.location.href);
    url.searchParams.delete('space-switch');
    window.history.replaceState(window.history.state, '', url.pathname + url.search);
  }
}
