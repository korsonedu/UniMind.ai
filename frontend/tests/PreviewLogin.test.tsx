import { cleanup, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, expect, it, vi } from 'vitest';
import { setLocale } from '@/i18n';
import { Login } from '@/pages/Login';

vi.mock('@/pages/DesktopLogin', () => ({
  DesktopLogin: () => <button type="button">通过浏览器登录</button>,
}));

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it.each([
  { name: 'Preview', bridge: { isPreview: true }, login: '登录' },
  { name: '正式版', bridge: {}, login: '通过浏览器登录' },
])('$name 使用对应的登录入口', ({ bridge, login }) => {
  setLocale('zh-CN');
  vi.stubGlobal('unimindDesktop', bridge);
  render(<MemoryRouter initialEntries={['/login?next=%2Fxiaoyu']}><Login /></MemoryRouter>);

  expect(screen.getByRole('button', { name: login })).toBeTruthy();
  expect(Boolean(screen.queryByLabelText('密码'))).toBe(bridge.isPreview === true);
});
