import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { DesktopSettings } from '@/components/DesktopSettings';
import { setLocale } from '@/i18n';
import { useDesktopStore } from '@/lib/desktop';

beforeEach(() => {
  setLocale('zh-CN');
  useDesktopStore.setState({
    state: {
      version: '2.6.3',
      platform: 'darwin',
      preferences: { notifications: false, quickEntry: true },
      downloads: [],
      update: { status: 'unconfigured' },
    },
    error: null,
  });
});

afterEach(() => {
  cleanup();
  useDesktopStore.setState({ state: null, error: null });
  vi.unstubAllGlobals();
});

it('Preview 显示自己的版本和应用内快捷键，隐藏正式版更新和全局快捷键', () => {
  const checkForUpdates = vi.fn();
  const fetch = vi.fn();
  vi.stubGlobal('unimindDesktop', { isPreview: true, checkForUpdates });
  vi.stubGlobal('fetch', fetch);
  render(<DesktopSettings />);

  expect(screen.getByText('UniMind Preview 2.6.3')).toBeTruthy();
  expect(screen.getByRole('heading', { name: '应用内快捷键' })).toBeTruthy();
  expect(screen.queryByRole('heading', { name: '全局快捷键' })).toBeNull();
  expect(screen.queryByRole('button', { name: '检查更新' })).toBeNull();
  expect(checkForUpdates).not.toHaveBeenCalled();
  expect(fetch).not.toHaveBeenCalled();
});

it('正式版仍可查询官网更新并打开正式版安装包', async () => {
  const mac = 'https://unimind-ai.com/static/desktop/2.6.4/UniMind-2.6.4-arm64.dmg';
  const fetch = vi.fn(async () => Response.json({ version: '2.6.4', prerelease: false, packages: { mac } }));
  vi.stubGlobal('unimindDesktop', {});
  vi.stubGlobal('fetch', fetch);
  render(<DesktopSettings />);

  expect(screen.getByRole('switch', { name: '全局快捷键' })).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: '检查更新' }));
  expect((await screen.findByRole('link', { name: '下载新版' })).getAttribute('href')).toBe(mac);
  expect(fetch).toHaveBeenCalledWith(expect.stringMatching(/\/desktop-release\/$/), { cache: 'no-store' });
});
