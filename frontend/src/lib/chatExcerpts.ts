import type { TeachingMarker } from '@/hooks/useAgentConversation';
import type { ChatBubbleMessage } from '@/components/ChatBubble';
import { t } from '@/i18n';
import { notesApi } from '@/lib/notes';
import { toast } from 'sonner';

export function highlightExcerpt(range: Range) {
  if (!range.startContainer.isConnected || !CSS.highlights) return;
  const highlight = new Highlight(range);
  CSS.highlights.set('um-return', highlight);
  window.setTimeout(() => { if (CSS.highlights.get('um-return') === highlight) CSS.highlights.delete('um-return'); }, 2500);
}

export function locateExcerpt(target: HTMLElement, quote: string) {
  const walker = document.createTreeWalker(target, NodeFilter.SHOW_TEXT);
  const start = target.textContent.indexOf(quote);
  if (!quote || start < 0) return false;
  const range = document.createRange();
  let offset = 0;
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    const end = offset + (node.textContent?.length ?? 0);
    if (start >= offset && start < end) range.setStart(node, start - offset);
    if (start + quote.length <= end) {
      range.setEnd(node, start + quote.length - offset);
      range.startContainer.parentElement?.scrollIntoView({ block: 'center' });
      highlightExcerpt(range);
      return true;
    }
    offset = end;
  }
  return false;
}

export async function saveChatExcerpts(conversationId: string, chatProject: number | null | undefined, rows: ChatBubbleMessage[]) {
  const base = '/xiaoyu?' + (chatProject ? 'project=' + chatProject + '&' : '') + 'conversation=' + conversationId;
  const content = rows.map(row => {
    const block = (row.metadata?.ulp as TeachingMarker | undefined)?.title;
    const by = row.role === 'user' ? t('我') : t('小宇');
    const label = [by, block, row.timestamp && new Date(row.timestamp).toLocaleString()].filter(Boolean).join(' · ');
    return label + '\n\n> ' + row.content.replaceAll('\n', '\n> ') + '\n\n[原对话](' + base + '&message=' + row.id + ')';
  }).join('\n\n---\n\n');
  try {
    let save: Promise<void> | undefined;
    window.dispatchEvent(new CustomEvent('unimind:append-excerpt', { detail: { content, accept: (result: Promise<void>) => { save = result; } } }));
    if (save) await save;
    else await notesApi.create(null, { title: rows[0].content.slice(0, 40), content });
    toast.success(t('已添加到笔记'));
    return true;
  } catch { toast.error(t('笔记保存失败，请重试。')); return false; }
}
