// @vitest-environment-options {"url":"http://127.0.0.1:5173/"}

import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import type { AxiosResponse, InternalAxiosRequestConfig } from 'axios';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { setLocale } from '@/i18n';
import { setActiveWorkspace, spaceStorageKey } from '@/lib/activeWorkspace';
import api, { streamFetch } from '@/lib/api';
import {
  getCustomLLMHeaders, getLLMConfig, saveLLMConfig,
  type LLMComputeConfig,
} from '@/lib/llmConfig';
import { BillingPage } from '@/pages/Billing';
import { useAuthStore } from '@/store/useAuthStore';
import type { LearningAccess } from '@/types/learning';

const appOrigin = 'https://app.unimind.test';
const storageKey = 'llm-compute-config';
const keyHeader = 'X-UniMind-LLM-Api-Key';
const savedConfig: LLMComputeConfig = {
  mode: 'user_api_key',
  apiKey: 'test-user-key',
  model: 'deepseek-v4-pro',
};
const savedHeaders = {
  'X-UniMind-LLM-Mode': 'user_api_key',
  [keyHeader]: savedConfig.apiKey,
  'X-UniMind-LLM-Model': savedConfig.model,
};
const viewer: NonNullable<ReturnType<typeof useAuthStore.getState>['user']> = {
  id: 7,
  username: 'test-viewer',
  nickname: 'Test Viewer',
  role: 'student',
  avatar_url: '',
  avatar_style: '',
  avatar_seed: '',
  bio: '',
  is_member: false,
  has_completed_initial_assessment: false,
};
const access: LearningAccess = {
  is_course_student: false,
  cohort: null,
  ai_usage: {
    used: 5,
    limit: 5,
    remaining: 0,
    base_remaining: 0,
    addon_remaining: 0,
    resets_at: '2026-12-14T00:00:00+08:00',
    configured: true,
    unlimited: false,
  },
  addons: [],
};

const originalAdapter = api.defaults.adapter;
const originalFetchEnv = api.defaults.env;
const requestAdapter = async (config: InternalAxiosRequestConfig): Promise<AxiosResponse> => {
  const routes: Record<string, unknown> = {
    '/users/learning/access/': access,
    '/payments/orders/': [],
  };
  return {
    config,
    data: routes[config.url ?? ''],
    headers: {},
    status: 200,
    statusText: 'OK',
  };
};
const credentialRequests: Request[] = [];
const mockApiFetch = async (input: URL | Request | string, init?: RequestInit) => {
  const request = new Request(input, init);
  credentialRequests.push(request);
  const path = new URL(request.url).pathname;
  const data = path === '/api/users/learning/llm-test/'
    ? { ok: true, model: savedConfig.model, latency_ms: 42 }
    : {};
  return Response.json(data);
};

beforeEach(() => {
  vi.stubEnv('VITE_API_URL', `${appOrigin}/api`);
  vi.stubEnv('VITE_API_ORIGIN', appOrigin);
  setLocale('zh-CN');
  useAuthStore.setState({ user: viewer });
  document.cookie = 'csrftoken=test-csrf-token; path=/';
  api.defaults.adapter = requestAdapter;
  api.defaults.env = { ...originalFetchEnv, fetch: mockApiFetch };
  credentialRequests.length = 0;
});

afterEach(() => {
  cleanup();
  useAuthStore.setState({ user: null });
  localStorage.clear();
  sessionStorage.clear();
  document.cookie = 'csrftoken=; max-age=0; path=/';
  api.defaults.adapter = originalAdapter;
  api.defaults.env = originalFetchEnv;
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
});

