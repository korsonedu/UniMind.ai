import { getLocale, t } from '@/i18n';
import axios, { AxiosHeaders, type AxiosRequestConfig, type AxiosResponse } from 'axios';
import { Preferences } from '@capacitor/preferences';
import { isNativeOffline, setNativeOffline, OFFLINE_MESSAGE } from './offlineSession';
import { getServerOrigin } from './serverConfig';
import { toast } from 'sonner';
import { getLoginPath } from './routing';
import { getApiBaseUrl, getRegisteredAuthToken, isNativePlatform } from './serverConfig';
import { activeWorkspace, navigateToWorkspace, spaceStorageKey } from './activeWorkspace';
import type { LearningAccess } from '@/types/learning';
import {
  currentLLMContext, getRequestLLMHeaders, hasInstanceLocalCodex, isLocalCodexBackend, isLoopbackHost, LLMConfigurationError,
  LLM_HEADER_NAMES, LOCAL_CODEX_BACKEND_MESSAGE, recordInstanceComputeSource, usesViteApiProxy,
} from './llmConfig';

const api = axios.create({
  baseURL: getApiBaseUrl(),
  withCredentials: !isNativePlatform(),
  timeout: 30000,
});

const llmHeaderNames = Object.values(LLM_HEADER_NAMES);
const llmTestPath = '/users/learning/llm-test/';
const learningAccessPath = '/users/learning/access/';
const aiComputePaths = [
  /^\/ai\/(?:dsh\/)?chat\/(?:stream\/)?$/,
  /^\/ai\/projects\/\d+\/studio\/(?:[a-f0-9-]+\/submit-quiz\/)?$/i,
  /^\/ai\/projects\/\d+\/question-banks\/[a-f0-9-]+\/(?:items\/[a-f0-9-]+\/answer\/|exam-submit\/)$/i,
];

function appApiPath(destination: URL): string | null {
  if (destination.username || destination.password) return null;
  const apiBase = new URL(getApiBaseUrl(), window.location.href);
  if (destination.origin !== apiBase.origin) return null;
  const prefix = apiBase.pathname.replace(/\/$/, '');
  if (!destination.pathname.startsWith(`${prefix}/`)) return null;
  return destination.pathname.slice(prefix.length);
}

function llmRequestPath(destination: URL): string | null {
  const path = appApiPath(destination);
  return path && (path === llmTestPath || aiComputePaths.some(pattern => pattern.test(path))) ? path : null;
}

function observeInstanceComputeSource(response: AxiosResponse): void {
  const responseUrl: unknown = response.request?.responseURL;
  const url = typeof responseUrl === 'string' && responseUrl ? responseUrl : api.getUri(response.config);
  const destination = new URL(url, window.location.href);
  const path = appApiPath(destination);
  if (!path) return;

  const access = path === learningAccessPath && response.status >= 200 && response.status < 300
    ? response.data as LearningAccess | undefined
    : undefined;
  const source = Object.entries(response.headers).find(([name]) => name.toLowerCase() === 'x-unimind-compute-source')?.[1]
    ?? access?.instance_compute_source;
  // Only LearningAccess reports normal instance mode when the marker is absent.
  if (source === 'local_codex' || access?.ai_usage) {
    recordInstanceComputeSource(destination.origin, source);
  }
}

function validateLLMRequest(destination: URL, headers: Record<string, string>, context: ReturnType<typeof currentLLMContext>) {
  const current = currentLLMContext();
  if (!current.accountId || current.accountId !== context.accountId || current.serverOrigin !== context.serverOrigin
    || current.storageKey !== context.storageKey) {
    throw new LLMConfigurationError(t('当前算力设置已变更，请重新发起请求。'));
  }
  if (headers[LLM_HEADER_NAMES.mode]?.trim() === 'local_codex' && !isLocalCodexBackend()) {
    throw new LLMConfigurationError(t(LOCAL_CODEX_BACKEND_MESSAGE));
  }
  const secureTransport = destination.protocol === 'https:'
    || (destination.protocol === 'http:' && isLoopbackHost(destination.hostname));
  if (!secureTransport || (usesViteApiProxy(destination) && import.meta.env.VITE_SECURE_API_PROXY !== 'true')) {
    throw new LLMConfigurationError(t('发送自有 API Key 需要 HTTPS 或本机开发服务。'));
  }
  // Fetch may quote an invalid header value in its exception.
  if (Object.values(headers).some(value => [...value].some(char => char.charCodeAt(0) < 33 || char.charCodeAt(0) > 126))) {
    throw new LLMConfigurationError(t('算力设置中有无法发送的字符，请检查密钥和模型。'));
  }
}

