import { noteFiles } from './note-files';
import { nt, setNativeLanguage, getNativeLanguage } from './language';
import { app, BrowserWindow, Menu, clipboard, dialog, session, ipcMain, Notification, nativeImage, protocol, powerMonitor, globalShortcut, screen, Tray, type MenuItemConstructorOptions } from 'electron';
import path from 'node:path';
import { execFile } from 'node:child_process';
import { promisify } from 'node:util';
import { readFile, writeFile } from 'node:fs/promises';
import { OfflineLibrary, courseId } from './offline';
import { DesktopUpdater } from './updater';
import { DesktopAuth } from './auth';
import { isLoopbackSource, parseAskLink, sameOrigin, validResource, validSource } from './security';
import { SelectionBar } from './selection-bar';
import { projectFiles } from './project-files';
import { selectionEnabled, selectionText as readSelectionText } from './selection';
import type { FloatingContext } from './types';
import {
  disableCodexBridge, getCodexStatus, runCodexChatCompletion, runCodexTask, setCodexBridgeEnabled,
} from './codex-bridge';

const RELEASE_URL = 'https://unimind-ai.com';
const DEV_URL = 'http://127.0.0.1:5173';
const PREVIEW_URL = 'http://127.0.0.1:5175/api/ai/dsh-preview/student-b/';

const SECURE_WEB_PREFERENCES: Electron.WebPreferences = {
  contextIsolation: true,
  nodeIntegration: false,
  sandbox: true,
  webSecurity: true,
  spellcheck: false,
  scrollBounce: process.platform === 'darwin',
  webviewTag: false,
};

let mainWindow: BrowserWindow | null = null;
const mainWindows = new Map<BrowserWindow, { pendingRoute?: string; noteText?: string; recoveryNotice?: 'resume' | 'renderer-recovered' }>();
let sourceUrl = '';
let offline: OfflineLibrary;
let updater: DesktopUpdater;
let auth: DesktopAuth;
let tray: Tray | undefined;
let offlineWindow: BrowserWindow | null = null;
const FLOATING_ROUTE = '/xiaoyu?compact=1';
let floatingWindow: BrowserWindow | null = null;
let pendingFloatingContext: FloatingContext | undefined;
let capturingScreen = false;
let floatingRequest = 0;
let quitting = false;
let preferences = { language: '', notifications: false, launchAtLogin: false, quickEntry: true, startupPage: '/xiaoyu', notifyChat: true, notifyLearning: true, floatingAssistant: true, floatingCaptureScreen: false, floatingPasteClipboard: false, floatingSelectionBar: true };
const selectionBar = new SelectionBar(SECURE_WEB_PREFERENCES, (action, text) => {
  if (action === 'ask') askSelection(text);
  else navigate('/notes?new=1', text);
});
const noticeTimes = new Map<string, number>();
protocol.registerSchemesAsPrivileged([{ scheme: 'unimind-offline', privileges: { standard: true, secure: true, supportFetchAPI: true, stream: true } }]);

function syncSelectionBar() {
  selectionBar.configure(!quitting && selectionEnabled(preferences));
}

function state() {
  return { version: app.getVersion(), platform: process.platform, preferences: { ...preferences }, downloads: offline?.list() || [], storage: offline?.storage() || { usedBytes: 0 }, learningSync: offline?.learningSync() || { pending: 0, rejected: 0 }, offlineSession: offline?.offlineSession() || null, update: updater?.state || { status: 'unconfigured' }, auth: auth?.state || { status: 'idle' } };
}
function changed() {
  const next = state();
  for (const window of mainWindows.keys()) {
    if (sameOrigin(sourceUrl, window.webContents.getURL())) window.webContents.send('desktop:state', next);
  }
  if (floatingWindow && sameOrigin(sourceUrl, floatingWindow.webContents.getURL())) {
    floatingWindow.webContents.send('desktop:state', next);
  }
}

function applyLaunchAtLogin() {
  if (!app.isPackaged || !['darwin', 'win32'].includes(process.platform)) return;
  app.setLoginItemSettings({ openAtLogin: preferences.launchAtLogin });
}
function updateTray() {
  tray?.setContextMenu(Menu.buildFromTemplate([
    { label: nt('问小宇'), enabled: preferences.floatingAssistant, click: () => showFloating() },
    { label: 'UniMind', click: showMain },
    { type: 'separator' },
    { role: 'quit', label: nt('退出 {0}', { 0: 'UniMind' }) },
  ]));
}

function registerGlobalShortcuts() {
  globalShortcut.unregisterAll();
  if (preferences.quickEntry) {
    if (!globalShortcut.register('CommandOrControl+Shift+U', showMain)) console.warn('无法注册全局快捷键 CommandOrControl+Shift+U');
  }
  if (preferences.quickEntry || selectionEnabled(preferences)) {
    if (!globalShortcut.register('CommandOrControl+Shift+N', () => {
      const text = selectionBar.take();
      if (text || preferences.quickEntry) navigate('/notes?new=1', text);
    })) console.warn('无法注册全局快捷键 CommandOrControl+Shift+N');
  }
  if (!preferences.floatingAssistant) return;
  if (!globalShortcut.register('CommandOrControl+Shift+X', () => void toggleFloating())) console.warn('无法注册全局快捷键 CommandOrControl+Shift+X');
  if (preferences.floatingCaptureScreen && ['darwin', 'win32'].includes(process.platform)
    && !globalShortcut.register('CommandOrControl+Shift+S', () => void captureForFloating())) console.warn('无法注册全局快捷键 CommandOrControl+Shift+S');
}