describe('DeepSeek 算力来源', () => {
  it('使用草稿测试连接，保存后启用自有 DeepSeek API Key', async () => {
    render(<BillingPage />);
    const platform = await screen.findByRole<HTMLInputElement>('radio', { name: '平台基础额度（默认）' });
    expect(platform.checked).toBe(true);

    fireEvent.click(screen.getByRole('radio', { name: '自有 DeepSeek API Key' }));
    const apiKey = screen.getByLabelText<HTMLInputElement>('DeepSeek API Key');
    const model = screen.getByLabelText<HTMLSelectElement>('模型名称');
    expect(apiKey.type).toBe('password');
    expect(model.value).toBe('deepseek-flash');
    fireEvent.change(apiKey, { target: { value: `  ${savedConfig.apiKey}  ` } });
    fireEvent.change(model, { target: { value: savedConfig.model } });

    fireEvent.click(screen.getByRole('button', { name: '测试连通性' }));
    expect(await screen.findByText('连接成功，模型 deepseek-v4-pro，耗时 42 毫秒。')).toBeTruthy();
    const testRequest = credentialRequests.find(request => new URL(request.url).pathname === '/api/users/learning/llm-test/');
    expect(testRequest?.method).toBe('POST');
    for (const [name, value] of Object.entries(savedHeaders)) {
      expect(testRequest?.headers.get(name)).toBe(value);
    }
    expect(getLLMConfig().mode).toBe('platform');
    expect(localStorage.getItem(spaceStorageKey(storageKey))).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: '保存并在本地启用' }));
    expect(await screen.findByText('当前使用：自有 DeepSeek API Key（免扣周额度）')).toBeTruthy();
    expect(JSON.parse(localStorage.getItem(spaceStorageKey(storageKey)) ?? 'null')).toMatchObject(savedConfig);

    fireEvent.click(platform);
    expect(getCustomLLMHeaders()).toEqual({});
  });

  it('在同一空间向本应用的 AI 请求发送密钥，其他空间和非 AI 路径不发送', async () => {
    setActiveWorkspace(42);
    saveLLMConfig(savedConfig);
    expect(getCustomLLMHeaders()).toEqual(savedHeaders);

    const { url, init } = await streamFetch('/api/ai/chat/stream/', { message: 'hello' });
    expect(url).toBe(`${appOrigin}/api/ai/chat/stream/`);
    expect(init.headers).toMatchObject(savedHeaders);
    expect(init.redirect).toBe('error');
    const response = await api.post('/ai/chat/', { message: 'hello' });
    const axiosRequest = credentialRequests.find(request => new URL(request.url).pathname === '/api/ai/chat/');
    expect(axiosRequest?.redirect).toBe('error');
    for (const [name, value] of Object.entries(savedHeaders)) {
      expect(axiosRequest?.headers.get(name)).toBe(value);
      expect(response.config.headers.has(name)).toBe(false);
    }
    expect(response.request).toBeUndefined();

    const profile = await api.get('/users/me/');
    expect(profile.config.headers.has(keyHeader)).toBe(false);
    const { init: otherStream } = await streamFetch('/api/notes/');
    expect(new Headers(otherStream.headers).has(keyHeader)).toBe(false);

    setActiveWorkspace(null);
    expect(getLLMConfig().mode).toBe('platform');
    expect(getCustomLLMHeaders()).toEqual({});
    const { init: platformStream } = await streamFetch('/api/ai/chat/stream/');
    expect(new Headers(platformStream.headers).has(keyHeader)).toBe(false);
  });

  it('在 Axios 和流式请求中移除发往外部服务的算力凭据', async () => {
    saveLLMConfig(savedConfig);
    const externalUrl = 'https://outside.unimind.test/api/ai/chat/stream/';
    const { init } = await streamFetch(externalUrl, { message: 'hello' }, undefined, savedHeaders);
    const { config } = await api.post(externalUrl, { message: 'hello' }, { headers: savedHeaders });
    for (const name of Object.keys(savedHeaders)) {
      expect(new Headers(init.headers).has(name)).toBe(false);
      expect(config.headers.has(name)).toBe(false);
    }
    expect(credentialRequests).toHaveLength(0);
  });

  it('切换到另一账号后使用平台额度', async () => {
    saveLLMConfig(savedConfig);
    expect(getCustomLLMHeaders()).toEqual(savedHeaders);
    useAuthStore.setState({ user: { ...viewer, id: 8 } });

    const { init } = await streamFetch('/api/ai/chat/stream/');
    expect(getLLMConfig().mode).toBe('platform');
    expect(new Headers(init.headers).has(keyHeader)).toBe(false);
  });

  it('切换账号时清除已打开的上一账号密钥编辑表单', async () => {
    saveLLMConfig(savedConfig);
    render(<BillingPage />);
    expect((await screen.findByLabelText<HTMLInputElement>('DeepSeek API Key')).value).toBe(savedConfig.apiKey);

    act(() => { useAuthStore.setState({ user: { ...viewer, id: 8 } }); });
    fireEvent.click(await screen.findByRole('radio', { name: '自有 DeepSeek API Key' }));
    expect(screen.getByLabelText<HTMLInputElement>('DeepSeek API Key').value).toBe('');
  });

  it('切换服务器和读到其他旧供应商配置时不发送密钥', async () => {
    saveLLMConfig(savedConfig);
    vi.stubEnv('VITE_API_URL', 'https://another.unimind.test/api');
    const { init } = await streamFetch('/api/ai/chat/stream/');
    expect(new Headers(init.headers).has(keyHeader)).toBe(false);

    vi.stubEnv('VITE_API_URL', `${appOrigin}/api`);
    const saved = JSON.parse(localStorage.getItem(spaceStorageKey(storageKey)) ?? 'null');
    localStorage.setItem(spaceStorageKey(storageKey), JSON.stringify({ ...saved, baseUrl: 'https://api.openai.com/v1' }));
    expect(getCustomLLMHeaders()).toEqual({});
  });

  it('阻止通过非本机 HTTP 服务发送密钥', async () => {
    vi.stubEnv('VITE_API_URL', 'http://insecure.unimind.test/api');
    saveLLMConfig(savedConfig);
    await expect(api.post('/ai/chat/', {})).rejects.toThrow('发送自有 API Key 需要 HTTPS 或本机开发服务。');
    await expect(streamFetch('/api/ai/dsh/chat/stream/')).rejects.toThrow('发送自有 API Key 需要 HTTPS 或本机开发服务。');
    expect(credentialRequests).toHaveLength(0);
  });
});
