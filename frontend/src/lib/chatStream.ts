import { t } from '@/i18n';
import api, { streamFetch } from '@/lib/api';
import { extractDRFMessage } from '@/lib/apiError';

// eslint-disable-next-line @typescript-eslint/no-explicit-any
export type ChatStreamPayload = Record<string, any>;

interface ReadChatStreamOptions {
  body: Record<string, unknown>;
  signal: AbortSignal;
  isCurrent: () => boolean;
}

/**
 * 统一的小宇/工作台 SSE 读取器。
 * 同一请求等待原回执，其他请求等当前轮结束后再提交。
 */
export async function* readChatStream(options: ReadChatStreamOptions): AsyncGenerator<ChatStreamPayload> {
  const { body, signal, isCurrent } = options;
  let lastWait: string | undefined;
  while (isCurrent()) {
    let waiting: string | undefined;
    for await (const event of readAttempt(options)) {
      if (event.done && event.is_error && typeof event.pending_request_id === 'string'
          && /^[a-f0-9-]{36}$/i.test(event.pending_request_id)) {
        waiting = event.pending_request_id;
        break;
      }
      yield event;
    }
    if (!waiting) return;
    if (waiting === lastWait) throw new Error(t('回复流已中断。'));
    lastWait = waiting;
    // A competing turn owns the conversation. Poll its receipt without consuming another turn.
    while (isCurrent()) {
      const { data } = await api.get(`/ai/chat-requests/${waiting}/`, { signal });
      if (!isCurrent()) return;
      if (data.status === 'pending') {
        await new Promise(resolve => setTimeout(resolve, 2000));
        continue;
      }
      const reply = data.response;
      if (waiting !== body.request_id) {
        if (data.status === 'completed' && reply?.conversation_id === body.conversation_id) {
          yield { type: 'previous_reply', reply };
        }
        break;
      }
      if (data.status === 'completed' && reply?.conversation_id === body.conversation_id) {
        if (reply.user_message) yield reply.user_message;
        yield reply;
      } else {
        yield { done: true, is_error: true, full_content: reply?.full_content || t('回复流已中断。') };
      }
      return;
    }
  }
}

async function* readAttempt({
  body,
  signal,
  isCurrent,
}: ReadChatStreamOptions): AsyncGenerator<ChatStreamPayload> {
  const { url, init } = await streamFetch('/api/ai/chat/stream/', body, signal);
  const res = await fetch(url, init);
  if (!isCurrent()) return;
  if (!res.ok) {
    const data = await res.json().catch(() => null);
    throw new Error(extractDRFMessage(data) ?? `HTTP ${res.status}`);
  }

  const reader = res.body?.getReader();
  if (!reader) throw new Error('Stream not available');

  const decoder = new TextDecoder();
  let leftover = '';
  let completed = false;

  try {
    while (true) {
      const { done, value } = await reader.read();
      if (!isCurrent()) {
        await reader.cancel();
        return;
      }
      if (done) break;

      leftover += decoder.decode(value, { stream: true });
      const lines = leftover.split('\n');
      leftover = lines.pop() || '';

      for (const line of lines) {
        if (!line.startsWith('data: ')) continue;
        let payload: ChatStreamPayload;
        try {
          payload = JSON.parse(line.slice(6));
        } catch {
          continue;
        }
        if (payload.done) completed = true;
        yield payload;
        if (!isCurrent()) {
          await reader.cancel();
          return;
        }
      }
    }
    if (isCurrent() && !completed) throw new Error(t('回复流已中断。'));
  } finally {
    try {
      await reader.cancel();
    } catch {
      /* stream already closed */
    }
  }
}
