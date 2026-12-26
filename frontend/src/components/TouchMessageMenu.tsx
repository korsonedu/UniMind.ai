import { useRef, useState, type ReactElement } from 'react';
import { ArrowUUpLeft, CursorText, Export, ThumbsDown, ThumbsUp, Trash } from '@phosphor-icons/react';
import { Trigger } from '@radix-ui/react-context-menu';
import { toast } from 'sonner';
import { t } from '@/i18n';
import { useAgentReply } from '@/pages/xiaoyu/visuals/agentReplyContext';
import { ContextMenu, ContextMenuContent, ContextMenuItem } from '@/components/ui/context-menu';
import { MessageSelection } from './MessageSelection';

interface Props {
  children: ReactElement;
  text?: string;
  messageId?: number;
  feedback?: boolean | null;
  onFeedback?: (value: boolean) => void;
}

export function TouchMessageMenu({ children, text, messageId, feedback, onFeedback }: Props) {
  const { quoteMessage, selection } = useAgentReply();
  const bubble = useRef<HTMLSpanElement>(null);
  const [selecting, setSelecting] = useState<HTMLSpanElement | false>(false);

  if (!text || selection?.ids) return children;
  const copy = async (value = text) => {
    if (!value) return;
    try {
      await navigator.clipboard.writeText(value);
      if (selecting) window.getSelection()?.removeAllRanges();
      toast.success(t('已复制'));
    } catch {
      toast.error(t('复制失败，请手动选中复制。'));
    }
  };
  return <>
    <ContextMenu>
      <Trigger asChild ref={bubble} disabled={!!selecting} data-selecting={!!selecting || undefined}
        style={{ WebkitTouchCallout: selecting ? 'default' : 'none' }}>{children}</Trigger>
      <ContextMenuContent className="um-message-menu" side="bottom" align="center" sideOffset={18}
        collisionPadding={12} onCloseAutoFocus={event => event.preventDefault()}>
        <ContextMenuItem onSelect={() => copy()}>
          <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" aria-hidden="true">
            <rect x="6" y="6" width="12" height="12" rx="2.5" />
            <path d="M3 14A2.5 2.5 0 0 1 2 12V4.5A2.5 2.5 0 0 1 4.5 2H12a2.5 2.5 0 0 1 2 1" />
          </svg>{t('复制')}
        </ContextMenuItem>
        {quoteMessage && <ContextMenuItem onSelect={() => {
          const excerpt = text.trim().replace(/\s+/g, ' ');
          requestAnimationFrame(() => quoteMessage(`> ${excerpt.length > 240 ? excerpt.slice(0, 240) + '…' : excerpt}\n\n`));
        }}><ArrowUUpLeft />{t('回复')}</ContextMenuItem>}
        <ContextMenuItem onSelect={() => setSelecting(bubble.current ?? false)}><CursorText />{t('选择')}</ContextMenuItem>
        {onFeedback && <>
          <ContextMenuItem onSelect={() => onFeedback(true)} data-selected={feedback === true}>
            <ThumbsUp weight={feedback === true ? 'fill' : 'regular'} />{t('喜欢')}
          </ContextMenuItem>
          <ContextMenuItem onSelect={() => onFeedback(false)} data-selected={feedback === false}>
            <ThumbsDown weight={feedback === false ? 'fill' : 'regular'} />{t('不喜欢')}
          </ContextMenuItem>
        </>}
        {messageId && selection && <>
          <ContextMenuItem onSelect={() => selection.start(messageId, true)}><Export />{t('分享')}</ContextMenuItem>
          <ContextMenuItem className="um-agent-menu-danger" onSelect={() => selection.start(messageId, false)}>
            <Trash />{t('删除')}
          </ContextMenuItem>
        </>}
      </ContextMenuContent>
    </ContextMenu>
    {selecting && <MessageSelection bubble={selecting} onClose={setSelecting} onCopy={copy} />}
  </>;
}
