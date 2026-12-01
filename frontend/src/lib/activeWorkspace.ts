import { getServerOrigin, isNativePlatform } from './serverConfig';

// A space switch reloads the shell so no live query,
// conversation, draft or WebSocket can silently continue in the other space.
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
