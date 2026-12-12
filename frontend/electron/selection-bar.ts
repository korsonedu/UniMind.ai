import { BrowserWindow, screen, type Point } from 'electron';
import { getNativeLanguage, nt } from './language';
import { selectionBarPosition, selectionText } from './selection';

type Action = 'ask' | 'note';

export class SelectionBar {
  private window?: BrowserWindow;
  private enabled = false;
  private text = '';
  private generation = 0;
  private hideTimer?: NodeJS.Timeout;

  constructor(private readonly webPreferences: Electron.WebPreferences,
    private readonly onAction: (action: Action, text: string) => void) {}

  configure(enabled: boolean) {
    if (this.enabled && !enabled) this.dismiss();
    this.enabled = enabled;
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
