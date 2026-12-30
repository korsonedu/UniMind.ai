import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import * as Dialog from '@radix-ui/react-dialog';
import { ArrowLeft, ArrowUp, Stop } from '@phosphor-icons/react';
import { useAgentConversation, type Bot } from '@/hooks/useAgentConversation';
import { t } from '@/i18n';
import { MarkdownContent } from './MarkdownContent';
import api from '@/lib/api';

export type Excerpt = { message: number; text: string; range: Range; top: number; left: number };

export function ExcerptActions({ pane, open }: { pane: HTMLDivElement | null; open: (excerpt: Excerpt, explain: boolean) => void }) {
  const [excerpt, setExcerpt] = useState<Excerpt>();
  useEffect(() => {
    if (!pane) return;
    const update = () => {
      const selection = window.getSelection();
      const target = selection?.anchorNode?.parentElement?.closest<HTMLElement>('[data-native-message=assistant]');
      const message = Number(target?.dataset.messageKey);
      const text = selection?.toString().trim();
      if (!selection || !text || !message || !target || !pane.contains(target) || !target.contains(selection.focusNode)) return setExcerpt(undefined);
      const range = selection.getRangeAt(0).cloneRange();
      const rect = range.getBoundingClientRect();
      setExcerpt({ message, text: text.slice(0, 3000), range, top: rect.top > 62 ? rect.top - 50 : rect.bottom + 6,
        left: Math.min(window.innerWidth - 152, Math.max(8, rect.left + rect.width / 2 - 72)) });
    };
    document.addEventListener('selectionchange', update);
    pane.addEventListener('scroll', update);
    return () => {
      document.removeEventListener('selectionchange', update);
      pane.removeEventListener('scroll', update);
    };
  }, [pane]);
  if (!excerpt) return null;
  return createPortal(<div className="fixed z-50 flex overflow-hidden rounded-xl border bg-background text-sm shadow-lg [&_button]:px-4 [&_button]:py-3"
    style={{ top: excerpt.top, left: excerpt.left }} onPointerDown={e => e.preventDefault()}>
    <button onClick={() => open(excerpt, true)}>{t('解释')}</button>
    <button onClick={() => open(excerpt, false)}>{t('追问')}</button>
  </div>, document.body);
}

export function ChatBranch({ excerpt, explain, bot, projectId, close, revisit, useReply }: {
  excerpt: Excerpt; explain: boolean; bot: Bot; projectId: number | null; close: () => void;
  revisit: (id: string) => void; useReply: (text: string) => void;
}) {
  const branch = useAgentConversation({ recoverDrafts: false, getExtraPayload: () => ({
    project_id: projectId, chat_materials: { origin: { message: excerpt.message, action: 'branch', excerpt: excerpt.text } },
  }) });
  const started = useRef(false);
  const [related, setRelated] = useState<string[]>([]);
  const [history, setHistory] = useState(false);
  const [failed, setFailed] = useState(false);
  const end = useRef<HTMLDivElement>(null);
  useEffect(() => { branch.setBot(bot); }, [bot, branch.setBot]);
  useEffect(() => {
    if (!branch.bot || !explain || started.current) return;
    started.current = true;
    void branch.doSend(t('请结合原句解释「{0}」。', { 0: excerpt.text }));
  }, [branch.bot, branch.doSend, explain, excerpt.text]);
  useLayoutEffect(() => { end.current?.scrollIntoView({ block: 'nearest' }); }, [branch.messages]);
  const last = branch.messages.at(-1);
  const submit = () => { if (branch.input.trim() && !branch.loading) void branch.doSend(branch.input); };
  return <Dialog.Root open onOpenChange={visible => { if (!visible) close(); }}>
    <Dialog.Portal>
      <Dialog.Overlay className="fixed inset-0 z-50 bg-black/10" />
      <Dialog.Content aria-describedby={undefined} className="fixed inset-y-0 right-0 z-50 flex w-full flex-col bg-background px-5 shadow-xl sm:max-w-[440px]"
        style={{ paddingTop: 'env(safe-area-inset-top)', paddingBottom: 'max(16px,env(safe-area-inset-bottom))' }}
        onOpenAutoFocus={event => event.preventDefault()} onCloseAutoFocus={event => event.preventDefault()}>
        <Dialog.Title className="sr-only">{t('分支追问')}</Dialog.Title>
        <header className="flex items-center justify-between py-4 text-sm">
          <button data-native-back-close onClick={close} className="flex items-center gap-2"><ArrowLeft />{t('返回原句')}</button>
          <button onClick={async () => {
            if (!history) {
              setFailed(false);
              try {
                const { data } = await api.get<string[]>('/ai/history/', { params: { bot_id: bot.id, summary: 1, search: excerpt.text } });
                setRelated(data.filter(id => id !== branch.conversationId));
              } catch { setFailed(true); }
            }
            setHistory(!history);
          }}>{t('相关讨论')}</button>
        </header>
        <blockquote className="max-h-[20dvh] overflow-auto border-l-2 px-3 text-sm leading-6 text-muted-foreground">{excerpt.text}</blockquote>
        {history && <div className="max-h-36 overflow-auto py-2 text-sm">{failed ? t('搜索失败，请重新输入') : !related.length ? t('暂无匹配内容') :
          related.map((id, i) => <button key={id} className="block py-2" onClick={() => revisit(id)}>{t('相关讨论')} {i + 1}</button>)}</div>}
        <div className="min-h-0 flex-1 overflow-y-auto py-4">
          {branch.messages.filter(m => m.visible !== false && m.content).map((m, i) =>
            <div key={m._id || i} className={m.role === 'user' ? 'my-4 ml-auto w-fit rounded-2xl bg-muted px-4 py-2' : 'prose prose-sm dark:prose-invert'}>
              <MarkdownContent content={m.content} />
            </div>)}
          {branch.waitingForReply && <span role="status">{t('思考中…')}</span>}
          {!branch.loading && last?.role === 'assistant' && last.id && <button className="my-3 text-xs text-muted-foreground"
            onClick={() => useReply(last.content)}>{t('引用到主对话')}</button>}
          <div ref={end} />
        </div>
        <div className="flex gap-2 rounded-2xl border p-2">
          <textarea rows={2} className="min-w-0 flex-1 resize-none bg-transparent p-1 outline-none" aria-label={t('分支追问')} placeholder={t('继续追问')}
            value={branch.input} onChange={event => branch.setInput(event.target.value)}
            onKeyDown={event => { if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) { event.preventDefault(); submit(); } }} />
          <button className="grid size-10 place-items-center self-end rounded-full bg-primary text-primary-foreground disabled:opacity-40"
            disabled={!branch.loading && !branch.input.trim()} aria-label={branch.loading ? t('停止回答') : t('发送追问')}
            onClick={() => branch.loading ? branch.stopReply() : submit()}>{branch.loading ? <Stop weight="fill" /> : <ArrowUp />}</button>
        </div>
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>;
}