function floatingPage(url: string): boolean {
  if (!sameOrigin(sourceUrl, url)) return false;
  const { pathname, searchParams } = new URL(url);
  return pathname === '/xiaoyu' && searchParams.get('compact') === '1';
}

function flushFloatingContext() {
  const contents = floatingWindow?.webContents;
  if (!pendingFloatingContext || !contents || contents.isLoadingMainFrame() || !floatingPage(contents.getURL())) return;
  contents.send('desktop:floating-context', pendingFloatingContext);
  pendingFloatingContext = undefined;
}

function askSelection(text: string) {
  showFloating({ quote: text, quickContext: { source: 'desktop_selection', selected_text: text } });
}

function showFloating(context?: FloatingContext) {
  if (!preferences.floatingAssistant || quitting) return;
  ++floatingRequest;
  pendingFloatingContext = context;
  const target = new URL(FLOATING_ROUTE, sourceUrl).href;
  if (!floatingWindow) {
    const window = new BrowserWindow({
      width: 420, height: 600, minWidth: 360, minHeight: 440, show: false, alwaysOnTop: true,
      skipTaskbar: true, title: nt('小宇浮窗'),
      webPreferences: {
        ...SECURE_WEB_PREFERENCES, preload: path.join(__dirname, 'preload.cjs'),
        additionalArguments: ['--unimind-floating-window'],
      },
    });
    floatingWindow = window;
    if (process.platform === 'darwin') window.setVisibleOnAllWorkspaces(true, { visibleOnFullScreen: true });
    installContextMenu(window);
    installSelectionDismissal(window);
    window.webContents.setWindowOpenHandler(() => ({ action: 'deny' }));
    window.webContents.on('will-navigate', (event, url) => {
      if (!sameOrigin(sourceUrl, url)) event.preventDefault();
    });
    window.webContents.on('will-redirect', event => {
      if (event.isMainFrame && !sameOrigin(sourceUrl, event.url)) event.preventDefault();
    });
    window.webContents.on('did-finish-load', () => { changed(); flushFloatingContext(); });
    window.webContents.on('did-navigate-in-page', flushFloatingContext);
    window.webContents.on('before-input-event', (event, input) => {
      if (input.type === 'keyDown' && input.key === 'Escape') { event.preventDefault(); window.hide(); }
    });
    window.on('close', event => { if (!quitting) { event.preventDefault(); window.hide(); } });
    window.on('hide', () => { pendingFloatingContext = undefined; });
    window.on('closed', () => { floatingWindow = null; pendingFloatingContext = undefined; });
    window.webContents.on('render-process-gone', () => { if (!window.isDestroyed()) window.destroy(); });
    void window.loadURL(target).catch(() => {});
  } else if (!floatingWindow.webContents.isLoadingMainFrame() && !floatingPage(floatingWindow.webContents.getURL())) {
    void floatingWindow.loadURL(target).catch(() => {});
  }
  if (floatingWindow.isMinimized()) floatingWindow.restore();
  floatingWindow.show();
  floatingWindow.focus();
  flushFloatingContext();
}

async function readClipboardImage(): Promise<Buffer | undefined> {
  try {
    const entries = await clipboard.read();
    for (const type of ['image/png', 'image/jpeg'] as const) {
      const entry = entries.find(item => item.types.includes(type));
      if (entry) return Buffer.from(await (await entry.getType(type)).arrayBuffer());
    }
  } catch { /* Clipboard access can be unavailable. */ }
}

function floatingImage(bytes: Buffer): string | undefined {
  let image = nativeImage.createFromBuffer(bytes);
  if (image.isEmpty()) return;
  const { width, height } = image.getSize();
  const bound = width >= height ? 'width' : 'height';
  if (Math.max(width, height) > 1600) image = image.resize({ [bound]: 1600, quality: 'best' });
  let jpeg = image.toJPEG(85);
  if (jpeg.length > 1_500_000) jpeg = image.resize({ [bound]: 1200, quality: 'best' }).toJPEG(75);
  if (jpeg.length && jpeg.length <= 1_500_000) return `data:image/jpeg;base64,${jpeg.toString('base64')}`;
}

async function toggleFloating() {
  if (!preferences.floatingAssistant || capturingScreen) return;
  const activeSelection = selectionBar.take();
  if (activeSelection) { askSelection(activeSelection); return; }
  if (floatingWindow?.isVisible()) { floatingWindow.hide(); return; }
  showFloating();
  if (!preferences.floatingPasteClipboard) return;
  const request = floatingRequest;
  const [text, bytes] = await Promise.all([clipboard.readText().catch(() => ''), readClipboardImage()]);
  if (request !== floatingRequest || !floatingWindow?.isVisible() || !preferences.floatingPasteClipboard) return;
  const image = bytes && floatingImage(bytes);
  if (!text.trim() && !image) return;
  pendingFloatingContext = { text: text.trim().slice(0, 4000), image };
  flushFloatingContext();
}

