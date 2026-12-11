import { contextBridge, ipcRenderer } from 'electron';

const invoke = (method: string, ...args: unknown[]) => ipcRenderer.invoke(`desktop:${method}`, ...args);
const subscribe = (channel: string, callback: (value: unknown) => void) => {
  const listener = (_event: Electron.IpcRendererEvent, value: unknown) => callback(value);
  ipcRenderer.on(channel, listener);
  return () => ipcRenderer.removeListener(channel, listener);
};
let pendingRoute: string | undefined;
const navigationListeners = new Set<(route: string) => void>();
ipcRenderer.on('desktop:navigate', (_event, route: string) => {
  if (!navigationListeners.size) pendingRoute = route;
  else for (const callback of navigationListeners) callback(route);
});
let pendingResume: { reason: 'resume' | 'renderer-recovered' } | undefined;
const resumeListeners = new Set<(event: { reason: 'resume' | 'renderer-recovered' }) => void>();
ipcRenderer.on('desktop:resume', (_event, value: { reason: 'resume' | 'renderer-recovered' }) => {
  if (!resumeListeners.size) pendingResume = value;
  else for (const callback of resumeListeners) callback(value);
});
const isFloatingWindow = process.argv.includes('--unimind-floating-window');
type FloatingContext = { text?: string; image?: string };
let pendingFloatingContext: FloatingContext | undefined;
const floatingListeners = new Set<(value: FloatingContext) => void>();
if (isFloatingWindow) ipcRenderer.on('desktop:floating-context', (_event, value: FloatingContext) => {
  if (!floatingListeners.size) pendingFloatingContext = value;
  else for (const callback of floatingListeners) callback(value);
});
contextBridge.exposeInMainWorld('unimindDesktop', {
  isFloatingWindow,
  getState: () => invoke('getState'),
  getCodexStatus: () => invoke('getCodexStatus'),
  setCodexBridgeEnabled: (enabled: boolean) => invoke('setCodexBridgeEnabled', enabled),
  runCodexChatCompletion: (payload: unknown) => invoke('runCodexChatCompletion', payload),
  runCodexTask: (payload: unknown) => invoke('runCodexTask', payload),
  syncIdentity: () => invoke('syncIdentity'),
  startLogin: () => invoke('startLogin'),
  cancelLogin: () => invoke('cancelLogin'),
  logout: () => invoke('logout'),
  updatePreferences: (value: unknown) => invoke('updatePreferences', value),
  notify: (value: unknown) => invoke('notify', value),
  downloadCourse: (courseId: number) => invoke('downloadCourse', courseId),
  pauseDownload: (courseId: number) => invoke('pauseDownload', courseId),
  removeDownload: (courseId: number) => invoke('removeDownload', courseId),
  openOfflineLibrary: () => invoke('openOfflineLibrary'),
  openOfflineCourse: (courseId: number) => invoke('openOfflineCourse', courseId),
  readOfflineData: () => invoke('readOfflineData'),
  writeOfflineData: (value: unknown) => invoke('writeOfflineData', value),
  clearOfflineData: () => invoke('clearOfflineData'),
  checkForUpdates: () => invoke('checkForUpdates'),
  installUpdate: () => invoke('installUpdate'),
  openFloatingInMain: (conversationId?: string) => invoke('openFloatingInMain', conversationId),
  onFloatingContext: (callback: (value: FloatingContext) => void) => {
    floatingListeners.add(callback);
    if (pendingFloatingContext) {
      const value = pendingFloatingContext;
      pendingFloatingContext = undefined;
      callback(value);
    }
    return () => floatingListeners.delete(callback);
  },
  onNavigate: (callback: (route: string) => void) => {
    navigationListeners.add(callback);
    if (pendingRoute) { const route = pendingRoute; pendingRoute = undefined; callback(route); }
    return () => navigationListeners.delete(callback);
  },
  onResume: (callback: (event: { reason: 'resume' | 'renderer-recovered' }) => void) => {
    resumeListeners.add(callback);
    if (pendingResume) { const value = pendingResume; pendingResume = undefined; callback(value); }
    return () => resumeListeners.delete(callback);
  },
  onStateChanged: (callback: (state: unknown) => void) => subscribe('desktop:state', callback),
});
