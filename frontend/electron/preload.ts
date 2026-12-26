import { contextBridge, ipcRenderer, webUtils } from 'electron';
import type { FloatingContext } from './types';
import { selectionEnabled, selectionGesture, selectionText } from './selection';

const invoke = (method: string, ...args: unknown[]) => ipcRenderer.invoke(`desktop:${method}`, ...args);
const subscribe = (channel: string, callback: (value: unknown) => void) => {
  const listener = (_event: Electron.IpcRendererEvent, value: unknown) => callback(value);
  ipcRenderer.on(channel, listener);
  return () => ipcRenderer.removeListener(channel, listener);
};
type NavigationListener = (route: string, noteText?: string) => void;
let pendingNavigation: Parameters<NavigationListener> | undefined;
const navigationListeners = new Set<NavigationListener>();
ipcRenderer.on('desktop:navigate', (_event, route: string, noteText?: string) => {
  if (!navigationListeners.size) pendingNavigation = [route, noteText];
  else for (const callback of navigationListeners) callback(route, noteText);
});
let pendingResume: { reason: 'resume' | 'renderer-recovered' } | undefined;
const resumeListeners = new Set<(event: { reason: 'resume' | 'renderer-recovered' }) => void>();
ipcRenderer.on('desktop:resume', (_event, value: { reason: 'resume' | 'renderer-recovered' }) => {
  if (!resumeListeners.size) pendingResume = value;
  else for (const callback of resumeListeners) callback(value);
});
const isFloatingWindow = process.argv.includes('--unimind-floating-window');
let pendingFloatingContext: FloatingContext | undefined;
const floatingListeners = new Set<(value: FloatingContext) => void>();
if (isFloatingWindow) ipcRenderer.on('desktop:floating-context', (_event, value: FloatingContext) => {
  if (!floatingListeners.size) pendingFloatingContext = value;
  else for (const callback of floatingListeners) callback(value);
});

let observeSelection = false;
let selectionStart: MouseEvent | undefined;
ipcRenderer.on('desktop:state', (_event, state) => {
  observeSelection = selectionEnabled(state.preferences);
  if (!observeSelection) selectionStart = undefined;
});
window.addEventListener('mousedown', event => {
  if (!observeSelection || !event.isTrusted) return;
  selectionStart = event.button === 0 ? event : undefined;
  ipcRenderer.send('desktop:selection', null);
}, true);
window.addEventListener('mouseup', event => {
  if (!observeSelection || !event.isTrusted || event.button !== 0) return;
  const start = selectionStart;
  selectionStart = undefined;
  if (!start || !selectionGesture({ x: start.screenX, y: start.screenY }, { x: event.screenX, y: event.screenY }, event.detail)) return;
  const target = event.composedPath()[0];
  if ([start.target, target].some(element => element instanceof HTMLInputElement && element.type === 'password')) return;
  setTimeout(() => {
    if (!observeSelection || !document.hasFocus()) return;
    const active = document.activeElement;
    if (active instanceof HTMLInputElement && active.type === 'password') return;
    const control = target instanceof HTMLInputElement || target instanceof HTMLTextAreaElement ? target : null;
    const text = selectionText(control
      ? control.value.slice(control.selectionStart ?? 0, control.selectionEnd ?? 0)
      : window.getSelection()?.toString());
    if (text) ipcRenderer.send('desktop:selection', text);
  }, 0);
}, true);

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
  noteFiles: (request: unknown) => invoke('noteFiles', request),
  modelKey: (value: unknown) => invoke('modelKey', value),
  readOfflineData: () => invoke('readOfflineData'),
  writeOfflineData: (value: unknown) => invoke('writeOfflineData', value),
  clearOfflineData: () => invoke('clearOfflineData'),
  projectFiles: (value: unknown) => invoke('projectFiles', value),
  linkDroppedProjectFolder: (projectId: number, file: File, folderId: string | null) =>
    invoke('projectFiles', { projectId, action: 'choose', folderId }, webUtils.getPathForFile(file)),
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
  onNavigate: (callback: NavigationListener) => {
    navigationListeners.add(callback);
    if (pendingNavigation) { const value = pendingNavigation; pendingNavigation = undefined; callback(...value); }
    return () => navigationListeners.delete(callback);
  },
  onResume: (callback: (event: { reason: 'resume' | 'renderer-recovered' }) => void) => {
    resumeListeners.add(callback);
    if (pendingResume) { const value = pendingResume; pendingResume = undefined; callback(value); }
    return () => resumeListeners.delete(callback);
  },
  onStateChanged: (callback: (state: unknown) => void) => subscribe('desktop:state', callback),
});