function clearLLMHeaders(headers?: AxiosHeaders) {
  llmHeaderNames.forEach(name => headers?.delete(name));
}

let nativeRefresh: { credential: string; request: Promise<string> } | null = null;
let desktopRefresh: Promise<void> | null = null;
let desktopSigningOut = false;

export function usesDesktopBrowserAuth(): boolean {
  // The local Electron development build has no registered browser callback.
  return !!window.unimindDesktop && !(import.meta.env.DEV && isLocalCodexBackend());
}

function refreshDesktopSession(): Promise<void> {
  if (!desktopRefresh) {
    desktopRefresh = axios.post(`${getApiBaseUrl()}/users/desktop-auth/session/`, {}, {
      timeout: 5000, withCredentials: true,
    }).then(() => { void window.unimindDesktop?.syncIdentity().catch(() => {}); })
      .finally(() => { desktopRefresh = null; });
  }
  return desktopRefresh;
}

function requestNativeRefresh(credential: string): Promise<string> {
  if (nativeRefresh?.credential === credential) return nativeRefresh.request;
  const request = axios.post<{ token: string }>(`${getApiBaseUrl()}/users/native-session/`,
    { refresh_token: credential }, { timeout: 5000, withCredentials: false })
    .then(({ data }) => {
      if (typeof data?.token !== 'string' || !data.token) throw new Error('Missing renewed login token');
      return data.token;
    })
    .finally(() => { if (nativeRefresh?.request === request) nativeRefresh = null; });
  nativeRefresh = { credential, request };
  return request;
}

export async function logoutSession(): Promise<void> {
  if (usesDesktopBrowserAuth()) {
    desktopSigningOut = true;
    await desktopRefresh?.catch(() => {});
    try {
      await axios.delete(`${getApiBaseUrl()}/users/desktop-auth/session/`, {
        data: {}, timeout: 5000, withCredentials: true,
      });
      return;
    } catch (error) {
      if (!axios.isAxiosError(error) || error.response?.status !== 404) throw error;
    }
  }
  let pushEndpoint: string | undefined;
  if (isNativePlatform()) {
    const { useAuthStore } = await import('@/store/useAuthStore');
    const credential = useAuthStore.getState().refreshToken;
    if (credential) {
      await axios.delete(`${getApiBaseUrl()}/users/native-session/`, {
        data: { refresh_token: credential }, timeout: 5000, withCredentials: false,
      });
      return;
    }
  } else {
    pushEndpoint = await import('./pushSubscription')
      .then(({ unsubscribePush }) => unsubscribePush())
      .catch(() => undefined);
  }
  await api.post('/users/logout/', pushEndpoint ? { push_endpoint: pushEndpoint } : undefined);
}

export const backgroundRequest: AxiosRequestConfig & { background: true } = { background: true };

let csrfRequest: Promise<string> | null = null;
export function getCsrfToken(background = false): Promise<string> {
  const cookie = document.cookie.split('; ').find(item => item.startsWith('csrftoken='));
  if (cookie) return Promise.resolve(decodeURIComponent(cookie.slice('csrftoken='.length)));
  if (!csrfRequest) {
    csrfRequest = api.get('/csrf/', background ? backgroundRequest : undefined)
      .then(response => response.data.csrf_token as string)
      .finally(() => { csrfRequest = null; });
  }
  return csrfRequest;
}

