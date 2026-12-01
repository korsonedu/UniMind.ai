let offline = false;
const listeners = new Set<() => void>();
export const isNativeOffline = () => offline;
export const subscribeOffline = (listener: () => void) => { listeners.add(listener); return () => { listeners.delete(listener); }; };
export function setNativeOffline(value: boolean) {
  if (offline === value) return;
  offline = value;
  listeners.forEach(listener => listener());
}
export function keepNativeSession(native: boolean, hasUser: boolean, hasToken: boolean, status?: number): boolean {
  return native && hasUser && hasToken && status !== 401 && status !== 403;
}
export const OFFLINE_MESSAGE = '当前处于离线状态，连接服务器后可用';
