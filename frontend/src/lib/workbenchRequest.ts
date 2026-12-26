import { isAxiosError } from 'axios';
import { currentAuthEpoch, useAuthStore } from '@/store/useAuthStore';
import { getServerOrigin } from './serverConfig';
import api from './api';

// Keep the operation ID, never answers or source content. Acknowledgement ends this attempt.
export async function workbenchRequest<T>(url: string, body: object, regenerate = false): Promise<T> {
  const epoch = currentAuthEpoch();
  const user = useAuthStore.getState().user?.id;
  const origin = getServerOrigin();
  const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(JSON.stringify(body)));
  const key = ['workbench', origin, user, url, Array.from(new Uint8Array(digest)).join('.')].join(':');
  const request_id = (!regenerate && localStorage.getItem(key)) || crypto.randomUUID();
  localStorage.setItem(key, request_id);
  const clear = () => { if (localStorage.getItem(key) === request_id) localStorage.removeItem(key); };
  for (let attempt = 0; ; attempt++) {
    if (currentAuthEpoch() !== epoch || getServerOrigin() !== origin || useAuthStore.getState().user?.id !== user)
      throw new Error('账号已切换');
    try {
      const { data } = await api.post<T>(url, { ...body, request_id }, { timeout: 180_000 });
      clear();
      return data;
    } catch (error) {
      if (!isAxiosError(error)) throw error;
      const pending = error.response?.status === 409 && error.response.data?.status === 'pending';
      if (!pending && error.response && error.response.status < 500) { clear(); throw error; }
      if (attempt >= (pending ? 60 : 1) || !navigator.onLine) throw error;
      await new Promise(resolve => setTimeout(resolve, pending ? 3000 : 800));
    }
  }
}