api.interceptors.request.use(async (config) => {
  const llmContext = currentLLMContext();
  config.headers.set('X-UniMind-Workspace', activeWorkspace());
  if (!config.headers.has('Accept-Language')) config.headers.set('Accept-Language', getLocale());
  const native = isNativePlatform();
  const background = 'background' in config && config.background === true;
  const token = native ? getRegisteredAuthToken() : null;
  if ('nativeRetryToken' in config && config.nativeRetryToken !== token) throw new axios.CanceledError();
  if (background && native && isNativeOffline()) throw new axios.CanceledError();
  if (token && isNativeOffline() && !['get','head','options'].includes(config.method || 'get')) { toast.info(t(OFFLINE_MESSAGE), { id: 'offline-action' }); throw new Error(t(OFFLINE_MESSAGE)); }
  if (native && (config.method || 'get') === 'get' && /^\/(users\/me\/|users\/institution\/me\/features\/|notes\/)/.test(config.url || '')) config.timeout = Math.min(config.timeout || 5000, 5000);
  config.baseURL = getApiBaseUrl();
  config.withCredentials = !native;

  if (native) {
    config.withXSRFToken = false;
    config.headers.delete('X-CSRFToken');
    // Native Capacitor builds authenticate via Authorization Token without cookies to skip CSRF enforcement.
    if (token) {
      config.headers.set('Authorization', `Token ${token}`);
    } else {
      config.headers.delete('Authorization');
    }
  } else if (!['get', 'head', 'options'].includes(config.method?.toLowerCase() || 'get')) {
    // Web/Electron authenticate via httpOnly cookie (CookieTokenAuthentication) + CSRF.
    config.headers.set('X-CSRFToken', await getCsrfToken(background));
  }

  const destination = new URL(api.getUri(config), window.location.href);
  const path = config.method?.toLowerCase() === 'post' ? llmRequestPath(destination) : null;
  const explicitHeaders = path === llmTestPath && config.headers.has(LLM_HEADER_NAMES.mode)
    ? Object.fromEntries(llmHeaderNames.flatMap(name => {
      const value = config.headers.get(name);
      return typeof value === 'string' ? [[name, value]] : [];
    }))
    : null;
  clearLLMHeaders(config.headers);
  const llmHeaders = path && !hasInstanceLocalCodex() ? explicitHeaders ?? await getRequestLLMHeaders() : {};
  if (Object.keys(llmHeaders).length) {
    validateLLMRequest(destination, llmHeaders, llmContext);
    config.headers.set(llmHeaders);
    config.adapter = 'fetch';
    config.fetchOptions = { ...config.fetchOptions, redirect: 'error' };
  }
  return config;
});

