import { Capacitor, registerPlugin } from '@capacitor/core';
import { t } from '@/i18n';
import { useAuthStore } from '@/store/useAuthStore';
import { spaceStorageKey } from './activeWorkspace';
import { getApiBaseUrl } from './serverConfig';

export const DEEPSEEK_MODELS = ['deepseek-flash', 'deepseek-v4-pro'] as const;
export type DeepSeekModel = typeof DEEPSEEK_MODELS[number];
export type LLMComputeMode = 'platform' | 'user_api_key' | 'local_codex';

export interface LLMComputeConfig {
  mode: LLMComputeMode;
  apiKey: string;
  remember?: boolean;
  sealed?: string;
  model: DeepSeekModel;
}

export const LLM_HEADER_NAMES = {
  mode: 'X-UniMind-LLM-Mode',
  apiKey: 'X-UniMind-LLM-Api-Key',
  baseUrl: 'X-UniMind-LLM-Base-Url',
  model: 'X-UniMind-LLM-Model',
} as const;

const DEFAULT_CONFIG: LLMComputeConfig = { mode: 'platform', apiKey: '', model: DEEPSEEK_MODELS[0] };
const STORAGE_KEY = 'llm-compute-config';
const localCodexInstances = new Set<string>();
let bridge: { url: string; token: string } | undefined;

export const LOCAL_CODEX_BACKEND_MESSAGE = '本地 Codex 需要连接本机 UniMind 开发服务。';
const LOCAL_CODEX_BRIDGE_MESSAGE = '本机 Codex 桥接未启动。请登录 Codex CLI 后，在「我的服务」中重新启用本地 Codex 配额。';

export class LLMConfigurationError extends Error {}

export function currentLLMContext() {
  const user = useAuthStore.getState().user;
  return {
    accountId: user?.account_id ?? user?.id,
    serverOrigin: new URL(getApiBaseUrl(), window.location.href).origin,
    storageKey: spaceStorageKey(STORAGE_KEY),
  };
}

export function getLLMConfig(): LLMComputeConfig {
  try {
    const { accountId, serverOrigin, storageKey } = currentLLMContext();
    if (accountId) {
      const key = [storageKey, serverOrigin, accountId].join(':');
      const legacy = localStorage.getItem(storageKey);
      if (legacy) {
        localStorage.removeItem(storageKey);
        if (!localStorage.getItem(key)) sessionStorage.setItem(key, legacy);
      }
      const saved = JSON.parse(sessionStorage.getItem(key) || localStorage.getItem(key) || 'null');
      if (saved?.accountId === accountId && saved.serverOrigin === serverOrigin
        && (saved.baseUrl === undefined || saved.baseUrl === 'https://api.deepseek.com/v1')) {
        return {
          mode: saved.mode === 'local_codex' || (saved.mode === 'user_api_key' && (saved.sealed || (typeof saved.apiKey === 'string' && saved.apiKey.trim())))
            ? saved.mode : 'platform',
          remember: !!saved.sealed, sealed: saved.sealed,
          apiKey: typeof saved.apiKey === 'string' ? saved.apiKey : '',
          model: saved.model === 'deepseek-v4-pro' ? saved.model : DEFAULT_CONFIG.model,
        };
      }
    }
  } catch {
    // Unavailable storage or malformed local preferences use platform compute.
  }
  return { ...DEFAULT_CONFIG };
}

const androidKey = registerPlugin<{
  run(input: { scope: string; key?: string; sealed?: string }): Promise<{ value: string }>;
}>('ModelKey');

export function canRememberModelKey() {
  return !!window.unimindDesktop?.modelKey || Capacitor.isPluginAvailable('ModelKey');
}

async function systemKey(input: { key?: string; sealed?: string }) {
  const userId = useAuthStore.getState().user?.id;
  const store = window.unimindDesktop?.modelKey;
  if (!canRememberModelKey() || !userId) throw new LLMConfigurationError(t('当前设备无法读取系统凭据，请重新输入密钥。'));
  const { storageKey: scope, serverOrigin } = currentLLMContext();
  try {
    const result = store ? await store({ ...input, userId, scope })
      : (await androidKey.run({ ...input, scope: [serverOrigin, userId, scope].join(':') })).value;
    if (userId === useAuthStore.getState().user?.id && serverOrigin === currentLLMContext().serverOrigin && scope === currentLLMContext().storageKey) return result;
  } catch { /* Keep the previous preference if the keychain is locked. */ }
  throw new LLMConfigurationError(t('无法访问系统凭据，请使用本次会话模式。'));
}

export async function withModelKey(config: LLMComputeConfig) {
  return config.sealed && !config.apiKey && config.mode === 'user_api_key'
    ? { ...config, apiKey: await systemKey({ sealed: config.sealed }) } : config;
}

