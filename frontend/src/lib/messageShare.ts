import { t } from '@/i18n';
import { getApiBaseUrl } from './serverConfig';

export type SharedMessage = { role: 'user' | 'assistant'; text: string };
export type ShareItem = SharedMessage & { id?: number };

export function shareText(items: SharedMessage[]) {
  return items.length === 1 ? items[0].text : items.map(item =>
    (item.role === 'user' ? t('问题') : t('小宇')) + ' · ' + item.text
  ).join('\n\n');
}

export async function loadShare(token: string, signal: AbortSignal): Promise<SharedMessage[]> {
  if (!/^[\da-f-]{36}$/i.test(token)) throw new Error();
  const response = await fetch(`${getApiBaseUrl()}/ai/shared/${token}/`, {
    credentials: 'omit', cache: 'no-store', referrerPolicy: 'no-referrer', signal,
  });
  if (!response.ok) throw new Error();
  return (await response.json()).messages;
}