api.interceptors.response.use(
  async (response) => {
    observeInstanceComputeSource(response);
    if (isNativePlatform()) {
      setNativeOffline(false);
      const id = JSON.parse(localStorage.getItem(spaceStorageKey('auth-storage')) || '{}').state?.user?.id;
      if (id > 0 && ['/users/me/','/users/institution/me/features/'].includes(response.config.url || '')) {
        await Preferences.set({ key: `unimind:identity:${getServerOrigin()}:${id}:${response.config.url}`, value: JSON.stringify(response.data) }).catch(() => { toast.info(t('本地缓存保存失败，当前在线会话仍可使用'), { id: 'offline-cache-write' }); });
      }
    }
    return response;
  },
  async (error) => {
    if (axios.isAxiosError(error) && error.response) observeInstanceComputeSource(error.response);
    if (error instanceof LLMConfigurationError) return Promise.reject(error);
    if (error.config?.background) return Promise.reject(error);
    if (error.response?.status === 403 && error.response?.data?.code === 'workspace_unavailable') {
      navigateToWorkspace(null, '/xiaoyu', true);
      return Promise.reject(error);
    }
    if (isNativePlatform() && !error.response && !axios.isCancel(error)) {
      if (getRegisteredAuthToken()) setNativeOffline(true);
      const id = JSON.parse(localStorage.getItem(spaceStorageKey('auth-storage')) || '{}').state?.user?.id;
      if (id > 0 && ['/users/me/','/users/institution/me/features/'].includes(error.config?.url || '')) {
        const { value } = await Preferences.get({ key: `unimind:identity:${getServerOrigin()}:${id}:${error.config.url}` });
        if (value && error.config.url !== '/users/me/') return { data: JSON.parse(value), status: 200, statusText: 'Offline cache', headers: {}, config: error.config };
      }
      return Promise.reject(error);
    }
    if (error.response?.status === 401 && error.config && error.config.url !== '/users/login/' && error.config.url !== '/users/login-by-code/') {
      if (usesDesktopBrowserAuth() && !desktopSigningOut && !error.config.desktopRetried && !error.config.signal?.aborted) {
        try {
          await refreshDesktopSession();
          if (desktopSigningOut) return Promise.reject(new axios.CanceledError());
          error.config.desktopRetried = true;
          return api(error.config);
        } catch (refreshError) {
          if (!axios.isAxiosError(refreshError) || ![401, 404].includes(refreshError.response?.status ?? 0)) {
            return Promise.reject(refreshError);
          }
        }
      }
      if (isNativePlatform()) {
        const { acceptNativeRefresh, useAuthStore } = await import('@/store/useAuthStore');
        const { token, refreshToken } = useAuthStore.getState();
        if (!token || error.config?.headers?.get('Authorization') !== `Token ${token}`) {
          return Promise.reject(new axios.CanceledError());
        }
        if (refreshToken && !error.config.nativeRetryToken) {
          try {
            const renewed = await requestNativeRefresh(refreshToken);
            if (!acceptNativeRefresh(refreshToken, renewed)) return Promise.reject(new axios.CanceledError());
            setNativeOffline(false);
            error.config.nativeRetryToken = renewed;
            return api(error.config);
          } catch (refreshError) {
            if (useAuthStore.getState().refreshToken !== refreshToken) return Promise.reject(new axios.CanceledError());
            if (!axios.isAxiosError(refreshError) || refreshError.response?.status !== 401) {
              if (axios.isAxiosError(refreshError) && !refreshError.response) setNativeOffline(true);
              return Promise.reject(refreshError);
            }
          }
        }
      }
      localStorage.removeItem(spaceStorageKey('auth-storage'));
      // RootRedirect clears the cache after React Query has delivered the 401.
      if (!error.config.rootIdentity) window.dispatchEvent(new Event('auth:logout'));
      if (isNativePlatform()) {
        // Let the queued Preferences removal finish before a full-page redirect.
        const { flushNativeToken } = await import('@/store/useAuthStore');
        await flushNativeToken().catch(() => {});
      }
      // The root identity check renders Landing or the login redirect itself.
      if (error.config?.url !== '/users/me/'
        && !['/', '/login', '/register', '/verify-code', '/account-callback'].includes(window.location.pathname)) {
        window.location.replace(getLoginPath(window.location.pathname + window.location.search + window.location.hash));
      }
      return Promise.reject(error);
    }
    // Only reads may be replayed after a lost response.
    const config = error.config;
    const retryCount = config?.__retryCount || 0;
    const isRetryable = config && ['get', 'head', 'options'].includes(config.method?.toLowerCase() || 'get')
      && !axios.isCancel(error) && (error.response?.status === 429 || !error.response);
    if (isRetryable && retryCount < 2) {
      config.__retryCount = retryCount + 1;
      // Respect Retry-After header if present, otherwise exponential backoff
      const retryAfter = error.response?.headers?.['retry-after'];
      const wait = !retryAfter ? NaN : /^\d+$/.test(retryAfter)
        ? Number(retryAfter) * 1000 : Date.parse(retryAfter) - Date.now();
      if (wait > 30000) return Promise.reject(error);
      const delay = Number.isFinite(wait) && wait > 0 ? wait : 1000 * Math.pow(2, retryCount);
      await new Promise(r => setTimeout(r, delay));
      if (config.signal?.aborted) throw new axios.CanceledError();
      return api(config);
    }
    if (!isNativeOffline() && navigator.onLine && axios.isAxiosError(error) && error.code === 'ERR_NETWORK') {
      toast.error(t('网络连接失败'), {
        id: 'network-connection-error',
        description: t('再试一次，反正时间是一种幻觉。——《银河搭车客指南》'),
        classNames: { description: 'italic text-muted-foreground' },
      });
    }
    return Promise.reject(error);
  }
);

