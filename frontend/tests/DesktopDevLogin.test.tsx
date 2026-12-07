// @vitest-environment-options {"url":"http://127.0.0.1:5173/"}

import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import type { InternalAxiosRequestConfig } from 'axios';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { setLocale } from '@/i18n';
import api, { logoutSession } from '@/lib/api';
import { queryClient } from '@/lib/queryClient';
import { Login } from '@/pages/Login';
import { useAuthStore } from '@/store/useAuthStore';
import { useInstitutionStore } from '@/store/useInstitutionStore';

vi.mock('@/pages/DesktopLogin', () => ({
  DesktopLogin: () => <button type="button">通过浏览器登录</button>,
}));

function renderLogin() {
  return render(<MemoryRouter initialEntries={['/login?next=%2Fbilling']}>
    <Routes>
      <Route path="/login" element={<Login />} />
      <Route path="/billing" element={<h1>我的服务</h1>} />
    </Routes>
  </MemoryRouter>);
}

const originalAdapter = api.defaults.adapter;

beforeEach(() => {
  vi.stubGlobal('unimindDesktop', { updatePreferences: vi.fn().mockResolvedValue(undefined) });
  vi.stubEnv('DEV', true);
  vi.stubEnv('VITE_API_URL', '/api');
  vi.stubEnv('VITE_LOCAL_CODEX_API_PROXY', 'true');
  document.cookie = 'csrftoken=test-csrf-token; path=/';
  setLocale('zh-CN');
});

afterEach(() => {
  cleanup();
  queryClient.clear();
  useInstitutionStore.getState().clear();
  useAuthStore.setState({ user: null, token: null, refreshToken: null });
  localStorage.clear();
  document.cookie = 'csrftoken=;max-age=0;path=/';
  api.defaults.adapter = originalAdapter;
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
});

it('uses the regular cookie session for local Electron sign-in and sign-out', async () => {
  const adapter = vi.fn(async (config: InternalAxiosRequestConfig) => ({
    config,
    data: config.url === '/users/login/'
      ? { user: { id: 42, username: 'local-learner' } }
      : {},
    headers: {},
    status: 200,
    statusText: 'OK',
  }));
  api.defaults.adapter = adapter;
  renderLogin();

  fireEvent.change(screen.getByLabelText('邮箱'), { target: { value: 'local-learner' } });
  fireEvent.change(screen.getByLabelText('密码'), { target: { value: 'local-password' } });
  fireEvent.click(screen.getByRole('button', { name: '登录', exact: true }));
  await screen.findByRole('heading', { name: '我的服务' });
  expect(useAuthStore.getState().user?.id).toBe(42);
  expect(adapter.mock.calls[0][0]).toMatchObject({
    url: '/users/login/',
    data: JSON.stringify({ username: 'local-learner', password: 'local-password' }),
    withCredentials: true,
  });

  await logoutSession();
  expect(adapter.mock.calls.map(([config]) => config.url)).toContain('/users/logout/');
});

it.each([
  ['Vite proxy aimed at a remote backend', true, '/api', 'false'],
  ['explicit remote backend', true, 'https://unimind-ai.com/api', 'true'],
  ['production bundle', false, 'http://127.0.0.1:8000/api', 'true'],
] as const)('keeps desktop browser sign-in for %s', (_case, dev, url, proxy) => {
  vi.stubEnv('DEV', dev);
  vi.stubEnv('VITE_API_URL', url);
  vi.stubEnv('VITE_LOCAL_CODEX_API_PROXY', proxy);
  renderLogin();

  expect(screen.getByRole('button', { name: '通过浏览器登录' })).toBeTruthy();
});
