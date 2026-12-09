import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { CinematicLanding } from '@/components/landing/CinematicLanding';
import { setLocale } from '@/i18n';

vi.mock('@/constants/version', () => ({ COPYRIGHT_YEAR: '2019-2026' }));

const macUrl = 'https://unimind-ai.com/static/desktop/2.6.3/UniMind-2.6.3-arm64.dmg';
const windowsUrl = 'https://unimind-ai.com/static/desktop/2.6.3/UniMind-2.6.3-x64-setup.exe';
const previewUrl = 'https://unimind-ai.com/static/desktop-preview/2.7.0/UniMind-Preview-2.7.0-arm64-unsigned.dmg';
const previewNote = '可与正式版共存；内测包未签名且需手动更新，首次打开若受系统拦截，请在「系统设置 → 隐私与安全性」中允许运行。';
const formalRelease = () => Response.json({ packages: { mac: macUrl, windows: windowsUrl } });

beforeEach(() => {
  setLocale('zh-CN');
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(null);
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it('在正式版下载区显示独立的 Mac 测试版直链和说明', async () => {
  vi.stubGlobal('fetch', vi.fn(async (url: string) =>
    url.endsWith('/desktop-preview-release/')
      ? Response.json({ packages: { mac: previewUrl } })
      : formalRelease(),
  ));
  render(<CinematicLanding />);

  const note = screen.getByText(previewNote);
  expect(note.hidden).toBe(true);
  expect(screen.queryByRole('link', { name: 'Mac 测试版（Apple Silicon）' })).toBeNull();

  expect((await screen.findByRole('link', { name: '下载 macOS 版' })).getAttribute('href')).toBe(macUrl);
  const preview = await screen.findByRole('link', { name: 'Mac 测试版（Apple Silicon）' });
  expect(preview.getAttribute('href')).toBe(previewUrl);
  expect(preview.hasAttribute('download')).toBe(true);
  expect(note.hidden).toBe(false);
  expect(preview.getAttribute('aria-describedby')).toBe(note.id);

  fireEvent.click(screen.getByRole('button', { name: 'Windows · x64' }));
  expect(screen.getByRole('link', { name: '下载 Windows 版' }).getAttribute('href')).toBe(windowsUrl);
  expect(preview.getAttribute('href')).toBe(previewUrl);
  expect(note.hidden).toBe(false);
});

it.each([
  ['接口返回 404', () => new Response(null, { status: 404 })],
  ['接口返回 503', () => new Response(null, { status: 503 })],
  ['缺少 Mac 安装包', () => Response.json({ packages: {} })],
  ['安装包链接无效', () => Response.json({ packages: { mac: 'https://' } })],
  ['安装包链接使用 HTTP', () => Response.json({ packages: { mac: 'http://example.test/preview.dmg' } })],
  ['请求失败', () => Promise.reject(new Error('Network error'))],
] as const)('%s时隐藏测试版链接和说明，正式版仍可下载', async (_case, previewResponse) => {
  vi.stubGlobal('fetch', vi.fn(async (url: string) =>
    url.endsWith('/desktop-preview-release/') ? previewResponse() : formalRelease(),
  ));
  await act(async () => { render(<CinematicLanding />); });

  expect(screen.getByRole('link', { name: '下载 macOS 版' }).getAttribute('href')).toBe(macUrl);
  expect(screen.queryByRole('link', { name: 'Mac 测试版（Apple Silicon）' })).toBeNull();
  expect(screen.getByText(previewNote).hidden).toBe(true);
  expect(screen.queryByRole('button', { name: '重新获取下载链接' })).toBeNull();
});

it('英文官网显示测试版安装说明', async () => {
  setLocale('en');
  vi.stubGlobal('fetch', vi.fn(async (url: string) =>
    url.endsWith('/desktop-preview-release/')
      ? Response.json({ packages: { mac: previewUrl } })
      : formalRelease(),
  ));
  render(<CinematicLanding />);

  expect(await screen.findByRole('link', { name: 'Mac preview (Apple silicon)' })).toBeTruthy();
  expect(screen.getByText('Installs alongside the release app; unsigned test build with manual updates—if macOS blocks first launch, allow it in System Settings → Privacy & Security.').hidden).toBe(false);
});
