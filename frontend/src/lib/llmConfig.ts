import { t } from '@/i18n';
import { useAuthStore } from '@/store/useAuthStore';
import { spaceStorageKey } from './activeWorkspace';
import { getApiBaseUrl } from './serverConfig';

export const DEEPSEEK_MODELS = ['deepseek-flash', 'deepseek-v4-pro'] as const;
export type DeepSeekModel = typeof DEEPSEEK_MODELS[number];
export type LLMComputeMode = 'platform' | 'user_api_key';

export interface LLMComputeConfig {
  mode: LLMComputeMode;
  apiKey: string;
  model: DeepSeekModel;
}

export const LLM_HEADER_NAMES = {
  mode: 'X-UniMind-LLM-Mode',
  apiKey: 'X-UniMind-LLM-Api-Key',
  model: 'X-UniMind-LLM-Model',
} as const;

const DEFAULT_CONFIG: LLMComputeConfig = { mode: 'platform', apiKey: '', model: DEEPSEEK_MODELS[0] };
const STORAGE_KEY = 'llm-compute-config';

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
      const saved = JSON.parse(localStorage.getItem(storageKey) || 'null');
      if (saved?.accountId === accountId && saved.serverOrigin === serverOrigin
        && (saved.baseUrl === undefined || saved.baseUrl === 'https://api.deepseek.com/v1')) {
        return {
          mode: saved.mode === 'user_api_key' && typeof saved.apiKey === 'string' && saved.apiKey.trim()
            ? 'user_api_key' : 'platform',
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

export function saveLLMConfig(config: LLMComputeConfig): void {
  const { accountId, serverOrigin, storageKey } = currentLLMContext();
  if (!accountId) throw new LLMConfigurationError(t('请登录后设置算力来源。'));
  localStorage.setItem(storageKey, JSON.stringify({ ...config, accountId, serverOrigin }));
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

export function getCustomLLMHeaders(config = getLLMConfig()): Record<string, string> {
  if (config.mode !== 'user_api_key' || !config.apiKey.trim()) return {};
  return {
    [LLM_HEADER_NAMES.mode]: config.mode,
    [LLM_HEADER_NAMES.apiKey]: config.apiKey.trim(),
    [LLM_HEADER_NAMES.model]: config.model,
  };
}
