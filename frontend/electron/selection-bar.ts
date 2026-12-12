import { app, BrowserWindow, screen, type Point } from 'electron';
import { execFile, spawn, type ChildProcess } from 'node:child_process';
import path from 'node:path';
import { createInterface } from 'node:readline';
import { getNativeLanguage, nt } from './language';
import { nativeSelectionEnabled, selectionBarPosition, selectionGesture, selectionText } from './selection';

type Action = 'ask' | 'note';

export class SelectionBar {
  private window?: BrowserWindow;
  private enabled = false;
  private nativeEnabled = false;
  private helper?: ChildProcess;
  private nativeRead = Promise.resolve();
  private text = '';
  private generation = 0;
  private hideTimer?: NodeJS.Timeout;

  constructor(private readonly webPreferences: Electron.WebPreferences,
    private readonly onAction: (action: Action, text: string) => void) {}

  get ownsWindow() { return !!this.window; }

  configure(enabled: boolean, accessibility: boolean) {
    if (this.enabled && !enabled) this.dismiss();
    this.enabled = enabled;
    const nativeEnabled = nativeSelectionEnabled(process.platform, enabled, accessibility);
    if (this.nativeEnabled === nativeEnabled) return;
    this.nativeEnabled = nativeEnabled;
    if (nativeEnabled) this.startHelper();
    else {
      this.dismiss();
      this.helper?.kill();
      this.helper = undefined;
    }
  }

  private helperPath() {
    return path.join(app.isPackaged ? path.dirname(process.execPath) : __dirname, 'selection-helper');
  }

  private startHelper() {
    const helper = spawn(this.helperPath(), [], { stdio: ['pipe', 'pipe', 'ignore'] });
    this.helper = helper;
    helper.stdin.on('error', () => {});
    const output = createInterface({ input: helper.stdout });
    let start: Point | undefined;
    const stopped = () => {
      output.close();
      if (this.helper === helper) this.helper = undefined;
    };
    helper.once('error', stopped);
    helper.once('close', stopped);
    output.on('line', line => {
      if (this.helper !== helper) return;
      if (line === 'key') { this.dismissForKey(); start = undefined; return; }
      const [kind, x, y, clicks] = line.split(' ');
      const point = { x: Number(x), y: Number(y) };
      if (kind === 'down' || kind === 'dismiss') {
        const overBar = this.contains(point);
        if (!overBar) this.dismiss();
        start = kind === 'down' && !overBar ? point : undefined;
      } else if (kind === 'up') {
        if (start && selectionGesture(start, point, Number(clicks)) && !BrowserWindow.getFocusedWindow()) {
          const request = this.generation;
          setTimeout(async () => {
            if (request !== this.generation) return;
            const text = await this.readNative();
            if (request === this.generation && !BrowserWindow.getFocusedWindow()) void this.show(text, point);
          }, 80);
        }
        start = undefined;
      }
    });
  }

  async readNative(): Promise<string> {
    if (!this.nativeEnabled) return '';
    const request = this.generation;
    // A shortcut and a mouse gesture can request reads together. Restore the clipboard before the next read.
    const read = this.nativeRead.then(() => {
      if (!this.nativeEnabled || request !== this.generation) return '';
      return new Promise<string>(resolve => {
        execFile(this.helperPath(), ['--read'], { timeout: 800, maxBuffer: 64 * 1024 }, (error, stdout) => {
          resolve(error ? '' : selectionText(stdout));
        });
      });
    });
    this.nativeRead = read.then(() => {});
    return read;
  }

  private contains(point: Point) {
    if (!this.window?.isVisible()) return false;
    const { x, y, width, height } = this.window.getBounds();
    return point.x >= x && point.x < x + width && point.y >= y && point.y < y + height;
  }

  dismissUnlessOverBar(point: Point) {
    if (!this.contains(point)) this.dismiss();
  }

  dismissForKey() {
    const request = this.generation;
    // Let a registered global shortcut consume the current selection before dismissing.
    setTimeout(() => { if (request === this.generation) this.dismiss(); }, 70);
  }

  dismiss() {
    ++this.generation;
    clearTimeout(this.hideTimer);
    this.text = '';
    this.window?.hide();
  }

  take() {
    const text = this.window?.isVisible() ? this.text : '';
    this.dismiss();
    return text;
  }

  async show(value: unknown, point = screen.getCursorScreenPoint()) {
    const text = selectionText(value);
    if (!this.enabled || !text) return;
    this.dismiss();
    const request = this.generation;
    const mac = process.platform === 'darwin';
    const language = getNativeLanguage();
    const width = (language === 'en' ? 272 : 220) + (mac ? 0 : 48);
    const height = 56;
    if (!this.window) {
      const window = new BrowserWindow({
        width, height, show: false, frame: false, transparent: true, alwaysOnTop: true,
        focusable: false, skipTaskbar: true, resizable: false, hasShadow: true, acceptFirstMouse: true,
        webPreferences: this.webPreferences,
      });
      this.window = window;
      if (mac) window.setVisibleOnAllWorkspaces(true, { visibleOnFullScreen: true, skipTransformProcessType: true });
      window.webContents.setWindowOpenHandler(() => ({ action: 'deny' }));
      window.webContents.on('will-navigate', (event, url) => {
        event.preventDefault();
        const action = url === 'unimind-selection:ask' ? 'ask' : url === 'unimind-selection:note' ? 'note' : null;
        if (!action) return;
        const selected = this.take();
        if (selected) this.onAction(action, selected);
      });
      window.on('closed', () => { this.window = undefined; this.dismiss(); });
      window.webContents.on('render-process-gone', () => { if (!window.isDestroyed()) window.destroy(); });
    }
    const window = this.window;
    const target = barUrl(language, mac);
    const position = selectionBarPosition(point, screen.getDisplayNearestPoint(point).workArea, width, height);
    window.setBounds({ ...position, width, height });
    try {
      if (window.webContents.getURL() !== target || window.webContents.isLoadingMainFrame()) await window.loadURL(target);
    } catch { return; }
    if (request !== this.generation || window.isDestroyed()) return;
    this.text = text;
    window.showInactive();
    this.hideTimer = setTimeout(() => this.dismiss(), 4000);
  }
}

function barUrl(language: string, mac: boolean) {
  const shortcut = mac ? '⌘⇧' : 'Ctrl+⇧+';
  return `data:text/html;charset=utf-8,${encodeURIComponent(`<!doctype html>
<html lang="${language}"><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<style>
*{box-sizing:border-box}
body{margin:8px;background:transparent;font:500 13px/1 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;user-select:none}
nav{display:flex;height:40px;overflow:hidden;border-radius:9999px;background:rgba(23,23,27,.96);border:1px solid rgba(255,255,255,.12);box-shadow:0 3px 8px rgba(0,0,0,.35)}
a{flex:1;display:flex;align-items:center;justify-content:center;gap:7px;color:#fafafa;text-decoration:none;white-space:nowrap}
a+a{border-left:1px solid rgba(255,255,255,.10)}
a:hover{background:rgba(255,255,255,.10)}
kbd{color:#aeacb1;font:inherit;font-size:12px}
</style>
<nav><a href="unimind-selection:ask">${nt('问小宇')} <kbd>${shortcut}X</kbd></a>
<a href="unimind-selection:note">${nt('记笔记')} <kbd>${shortcut}N</kbd></a></nav></html>`)}`;
}