// The fetch adapter retains the Request object on Axios results and errors. Drop the
// credential-bearing copies before callers receive them, after any session refresh.
api.interceptors.response.use(
  (response) => {
    if (response.config.headers.has(LLM_HEADER_NAMES.apiKey)) {
      clearLLMHeaders(response.config.headers);
      delete response.request;
    }
    return response;
  },
  (error) => {
    if (axios.isAxiosError(error) && error.config?.headers.has(LLM_HEADER_NAMES.apiKey)) {
      clearLLMHeaders(error.config.headers);
      delete error.request;
      delete error.cause;
      if (error.response) delete error.response.request;
    }
    return Promise.reject(error);
  },
);

/**
 * Build fetch RequestInit for SSE streaming requests.
 * Injects the same context that axios interceptors provide:
 *   - credentials: 'include' (Cookie auth)
 *
 * Usage:
 *   const { url, init } = await streamFetch('/api/ai/chat/stream/', { message: 'hi' }, controller.signal);
 *   const res = await fetch(url, init);
 */
export async function streamFetch(
  path: string,
  body?: Record<string, unknown>,
  signal?: AbortSignal,
  extraHeaders?: Record<string, string>,
): Promise<{ url: string; init: RequestInit }> {
  if (isNativeOffline()) { toast.info(t(OFFLINE_MESSAGE)); throw new Error(t(OFFLINE_MESSAGE)); }
  const llmContext = currentLLMContext();
  const native = isNativePlatform();
  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
    'X-UniMind-Workspace': activeWorkspace(),
    'Accept-Language': getLocale(),
  };

  if (native) {
    const token = getRegisteredAuthToken();
    if (token) {
      headers['Authorization'] = `Token ${token}`;
    }
  } else {
    headers['X-CSRFToken'] = await getCsrfToken();
  }
  let urlPath = /^https?:\/\//i.test(path) ? path : path.startsWith('/') ? path : `/${path}`;
  if (native && /^https?:\/\//i.test(path) && new URL(path).origin !== getServerOrigin()) {
    throw new Error('Streaming requests must use the configured server origin');
  }
  if (!/^https?:\/\//i.test(path)) {
    const apiBase = getApiBaseUrl().replace(/\/$/, '');
    const relativePath = urlPath === '/api' || urlPath.startsWith('/api/')
      ? urlPath.replace(/^\/api(?=\/|$)/, '')
      : urlPath;
    urlPath = `${apiBase}${relativePath}`;
  }
  const destination = new URL(urlPath, window.location.href);
  const requestHeaders = AxiosHeaders.from({ ...headers, ...extraHeaders });
  clearLLMHeaders(requestHeaders);
  const llmHeaders = llmRequestPath(destination) ? await getRequestLLMHeaders() : {};
  const usesLLMHeaders = Object.keys(llmHeaders).length > 0;
  if (usesLLMHeaders) {
    validateLLMRequest(destination, llmHeaders, llmContext);
    requestHeaders.set(llmHeaders);
  }
  return {
    url: urlPath,
    init: {
      method: 'POST',
      headers: requestHeaders.toJSON(true) as Record<string, string>,
      credentials: native ? 'omit' : 'include',
      ...(usesLLMHeaders && { redirect: 'error' }),
      body: body ? JSON.stringify(body) : undefined,
      signal,
    },
  };
}

export default api;
