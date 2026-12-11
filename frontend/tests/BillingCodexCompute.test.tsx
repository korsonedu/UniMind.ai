// @vitest-environment-options {"url":"http://127.0.0.1:5173/"}

import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import type { AxiosResponse, InternalAxiosRequestConfig } from 'axios';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { setLocale } from '@/i18n';
import { spaceStorageKey } from '@/lib/activeWorkspace';
import api, { streamFetch } from '@/lib/api';
import { readChatStream } from '@/lib/chatStream';
import { alignTreeSource, createTreeSource, generateAtomMicroLesson, inquireKnowledgeRequirements } from '@/lib/knowledgeBuilderApi';
import {
  getCustomLLMHeaders, getLLMConfig, LOCAL_CODEX_BACKEND_MESSAGE, saveLLMConfig, setLocalCodexBridgeEnabled,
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
  model: 'deepseek-flash',
};
const savedHeaders = {
  'X-UniMind-LLM-Mode': 'user_api_key',
  [keyHeader]: savedConfig.apiKey,
  'X-UniMind-LLM-Model': savedConfig.model,
};
const localCodexConfig: LLMComputeConfig = { mode: 'local_codex', apiKey: '', model: 'deepseek-flash' };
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

describe('本地 Codex 算力', () => {
  it('展示调试实例的 Codex 算力，保留平台额度记录与原有个人设置', async () => {
    const instanceOrigin = 'http://127.0.0.1:8011';
    vi.stubEnv('VITE_API_URL', `${instanceOrigin}/api`);
    vi.stubEnv('VITE_API_ORIGIN', instanceOrigin);
    api.defaults.adapter = async config => {
      const response = await requestAdapter(config);
      if (config.url === '/users/learning/access/') {
        const instanceAccess: LearningAccess = { ...access, instance_compute_source: 'local_codex' };
        return { ...response, data: instanceAccess };
      }
      return response;
    };
    const getCodexStatus = vi.fn();
    const setCodexBridgeEnabled = vi.fn();
    vi.stubGlobal('unimindDesktop', { getCodexStatus, setCodexBridgeEnabled });
    saveLLMConfig(localCodexConfig);

    render(<BillingPage />);

    expect(await screen.findByText('当前使用：本机实例 Codex（免扣周额度）')).toBeTruthy();
    expect(screen.getByRole('progressbar', { name: '本周基础额度使用进度' }).getAttribute('aria-valuetext')).toBe('已用 5 / 5 次基础额度');
    expect(screen.queryByRole('radio')).toBeNull();
    expect(screen.queryByText('本周额度已用完，可以等待恢复或联系我们。')).toBeNull();
    expect(getCodexStatus).not.toHaveBeenCalled();
    expect(setCodexBridgeEnabled).not.toHaveBeenCalled();
    expect(JSON.parse(localStorage.getItem(spaceStorageKey(storageKey)) ?? 'null')).toMatchObject(localCodexConfig);
  });

  it('从身份请求识别实例算力，跳过旧个人设置及显式测试凭据', async () => {
    const instanceOrigin = 'http://127.0.0.1:8012';
    vi.stubEnv('VITE_API_URL', `${instanceOrigin}/api`);
    const setCodexBridgeEnabled = vi.fn();
    vi.stubGlobal('unimindDesktop', { setCodexBridgeEnabled });
    api.defaults.adapter = async config => ({
      ...await requestAdapter(config),
      headers: { 'x-unimind-compute-source': 'local_codex' },
    });
    saveLLMConfig(localCodexConfig);

    await api.get('/users/me/');

    const { init: localChat } = await streamFetch('/api/ai/chat/stream/');
    expect(new Headers(localChat.headers).has(keyHeader)).toBe(false);
    expect(setCodexBridgeEnabled).not.toHaveBeenCalled();

    saveLLMConfig(savedConfig);
    const persistedRequest = await api.post('/ai/chat/', { message: 'hello' });
    const explicitRequest = await api.post('/users/learning/llm-test/', {}, { headers: savedHeaders });
    expect(persistedRequest.config.headers.has(keyHeader)).toBe(false);
    expect(explicitRequest.config.headers.has(keyHeader)).toBe(false);
    expect(credentialRequests).toHaveLength(0);

    vi.stubEnv('VITE_API_URL', `${appOrigin}/api`);
    saveLLMConfig(savedConfig);
    const { init: ordinaryChat } = await streamFetch('/api/ai/chat/stream/');
    expect(new Headers(ordinaryChat.headers).get(keyHeader)).toBe(savedConfig.apiKey);
  });

  it('仅为本机 Codex 实例的同步图谱生成延长等待时间', async () => {
    const instanceOrigin = 'http://127.0.0.1:8013';
    const timeouts = new Map<string, number | undefined>();
    api.defaults.adapter = async config => {
      timeouts.set(config.url ?? '', config.timeout);
      const response = await requestAdapter(config);
      return config.baseURL === `${instanceOrigin}/api`
        ? { ...response, headers: { 'x-unimind-compute-source': 'local_codex' } }
        : response;
    };
    vi.stubEnv('VITE_API_URL', `${instanceOrigin}/api`);
    await api.get('/users/me/');
    const source = { source_kind: 'markdown', content: '# 示例' } as const;
    await Promise.all([
      inquireKnowledgeRequirements({ subject: '电子信息考研', mode: 'card' }),
      alignTreeSource('tree', 'source'),
      generateAtomMicroLesson('tree', 1),
      createTreeSource('tree', { ...source, auto_align: true }),
      createTreeSource('attachment', source),
    ]);
    expect(timeouts.get('/knowledge-builder/intake/')).toBe(490_000);
    expect(timeouts.get('/knowledge-builder/tree/sources/source/align/')).toBe(250_000);
    expect(timeouts.get('/knowledge-builder/tree/atoms/1/micro-lesson/')).toBe(250_000);
    expect(timeouts.get('/knowledge-builder/tree/sources/')).toBe(250_000);
    expect(timeouts.get('/knowledge-builder/attachment/sources/')).toBe(30_000);

    vi.stubEnv('VITE_API_URL', `${appOrigin}/api`);
    await inquireKnowledgeRequirements({ subject: '电子信息考研', mode: 'card' });
    await generateAtomMicroLesson('tree', 1);
    expect(timeouts.get('/knowledge-builder/intake/')).toBe(30_000);
    expect(timeouts.get('/knowledge-builder/tree/atoms/1/micro-lesson/')).toBe(75_000);
  });

  it('为远程后端上的本地 Codex 问答给出明确提示，阻止发送请求', async () => {
    const fetch = vi.fn();
    const runCodexChatCompletion = vi.fn();
    const getCodexStatus = vi.fn().mockResolvedValue({ available: true, loggedIn: true });
    vi.stubGlobal('fetch', fetch);
    vi.stubGlobal('unimindDesktop', { getCodexStatus, runCodexChatCompletion });
    saveLLMConfig(localCodexConfig);

    const completion = readChatStream({
      body: { message: 'hello' },
      signal: new AbortController().signal,
      isCurrent: () => true,
    });
    await expect(completion.next()).rejects.toThrow(LOCAL_CODEX_BACKEND_MESSAGE);
    expect(fetch).not.toHaveBeenCalled();
    expect(runCodexChatCompletion).not.toHaveBeenCalled();
  });

  it('远程后端可显示桌面 CLI 登录态，启用开关提示需要本机后端', async () => {
    const getCodexStatus = vi.fn().mockResolvedValue({ available: true, loggedIn: true });
    const setCodexBridgeEnabled = vi.fn();
    vi.stubGlobal('unimindDesktop', { getCodexStatus, setCodexBridgeEnabled });
    render(<BillingPage />);
    fireEvent.click(await screen.findByRole('radio', { name: '本地 Codex 配额（桌面端）' }));

    expect(await screen.findByText('已检测到本机 Codex CLI 已登录')).toBeTruthy();
    expect(screen.getByText(LOCAL_CODEX_BACKEND_MESSAGE)).toBeTruthy();
    expect(screen.getByRole<HTMLButtonElement>('switch', { name: '启用本地 Codex 配额' }).disabled).toBe(true);
    expect(setCodexBridgeEnabled).not.toHaveBeenCalled();
    expect(getLLMConfig().mode).toBe('platform');
  });

  it('验证本机后端可连接 Codex 后才启用，桥接令牌只发送给本机后端', async () => {
    const localBackend = 'http://127.0.0.1:8000';
    const localProxyUrl = 'http://127.0.0.1:41000/v1/chat/completions';
    const token = 'test-session-bridge-token';
    vi.stubEnv('VITE_API_URL', `${localBackend}/api`);
    vi.stubEnv('VITE_API_ORIGIN', localBackend);
    vi.stubGlobal('unimindDesktop', {
      getCodexStatus: vi.fn().mockResolvedValue({ available: true, loggedIn: true }),
      setCodexBridgeEnabled: vi.fn(async (enabled: boolean) => ({ enabled, localProxyUrl, token })),
    });
    try {
      render(<BillingPage />);
      fireEvent.click(await screen.findByRole('radio', { name: '本地 Codex 配额（桌面端）' }));
      expect(await screen.findByText('已检测到本机 Codex CLI 已登录')).toBeTruthy();
      fireEvent.click(screen.getByRole('switch', { name: '启用本地 Codex 配额' }));
      expect(await screen.findByText('当前使用：本地 Codex 配额（免扣周额度）')).toBeTruthy();
      const probe = credentialRequests.find(request => request.url === `${localBackend}/api/users/learning/llm-test/`);
      expect(probe?.headers.get(keyHeader)).toBe(token);
      expect(probe?.headers.get('X-UniMind-LLM-Mode')).toBe('local_codex');

      const { url, init } = await streamFetch('/api/ai/chat/stream/');
      expect(url).toBe(`${localBackend}/api/ai/chat/stream/`);
      expect(init.headers).toMatchObject({
        'X-UniMind-LLM-Mode': 'local_codex',
        [keyHeader]: token,
        'X-UniMind-LLM-Base-Url': localProxyUrl,
      });
      expect(localStorage.getItem(spaceStorageKey(storageKey))).not.toContain(token);
      const { init: remote } = await streamFetch(`${appOrigin}/api/ai/chat/stream/`, undefined, undefined, getCustomLLMHeaders());
      expect(new Headers(remote.headers).has(keyHeader)).toBe(false);
    } finally {
      await setLocalCodexBridgeEnabled(false);
    }
  });
});
