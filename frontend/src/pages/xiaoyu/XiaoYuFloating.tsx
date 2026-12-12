import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { ArrowUp, ArrowUpRight, Plus, X } from '@phosphor-icons/react';
import ChatBubble from '@/components/ChatBubble';
import { Button } from '@/components/ui/button';
import { t, useLocale } from '@/i18n';
import type { FloatingContext } from '@/lib/desktop';
import { useSystemStore } from '@/store/useSystemStore';
import { useXiaoYuChat } from './xiaoYuChatContext';

export function XiaoYuFloating() {
  useLocale();
  const desktop = window.unimindDesktop;
  const { chat, setPageHooks } = useXiaoYuChat();
  const { bot, input, setInput, loading, waitingForReply, messages, bindScrollPane, doSend, handleReset } = chat;
  const sendShortcut = useSystemStore(state => state.sendShortcut);
  const [image, setImage] = useState<string>();
  const [quickContext, setQuickContext] = useState<FloatingContext['quickContext']>();
  const sentImage = useRef<string | undefined>(undefined);
  const sentContext = useRef<FloatingContext['quickContext']>(undefined);
  const composer = useRef<HTMLTextAreaElement>(null);

  useEffect(() => desktop?.onFloatingContext?.(context => {
    const text = context.quote ? context.quote.split(/\r?\n/).map(line => `> ${line}`).join('\n') : context.text;
    if (text) {
      setInput(previous => {
        const room = 4000 - previous.length - (previous ? 2 : 0);
        if (room <= 0 || previous === text || previous.endsWith(`\n\n${text}`)) return previous;
        return `${previous ? `${previous}\n\n` : ''}${text.slice(0, room)}`;
      });
    }
    if (context.image) setImage(context.image);
    if (context.quickContext) setQuickContext(context.quickContext);
    composer.current?.focus();
  }), [desktop, setInput]);

  useLayoutEffect(() => {
    setPageHooks({
      getExtraPayload: () => ({
        interaction_mode: 'quick_qa',
        ...(sentImage.current ? { images: [sentImage.current] } : {}),
        ...(sentContext.current ? { quick_context: sentContext.current } : {}),
      }),
      onDone: () => {
        const attached = sentImage.current;
        const source = sentContext.current;
        setImage(current => current === attached ? undefined : current);
        setQuickContext(current => current === source ? undefined : current);
      },
    });
    return () => setPageHooks(null);
  }, [setPageHooks]);

  const canSend = !!bot && !loading && (!!input.trim() || !!image);
  const send = () => {
    if (!canSend) return;
    sentImage.current = image;
    sentContext.current = quickContext;
    void doSend(input.trim() || t('请帮我分析这张图片。'));
  };

  return <section className="flex h-dvh min-h-0 flex-col overflow-hidden bg-background text-foreground" aria-label={t('小宇浮窗')}>
    <header className="flex shrink-0 items-center gap-2 border-b px-3 py-2">
      <h1 className="mr-auto text-sm font-semibold">{t('小宇')}</h1>
      <Button size="icon" variant="ghost" aria-label={t('新对话')} title={t('新对话')} disabled={!bot || loading}
        onClick={() => { handleReset(false); setImage(undefined); setQuickContext(undefined); composer.current?.focus(); }}>
        <Plus size={17} />
      </Button>
      <Button size="sm" variant="ghost" disabled={loading}
        onClick={() => void desktop?.openFloatingInMain?.(chat.hasConversation ? chat.conversationId : undefined)}>
        {t('在主窗口中打开')}<ArrowUpRight size={15} />
      </Button>
    </header>
    <div ref={bindScrollPane} className="min-h-0 flex-1 space-y-3 overflow-y-auto px-3 py-4" aria-label={t('小宇对话')}>
      {messages.filter(msg => msg.role === 'user' || (msg.visible !== false && !msg.toolStep && msg.content)).map((msg, index) =>
        <ChatBubble key={msg._id || msg.id || index} msg={msg} isUser={msg.role === 'user'} index={index} compact streaming={msg.streaming} />)}
      {waitingForReply && <ChatBubble msg={{ role: 'assistant', content: '' }} isUser={false} index={messages.length} compact isThinking />}
    </div>
    <form className="shrink-0 border-t p-3" onSubmit={event => { event.preventDefault(); send(); }}>
      {image && <div className="mb-2 flex items-start gap-1">
        <img src={image} alt={t('剪贴板图片')} className="max-h-24 max-w-40 rounded-md border object-contain" />
        <Button type="button" variant="ghost" size="icon" disabled={loading} aria-label={t('移除图片')} onClick={() => setImage(undefined)}>
          <X size={15} />
        </Button>
      </div>}
      <div className="flex items-end gap-2 rounded-xl border bg-card p-2 focus-within:ring-1 focus-within:ring-ring">
        <textarea ref={composer} rows={3} maxLength={4000} value={input} onChange={event => setInput(event.target.value)}
          autoFocus aria-label={t('和{0}对话', { 0: t('小宇') })} placeholder={t('问小宇')}
          className="min-w-0 flex-1 resize-none bg-transparent px-1 py-1 text-sm outline-none"
          onKeyDown={event => {
            if (event.key !== 'Enter' || event.shiftKey || event.nativeEvent.isComposing) return;
            if (sendShortcut === 'enter' || event.ctrlKey || event.metaKey) { event.preventDefault(); send(); }
          }} />
        <Button type="submit" size="icon" disabled={!canSend} aria-label={t('发送消息')}><ArrowUp size={18} /></Button>
      </div>
    </form>
  </section>;
}