async function captureForFloating() {
  if (capturingScreen || !preferences.floatingAssistant || !preferences.floatingCaptureScreen) return;
  const mac = process.platform === 'darwin';
  const wasVisible = mac && floatingWindow?.isVisible();
  capturingScreen = true;
  const request = ++floatingRequest;
  let image: string | undefined;
  try {
    const before = mac ? await readClipboardImage() : undefined;
    if (mac) {
      floatingWindow?.hide();
      await promisify(execFile)('/usr/sbin/screencapture', ['-i', '-c']);
    }
    const captured = await readClipboardImage();
    if (captured && (!before || !captured.equals(before))) image = floatingImage(captured);
  } catch { /* An interrupted capture leaves the existing draft intact. */ }
  finally {
    capturingScreen = false;
  }
  if (request === floatingRequest && (image || wasVisible) && preferences.floatingCaptureScreen) {
    showFloating(image ? { image } : undefined);
  }
}

function showMain() {
  const focused = BrowserWindow.getFocusedWindow();
  if (focused && mainWindows.has(focused)) mainWindow = focused;
  if (!mainWindow) createMainWindow();
  if (mainWindow?.isMinimized()) mainWindow.restore();
  mainWindow?.show(); mainWindow?.focus();
}
function validRoute(value: unknown): value is string {
  return typeof value === 'string' && value.length <= 500 && /^\/(?:(?:settings|xiaoyu|courses|notes|tests)(?:[/?#]|$)|course\/\d+\/?(?:[?#]|$))/.test(value)
    && sameOrigin(sourceUrl, new URL(value, sourceUrl).href)
    && /^\/(?:(?:settings|xiaoyu|courses|notes|tests)(?:\/|$)|course\/\d+\/?$)/.test(new URL(value, sourceUrl).pathname) && !/[\\\r\n]/.test(value);
}
function navigate(route: string, noteText?: string) {
  if (!validRoute(route)) return;
  showMain();
  if (!mainWindow) return;
  if (mainWindow.webContents.isLoadingMainFrame()) {
    const windowState = mainWindows.get(mainWindow)!;
    windowState.pendingRoute = route;
    windowState.noteText = noteText;
  } else mainWindow.webContents.send('desktop:navigate', route, noteText);
}
function deepLink(value: string) {
  if (auth?.receive(value)) { showMain(); return; }
  if (value.startsWith('unimind://ask')) {
    const context = parseAskLink(value);
    if (context) showFloating(context);
    return;
  }
  try {
    const url = new URL(value);
    if (url.protocol !== 'unimind:' || url.username || url.password || url.port) return;
    if (!['settings', 'xiaoyu', 'courses', 'notes'].includes(url.hostname)) return;
    const route = `/${url.hostname}${url.pathname}${url.search}${url.hash}`;
    if (validRoute(route)) navigate(route);
  } catch { /* Ignore malformed external links. */ }
}
function openOffline(id?: number) {
  const target = `unimind-offline://library/${id ? `course/${courseId(id)}` : ''}`;
  if (!offlineWindow) {
    offlineWindow = new BrowserWindow({ width: 1100, height: 760, title: nt('UniMind · 离线课程'), webPreferences: { ...SECURE_WEB_PREFERENCES, partition: 'unimind-offline' } });
    installContextMenu(offlineWindow);
    offlineWindow.webContents.setWindowOpenHandler(() => ({ action: 'deny' }));
    const guard = (event: Electron.Event, url: string) => { if (!url.startsWith('unimind-offline://library/')) event.preventDefault(); };
    offlineWindow.webContents.on('will-navigate', guard);
    offlineWindow.webContents.on('will-redirect', event => guard(event, event.url));
    offlineWindow.on('closed', () => { offlineWindow = null; });
  }
  void offlineWindow.loadURL(target); offlineWindow.show();
}
function notify(value: unknown) {
  if (!value || typeof value !== 'object') throw new Error('无效通知');
  const item = value as Record<string, unknown>;
  if (typeof item.title !== 'string' || typeof item.body !== 'string' || !validRoute(item.route)) throw new Error('无效通知');
  const kind = item.kind ?? 'learning';
  if (!['chat', 'learning'].includes(kind as string)) throw new Error('无效通知类别');
  const enabled = kind === 'chat' ? preferences.notifyChat : preferences.notifyLearning;
  if (!preferences.notifications || !enabled || mainWindow?.isFocused() || !Notification.isSupported()) return;
  const key = `${item.title}:${item.route}`;
  if (Date.now() - (noticeTimes.get(key) || 0) < 60000) return;
  noticeTimes.set(key, Date.now());
  if (noticeTimes.size > 100) noticeTimes.delete(noticeTimes.keys().next().value!);
  const notice = new Notification({ title: item.title.slice(0, 80), body: item.body.slice(0, 160), silent: true });
  notice.on('click', () => navigate(item.route as string)); notice.show();
}
function validPreference(key: string, value: unknown) {
  if (['notifications', 'launchAtLogin', 'quickEntry', 'notifyChat', 'notifyLearning',
    'floatingAssistant', 'floatingCaptureScreen', 'floatingPasteClipboard', 'floatingSelectionBar'].includes(key)) return typeof value === 'boolean';
  if (key === 'language') return value === 'zh-CN' || value === 'en';
  if (key === 'startupPage') return ['/xiaoyu', '/courses', '/notes'].includes(value as string);
  return false;
}
function installIPC() {
  const localCodexActions = new Set(['setCodexBridgeEnabled', 'runCodexChatCompletion', 'runCodexTask']);
  const handlers: Record<string, (value: unknown) => unknown> = {
    getState: () => state(),
    getCodexStatus: async () => {
      const { localProxyUrl, ...status } = await getCodexStatus();
      return isLoopbackSource(sourceUrl) && localProxyUrl ? { ...status, localProxyUrl } : status;
    },
    setCodexBridgeEnabled: (enabled: unknown) => {
      if (typeof enabled !== 'boolean') throw new Error('本地 Codex 桥接开关必须为布尔值。');
      return setCodexBridgeEnabled(enabled);
    },
    runCodexChatCompletion,
    runCodexTask,
    syncIdentity: async () => { await offline.sync(); return state(); },
    startLogin: async () => { await auth.start(); return state(); },
    cancelLogin: async () => { await auth.cancel(); return state(); },
    logout: async () => {
      ++floatingRequest;
      selectionBar.dismiss();
      floatingWindow?.destroy();
      disableCodexBridge();
      try { await auth.logout(); } finally { await offline.logout(); }
      return state();
    },
    openFloatingInMain: (conversationId: unknown) => {
      const id = typeof conversationId === 'string' && /^[\da-f]{8}(?:-[\da-f]{4}){3}-[\da-f]{12}$/i.test(conversationId)
        ? conversationId : '';
      navigate(id ? `/xiaoyu?conversation=${id}` : '/xiaoyu');
      floatingWindow?.hide();
    },
    updatePreferences: async (value: unknown) => {
      if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error('无效桌面设置');
      if (!Object.entries(value).every(([key, setting]) => validPreference(key, setting))) throw new Error('无效桌面设置');
      const next = { ...preferences, ...value };
      await writeFile(path.join(app.getPath('userData'), 'desktop-preferences.json'), JSON.stringify(next));
      const languageChanged = next.language !== preferences.language;
      preferences = next;
      syncSelectionBar();
      if (!preferences.floatingAssistant) {
        ++floatingRequest;
        floatingWindow?.destroy();
      }
      if (languageChanged) {
        setNativeLanguage(preferences.language);
        installMenu();
      }
      applyLaunchAtLogin();
      registerGlobalShortcuts();
      updateTray();
      changed(); return state();
    },
    notify,
    downloadCourse: async (id: unknown) => { await offline.download(courseId(id)); return state(); },
    pauseDownload: async (id: unknown) => { await offline.pause(courseId(id)); return state(); },
    removeDownload: async (id: unknown) => { await offline.remove(courseId(id)); return state(); },
    openOfflineLibrary: () => openOffline(),
    openOfflineCourse: (id: unknown) => openOffline(courseId(id)),
    noteFiles: value => noteFiles(value, offline.offlineSession()?.userId, sourceUrl),
    modelKey: value => offline.modelKey(value),
    readOfflineData: () => offline.readOfflineData(),
    writeOfflineData: async (value: unknown) => { await offline.writeOfflineData(value); return state(); },
    clearOfflineData: async () => { await offline.clearOfflineData(); return state(); },
    checkForUpdates: async () => { await updater.check(); return state(); },
    installUpdate: () => updater.install(() => { quitting = true; }),
  };
  for (const [name, handler] of Object.entries(handlers)) ipcMain.handle(`desktop:${name}`, async (event, ...args) => {
    const window = BrowserWindow.fromWebContents(event.sender);
    if (!window || !event.senderFrame || event.senderFrame !== window.webContents.mainFrame || !sameOrigin(sourceUrl, event.senderFrame.url)) throw new Error(nt('不受信任的桌面请求'));
    if (window === floatingWindow) {
      const login = new URL(event.senderFrame.url).pathname === '/login';
      if (name !== 'getState' && !(name === 'openFloatingInMain' && floatingPage(event.senderFrame.url))
        && !(login && ['startLogin', 'cancelLogin'].includes(name))) throw new Error(nt('不受信任的桌面请求'));
    } else if (!mainWindows.has(window) || name === 'openFloatingInMain') throw new Error(nt('不受信任的桌面请求'));
    if (localCodexActions.has(name) && !isLoopbackSource(event.senderFrame.url)) {
      throw new Error(nt('本地 Codex 桥接需要连接本机 UniMind 服务。'));
    }
    try { return await handler(args[0]); }
    catch (error) { if (error instanceof Error) error.message = nt(error.message); throw error; }
  });
  ipcMain.handle('desktop:projectFiles', async (event, input: unknown, droppedFolder?: string) => {
    const window = BrowserWindow.fromWebContents(event.sender);
    if (!window || !mainWindows.has(window) || event.senderFrame !== window.webContents.mainFrame
        || !sameOrigin(sourceUrl, event.senderFrame.url) || new URL(event.senderFrame.url).pathname !== '/xiaoyu') {
      throw new Error(nt('不受信任的桌面请求'));
    }
    try {
      return await projectFiles(window, new URL(sourceUrl).origin, (route, body) => offline.json(route, body), input, droppedFolder);
    } catch (error) {
      // Filesystem errors can contain absolute paths, which stay in the desktop process.
      throw new Error(nt(error instanceof Error && !('code' in error) ? error.message : '无法访问本地项目文件'));
    }
  });
  ipcMain.on('desktop:selection', (event, value: unknown) => {
    if (!selectionEnabled(preferences)) return;
    const window = BrowserWindow.fromWebContents(event.sender);
    if (!window || (!mainWindows.has(window) && window !== floatingWindow) || !window.isFocused()
      || !event.senderFrame || event.senderFrame !== window.webContents.mainFrame || !sameOrigin(sourceUrl, event.senderFrame.url)) return;
    if (value === null) selectionBar.dismiss();
    else void selectionBar.show(value);
  });
}

function installSelectionDismissal(window: BrowserWindow) {
  window.on('blur', () => selectionBar.dismissUnlessOverBar(screen.getCursorScreenPoint()));
  window.webContents.on('did-start-navigation', event => { if (event.isMainFrame) selectionBar.dismiss(); });
  window.webContents.on('before-input-event', (_event, input) => {
    if (input.type === 'keyDown' && !['Shift', 'Control', 'Alt', 'Meta'].includes(input.key)) selectionBar.dismissForKey();
  });
}

function previewMode(): boolean {
  return app.getName().toLowerCase().includes('preview') || (!app.isPackaged && process.env.UNIMIND_DESKTOP_PREVIEW === '1');
}

function entryUrl(): string {
  if (app.isPackaged && !previewMode()) {
    const target = new URL('/login', RELEASE_URL);
    target.searchParams.set('next', preferences.startupPage);
    return target.href;
  }
  if (process.env.UNIMIND_DESKTOP_URL) return process.env.UNIMIND_DESKTOP_URL;
  if (previewMode()) return PREVIEW_URL;
  return app.isPackaged ? RELEASE_URL : DEV_URL;
}

function allowsDevelopment(source: string): boolean {
  return !app.isPackaged || previewMode() || source.startsWith('http://127.0.0.1')
    || source.startsWith('http://localhost') || source.startsWith('http://[::1]');
}

function openResourceWindow(target: string, development: boolean): void {
  const window = new BrowserWindow({
    width: 900,
    height: 650,
    minWidth: 640,
    minHeight: 480,
    title: nt('UniMind · 课程与附件'),
    parent: mainWindow ?? undefined,
    webPreferences: SECURE_WEB_PREFERENCES,
  });
  installContextMenu(window);
  window.webContents.on('will-navigate', (event, url) => {
    if (!validResource(sourceUrl, url, development)) event.preventDefault();
  });
  window.webContents.on('will-redirect', event => {
    if (!validResource(sourceUrl, event.url, development)) event.preventDefault();
  });
  window.webContents.setWindowOpenHandler(() => ({ action: 'deny' }));
  void window.loadURL(target).catch(() => {});
}

let recovering = false;
function signalRecovery(reason: 'resume' | 'renderer-recovered', window: BrowserWindow) {
  if (sameOrigin(sourceUrl, window.webContents.getURL()) && !window.webContents.isLoadingMainFrame()) window.webContents.send('desktop:resume', { reason });
  else mainWindows.get(window)!.recoveryNotice = reason;
}
async function offerRecovery(window: BrowserWindow) {
  if (recovering || quitting || window.isDestroyed()) return;
  recovering = true;
  try {
    const result = await dialog.showMessageBox(window, { type: 'warning', title: nt('UniMind 需要重新连接'), message: nt('页面暂时没有响应。可以重新连接，或先打开离线课程库。'), detail: nt('重新连接后会恢复草稿并查询原任务；执行结果不明时，可先刷新历史，再决定是否手动重试。'), buttons: [nt('重新连接'), nt('离线课程库'), nt('稍后处理')], defaultId: 0, cancelId: 2 });
    if (result.response === 0 && !window.isDestroyed()) {
      const current = window.webContents.getURL();
      mainWindows.get(window)!.recoveryNotice = 'renderer-recovered';
      void window.loadURL(sameOrigin(sourceUrl, current) ? current : sourceUrl).catch(() => {});
    } else if (result.response === 1) openOffline();
  } finally { recovering = false; }
}

function fallbackUrl(): string {
  const target = sourceUrl.replace(/&/g, '&amp;').replace(/"/g, '&quot;').replace(/</g, '&lt;');
  const html = `<!doctype html>
<html lang="${getNativeLanguage()}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>${nt('UniMind · 网络不可用')}</title>
<style>
*{box-sizing:border-box}body{margin:0;min-height:100vh;display:grid;place-items:center;padding:32px;background:#f4f2ed;color:#202226;font:15px/1.7 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}
main{width:min(440px,100%);padding:28px;border:1px solid #e2e5e9;border-radius:16px;background:#fff;box-shadow:0 8px 24px rgb(20 25 30 / 6%)}
h1{margin:0 0 8px;font-size:20px}p{margin:0 0 12px;color:#60656c}a{display:inline-block;margin-top:8px;color:#202226;font-weight:600;text-decoration:underline;text-underline-offset:3px}
small{display:block;margin-top:16px;color:#8a8f96}
</style>
</head>
<body><main>
<h1>${nt('网络暂时不可用')}</h1>
<p>${nt('无法连接 UniMind。请检查网络后重试。')}</p>
<p>${nt('离线课程库已打开，可继续观看已下载的课程。')}</p>
<a href="${target}">${nt('重新连接')}</a>
<small>UniMind ${app.getVersion()}</small>
</main></body></html>`;
  return `data:text/html;charset=utf-8,${encodeURIComponent(html)}`;
}

function createMainWindow(): void {
  const source = entryUrl();
  const development = allowsDevelopment(source);
  if (!validSource(source, development)) {
    dialog.showErrorBox(nt('UniMind 无法启动'), nt('桌面客户端只允许 HTTPS 站点或本机开发地址。'));
    app.quit();
    return;
  }
  sourceUrl = source;
  const window = new BrowserWindow({
    width: 1200,
    height: 800,
    minWidth: 900,
    minHeight: 600,
    center: true,
    resizable: true,
    fullscreen: false,
    show: false,
    title: previewMode() ? nt('UniMind Preview · 合成数据') : 'UniMind',
    titleBarStyle: 'hidden',
    ...(process.platform === 'darwin' ? { trafficLightPosition: { x: 12, y: 18 } } : { titleBarOverlay: true }),
    webPreferences: { ...SECURE_WEB_PREFERENCES, preload: path.join(__dirname, 'preload.cjs') },
  });
  mainWindows.set(window, {});
  mainWindow = window;
  const windowState = mainWindows.get(window)!;
  installContextMenu(window);
  installSelectionDismissal(window);
  window.on('focus', () => { mainWindow = window; });
  window.once('ready-to-show', () => window.show());
  window.webContents.on('will-navigate', (event, url) => {
    if (!sameOrigin(source, url)) event.preventDefault();
  });
  window.webContents.on('will-redirect', event => {
    if (event.isMainFrame && !sameOrigin(source, event.url)) event.preventDefault();
  });
  window.webContents.setWindowOpenHandler(({ url }) => {
    if (validResource(source, url, development)) openResourceWindow(url, development);
    return { action: 'deny' };
  });
  window.webContents.on('did-finish-load', () => {
    changed();
    if (windowState.recoveryNotice) { const reason = windowState.recoveryNotice; windowState.recoveryNotice = undefined; signalRecovery(reason, window); }
    if (windowState.pendingRoute) {
      window.webContents.send('desktop:navigate', windowState.pendingRoute, windowState.noteText);
      windowState.pendingRoute = windowState.noteText = undefined;
    }
  });
  window.webContents.on('did-fail-load', (_event, code, _description, url, isMainFrame) => {
    if (code === -3 || !isMainFrame || url.startsWith('data:')) return;
    window.show();
    if (app.isPackaged && !previewMode()) void window.loadURL(fallbackUrl()).catch(() => {});
    openOffline();
  });
  window.webContents.on('render-process-gone', () => { void offerRecovery(window); });
  window.on('unresponsive', () => { void offerRecovery(window); });
  window.on('closed', () => {
    mainWindows.delete(window);
    if (!mainWindows.size) disableCodexBridge();
    if (mainWindow === window) mainWindow = [...mainWindows.keys()].pop() ?? null;
  });
  void window.loadURL(source).catch(() => {});
  if (!app.isPackaged) window.webContents.openDevTools({ mode: 'detach' });
}

function installContextMenu(window: BrowserWindow): void {
  window.webContents.on('context-menu', (_event, params) => {
    const { editFlags: flags, isEditable, selectionText, linkURL, formControlType, frameURL } = params;
    const items: MenuItemConstructorOptions[] = [];
    if (isEditable) {
      items.push(
        { label: nt('撤销'), role: 'undo', enabled: flags.canUndo },
        { label: nt('重做'), role: 'redo', enabled: flags.canRedo },
        { type: 'separator' },
        { label: nt('剪切'), role: 'cut', enabled: flags.canCut },
        { label: nt('复制'), role: 'copy', enabled: flags.canCopy },
        { label: nt('粘贴'), role: 'paste', enabled: flags.canPaste },
        { label: nt('全选'), role: 'selectAll', enabled: flags.canSelectAll },
      );
    } else if (selectionText.trim()) {
      items.push({ label: nt('复制'), role: 'copy', enabled: flags.canCopy });
    }
    if (preferences.floatingAssistant && mainWindows.has(window) && sameOrigin(sourceUrl, frameURL) &&
        formControlType !== 'input-password' && selectionText.trim()) {
      if (items.length) items.push({ type: 'separator' });
      items.push({ label: nt('问小宇'), click: () => askSelection(readSelectionText(selectionText)) });
    }
    if (linkURL && validResource(sourceUrl, linkURL, allowsDevelopment(sourceUrl))) {
      if (items.length) items.push({ type: 'separator' });
      items.push(
        { label: nt('打开链接'), click: () => openResourceWindow(linkURL, allowsDevelopment(sourceUrl)) },
        { label: nt('复制链接地址'), click: () => clipboard.writeText(linkURL) },
      );
    }
    if (items.length) Menu.buildFromTemplate(items).popup({ window });
  });
}

function installMenu(): void {
  const template: MenuItemConstructorOptions[] = [];
  const appName = previewMode() ? 'UniMind Preview' : 'UniMind';
  const settings: MenuItemConstructorOptions = { label: nt('设置…'), accelerator: 'CommandOrControl+,', click: () => navigate('/settings?section=general') };
  const update: MenuItemConstructorOptions = { label: nt('检查更新…'), click: () => { navigate('/settings?section=about'); void updater.check(); } };
  const quit: MenuItemConstructorOptions = { role: 'quit', label: nt('退出 {0}', { 0: appName }) };
  const offlineLibrary: MenuItemConstructorOptions = { label: nt('离线课程库'), accelerator: 'CommandOrControl+Shift+O', click: () => openOffline() };
  const reconnect: MenuItemConstructorOptions = { label: nt('重新连接'), click: () => { showMain(); void mainWindow?.loadURL(sourceUrl); } };
  const file: MenuItemConstructorOptions[] = [
    { label: nt('新建窗口'), accelerator: 'CommandOrControl+N', click: () => createMainWindow() },
    { label: nt('新聊天'), accelerator: 'CommandOrControl+T', click: () => navigate('/xiaoyu?new=chat') },
    { label: nt('新项目…'), click: () => navigate('/xiaoyu?new=project') },
    { type: 'separator' },
    offlineLibrary,
    reconnect,
    { type: 'separator' },
    { role: 'close', label: nt('关闭窗口') },
  ];
  const study: MenuItemConstructorOptions[] = [
    { label: nt('课程'), accelerator: 'CommandOrControl+2', click: () => navigate('/courses') },
  ];
  if (process.platform === 'darwin') {
    template.push({ label: appName, submenu: [
      { role: 'about', label: nt('关于 {0}', { 0: appName }) },
      { type: 'separator' },
      settings,
      update,
      { type: 'separator' },
      { role: 'services', label: nt('服务') },
      { type: 'separator' },
      { role: 'hide', label: nt('隐藏 {0}', { 0: appName }) },
      { role: 'hideOthers', label: nt('隐藏其他') },
      { role: 'unhide', label: nt('全部显示') },
      { type: 'separator' },
      quit,
    ] });
  } else {
    file.push({ type: 'separator' }, settings, update, quit);
  }
  template.push({ label: nt('文件'), submenu: file }, { label: nt('学习'), submenu: study }, { role: 'editMenu', label: nt('编辑') });
  if (process.platform === 'darwin') template.push({ label: nt('显示'), submenu: [
    ...(!app.isPackaged ? [{ role: 'forceReload' as const, label: nt('强制重新载入') }, { role: 'toggleDevTools' as const, label: nt('切换开发者工具') }, { type: 'separator' as const }] : []),
    { role: 'resetZoom', label: nt('实际大小') },
    { role: 'zoomIn', label: nt('放大') },
    { role: 'zoomOut', label: nt('缩小') },
    { type: 'separator' },
    { role: 'togglefullscreen', label: nt('切换全屏') },
  ] });
  template.push({ role: 'windowMenu', label: nt('窗口') });
  if (process.platform !== 'darwin' && !app.isPackaged) template.push({ role: 'viewMenu' });
  Menu.setApplicationMenu(Menu.buildFromTemplate(template));
}

function installSecurity(): void {
  const allowRecording = (contents: Electron.WebContents | null, url: string) => {
    const window = contents && BrowserWindow.fromWebContents(contents);
    return !!window && mainWindows.has(window) && window.isFocused() &&
      sameOrigin(sourceUrl, url) && sameOrigin(sourceUrl, contents.getURL());
  };
  session.defaultSession.setPermissionRequestHandler((contents, permission, callback, details) => {
    if (permission !== 'media' || !details.isMainFrame || !('mediaTypes' in details) ||
        details.mediaTypes?.length !== 1 || details.mediaTypes[0] !== 'audio' || !allowRecording(contents, details.requestingUrl)) {
      return callback(false);
    }
    void dialog.showMessageBox(BrowserWindow.fromWebContents(contents)!, {
      message: nt('允许使用麦克风录制作答？'), buttons: [nt('取消'), nt('允许')], cancelId: 0, defaultId: 0,
    }).then(({ response }) => callback(response === 1 && !contents.isDestroyed() && allowRecording(contents, details.requestingUrl)),
      () => callback(false));
  });
  session.defaultSession.setPermissionCheckHandler((contents, permission, origin, details) =>
    permission === 'media' && details.mediaType === 'audio' && details.isMainFrame && allowRecording(contents, origin));
  app.on('web-contents-created', (_event, contents) => {
    contents.on('will-attach-webview', event => event.preventDefault());
  });
}

const gotLock = app.requestSingleInstanceLock();
if (!gotLock) {
  app.quit();
} else {
  let desktopReady = false;
  let pendingDeepLink = process.argv.find(arg => arg.startsWith('unimind://')) || '';
  app.on('before-quit', () => {
    quitting = true;
    selectionBar.configure(false);
    disableCodexBridge();
  });
  app.on('will-quit', () => globalShortcut.unregisterAll());
  app.on('open-url', (event, url) => { event.preventDefault(); if (desktopReady) deepLink(url); else pendingDeepLink = url; });
  app.on('second-instance', (_event, argv) => {
    const link = argv.find(arg => arg.startsWith('unimind://'));
    if (!desktopReady) { if (link) pendingDeepLink = link; return; }
    if (link) deepLink(link);
    else showMain();
  });
  // Keep the tray and shortcuts available when the last window is closed.
  app.on('window-all-closed', () => {});
  app.whenReady().then(async () => {
    sourceUrl = entryUrl();
    if (!validSource(sourceUrl, allowsDevelopment(sourceUrl))) throw new Error('桌面客户端只允许 HTTPS 站点或本机开发地址');
    try {
      const saved = JSON.parse(await readFile(path.join(app.getPath('userData'), 'desktop-preferences.json'), 'utf8'));
      if (saved && typeof saved === 'object' && !Array.isArray(saved)) {
        preferences = { ...preferences, ...Object.fromEntries(Object.entries(saved).filter(([key, value]) => validPreference(key, value))) };
      }
    } catch { /* Keep defaults if no saved preferences are available. */ }
    setNativeLanguage(preferences.language || app.getLocale());
    sourceUrl = entryUrl();
    offline = new OfflineLibrary(sourceUrl, changed, () => { offlineWindow?.close(); });
    await offline.restore();
    updater = new DesktopUpdater(previewMode(), changed);
    auth = new DesktopAuth(sourceUrl, changed, () => {
      showMain();
      void mainWindow?.loadURL(new URL(`/account-callback?next=${encodeURIComponent(preferences.startupPage)}`, sourceUrl).href).catch(() => {});
      if (floatingWindow && new URL(floatingWindow.webContents.getURL() || sourceUrl).pathname === '/login') {
        void floatingWindow.loadURL(new URL(FLOATING_ROUTE, sourceUrl).href).catch(() => {});
      }
    });
    const privateSession = session.fromPartition('unimind-offline');
    privateSession.setPermissionRequestHandler((_contents, _permission, callback) => callback(false));
    privateSession.setPermissionCheckHandler(() => false);
    privateSession.protocol.handle('unimind-offline', request => {
      const contents = offlineWindow?.webContents;
      const trustedPrivateWindow = !!contents && !contents.isDestroyed() && contents.session === privateSession
        && contents.getURL().startsWith('unimind-offline://library/');
      return offline.respond(request, trustedPrivateWindow);
    });
    setInterval(() => { if (offlineWindow) void offline.sync().catch(() => {}); }, 60000).unref();
    installIPC();
    powerMonitor.on('suspend', () => offline.suspend());
    powerMonitor.on('resume', () => {
      for (const window of mainWindows.keys()) signalRecovery('resume', window);
      if (offlineWindow) offlineWindow.webContents.reload();
    });
    if (app.isPackaged && !previewMode()) app.setAsDefaultProtocolClient('unimind');
    session.defaultSession.cookies.on('changed', (_event, cookie, cause, removed) => {
      const domain = cookie.domain?.replace(/^\./, '');
      if (cookie.name === 'auth_token' && domain && (new URL(sourceUrl).hostname === domain || new URL(sourceUrl).hostname.endsWith(`.${domain}`))) {
        if (removed && cause !== 'overwrite') disableCodexBridge();
        void offline.lock().catch(() => {});
      }
    });
    installMenu();
    installSecurity();
    const trayIcon = nativeImage.createFromPath(path.join(__dirname, '../icons/128x128.png')).resize({ width: 18, height: 18 });
    tray = new Tray(trayIcon);
    tray.setToolTip('UniMind');
    tray.on('click', () => void toggleFloating());
    updateTray();
    app.setAboutPanelOptions({ applicationName: 'UniMind', applicationVersion: app.getVersion() });
    desktopReady = true;
    applyLaunchAtLogin();
    registerGlobalShortcuts();
    syncSelectionBar();
    if (app.isPackaged && !previewMode()) {
      setTimeout(() => { void updater.check(); }, 8000).unref();
    }
    if (pendingDeepLink) { deepLink(pendingDeepLink); pendingDeepLink = ''; }
    if (!mainWindow && !floatingWindow) createMainWindow();
    app.on('activate', () => {
      showMain();
    });
  }).catch(error => {
    dialog.showErrorBox('UniMind 无法启动', String(error));
    app.quit();
  });
}
