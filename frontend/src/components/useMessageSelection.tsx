import { useState, type MouseEvent } from 'react';
import { Export, Trash } from '@phosphor-icons/react';
import { Button } from '@/components/ui/button';
import type { Message } from '@/hooks/useAgentConversation';
import { t } from '@/i18n';
import { MessageShareSheet } from './MessageShareSheet';
import { stripStreamingCitations } from './workbench/workbenchCitations';

function item({ id, role, content }: Message) {
  return { id, role, text: role === 'assistant' ? stripStreamingCitations(content) : content };
}

export function useMessageSelection(conversationId: string, messages: Message[], remove?: (ids: number[]) => Promise<boolean>, save?: (rows: Message[]) => Promise<boolean>) {
  const [ids, setIds] = useState<number[] | null>(null);
  const [takingNotes, setTakingNotes] = useState(false);
  const [sharing, setSharing] = useState(false);
  const [preview, setPreview] = useState(false);
  const [busy, setBusy] = useState(false);
  const [selectionConversation, setSelectionConversation] = useState(conversationId);
  if (ids && (!remove || selectionConversation !== conversationId)) {
    setIds(null);
    setPreview(false);
  }

  const toggle = (id: number) => {
    if (!busy) setIds(prev => prev?.includes(id) ? prev.filter(item => item !== id) : [...(prev ?? []), id]);
  };
  const start = (id: number, share: boolean, notes = false) => {
    setTakingNotes(notes);
    setSelectionConversation(conversationId);
    setSharing(share);
    setIds([id]);
  };
  const exitOnBlank = ids && !busy ? (event: MouseEvent) => {
    const target = event.target;
    if (target === event.currentTarget || (target instanceof Element &&
      target.matches('.um-agent-message-list, .um-agent-message-list > time, .um-chat-bubble, .um-chat-bubble > div, .um-course-chat-message, .um-course-project-message'))) {
      setIds(null);
    }
  } : undefined;
  const selected = ids && messages.filter(message => message.id && ids.includes(message.id) && !message.toolStep);
  const bar = ids && remove && selected && <>
    {takingNotes && <Button variant="ghost" onClick={() => setIds(null)}>{t('取消')}</Button>}
    <Button type="button" variant={sharing || takingNotes ? 'default' : 'destructive'} className="mx-auto flex h-[52px] w-full max-w-[720px] shrink-0 rounded-2xl text-base font-semibold"
      disabled={busy || !selected.length} onClick={async () => {
        if (sharing) return setPreview(true);
        setBusy(true);
        try {
          if (takingNotes ? await save?.(selected) : await remove(ids)) setIds(null);
        } finally {
          setBusy(false);
        }
      }}>{takingNotes ? t('添加到笔记（{0}）', { 0: selected.length }) : sharing ? <><Export />{t('分享（{0}）', { 0: selected.length })}</> : <><Trash />{t('删除（{0}）', { 0: selected.length })}</>}</Button>
    {preview && selected.length > 0 && <MessageShareSheet items={selected.map(item)}
      onClose={done => { setPreview(false); if (done) setIds(null); }} />}
  </>;
  return { selection: remove ? { ids, toggle, start } : undefined, bar, exitOnBlank };
}