export async function saveLLMConfig(config: LLMComputeConfig) {
  const { accountId, serverOrigin, storageKey } = currentLLMContext();
  if (!accountId) throw new LLMConfigurationError(t('请登录后设置算力来源。'));
  const key = [storageKey, serverOrigin, accountId].join(':');
  if (config.remember && config.apiKey) {
    config = { ...config, sealed: await systemKey({ key: config.apiKey }), apiKey: '' };
  } else if (!config.remember && config.sealed) {
    config = { ...config, apiKey: config.apiKey || await systemKey({ sealed: config.sealed }), sealed: undefined };
  }
  const temporary = !!config.apiKey;
  const target = temporary ? sessionStorage : localStorage;
  target.setItem(key, JSON.stringify({ ...config, accountId, serverOrigin }));
  (temporary ? localStorage : sessionStorage).removeItem(key);
  localStorage.removeItem(storageKey);
  return config;
}

export function isLoopbackHost(hostname: string): boolean {
  return ['127.0.0.1', 'localhost', '[::1]'].includes(hostname);
}

export function usesViteApiProxy(destination: URL): boolean {
  if (!import.meta.env.DEV || !/^\/api(?:\/|$)/.test(destination.pathname)) return false;
  const page = new URL(window.location.href);
  return page.origin === destination.origin
    || (page.protocol === destination.protocol && page.port === destination.port
      && isLoopbackHost(page.hostname) && isLoopbackHost(destination.hostname));
}

export function recordInstanceComputeSource(origin: string, source: unknown): void {
  if (source === 'local_codex') localCodexInstances.add(origin);
  else localCodexInstances.delete(origin);
}

export function hasInstanceLocalCodex(): boolean {
  return localCodexInstances.has(currentLLMContext().serverOrigin);
}

export function isLocalCodexBackend(): boolean {
  const apiBase = getApiBaseUrl();
  const page = new URL(window.location.href);
  const backend = new URL(apiBase, page);
  return (backend.protocol === 'http:' || backend.protocol === 'https:')
    && isLoopbackHost(page.hostname) && isLoopbackHost(backend.hostname)
    && !backend.username && !backend.password
    && (usesViteApiProxy(backend)
      ? import.meta.env.VITE_LOCAL_CODEX_API_PROXY === 'true'
      : /^https?:\/\//i.test(apiBase));
}

export async function setLocalCodexBridgeEnabled(enabled: boolean): Promise<boolean> {
  if (enabled && hasInstanceLocalCodex()) return false;
  if (enabled && !isLocalCodexBackend()) throw new LLMConfigurationError(t(LOCAL_CODEX_BACKEND_MESSAGE));
  if (!enabled) bridge = undefined;
  const desktop = window.unimindDesktop;
  if (!desktop?.setCodexBridgeEnabled) return false;

  const status = await desktop.setCodexBridgeEnabled(enabled);
  if (status.enabled && status.localProxyUrl && status.token) {
    const endpoint = new URL(status.localProxyUrl);
    if (endpoint.protocol === 'http:' && endpoint.hostname === '127.0.0.1' && endpoint.port
      && endpoint.pathname === '/v1/chat/completions' && !endpoint.search && !endpoint.hash
      && !endpoint.username && !endpoint.password) {
      bridge = { url: endpoint.href, token: status.token };
      return true;
    }
  }
  bridge = undefined;
  return false;
}

export function getCustomLLMHeaders(config = getLLMConfig()): Record<string, string> {
  if (hasInstanceLocalCodex()) return {};
  if (config.mode === 'local_codex' && bridge && isLocalCodexBackend()) {
    return {
      [LLM_HEADER_NAMES.mode]: config.mode,
      [LLM_HEADER_NAMES.apiKey]: bridge.token,
      [LLM_HEADER_NAMES.baseUrl]: bridge.url,
    };
  }
  if (config.mode !== 'user_api_key' || !config.apiKey.trim()) return {};
  return {
    [LLM_HEADER_NAMES.mode]: config.mode,
    [LLM_HEADER_NAMES.apiKey]: config.apiKey.trim(),
    [LLM_HEADER_NAMES.model]: config.model,
  };
}

export async function getRequestLLMHeaders(): Promise<Record<string, string>> {
  if (hasInstanceLocalCodex()) return {};
  const config = getLLMConfig();
  if (config.mode === 'local_codex') {
    const initial = currentLLMContext();
    const bridgeEnabled = await setLocalCodexBridgeEnabled(true);
    if (hasInstanceLocalCodex()) return {};
    if (!bridgeEnabled) throw new LLMConfigurationError(t(LOCAL_CODEX_BRIDGE_MESSAGE));
    const current = currentLLMContext();
    if (initial.accountId !== current.accountId || initial.storageKey !== current.storageKey
      || initial.serverOrigin !== current.serverOrigin || getLLMConfig().mode !== 'local_codex') {
      throw new LLMConfigurationError(t('当前算力设置已变更，请重新发起请求。'));
    }
  }
  return getCustomLLMHeaders(await withModelKey(config));
}
