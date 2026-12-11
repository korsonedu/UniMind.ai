import { ProtectedImage } from '@/components/ProtectedImage';
import { t, useLocale } from '@/i18n';
import { NoteAttachments } from '@/pages/notes/NoteMentions';
import React, { useState, useCallback, useContext, useMemo } from 'react';
import { Sparkle, ThumbsUp, ThumbsDown } from '@phosphor-icons/react';
import type { Components } from 'react-markdown';
import { MarkdownContent } from '@/components/MarkdownContent';
import { GeneratedImageBlock } from '@/components/GeneratedChatImage';
import { generatedImageStream } from '@/components/generatedImageStream';
import { cn } from '@/lib/utils';
import api from '@/lib/api';
import { NoteSources } from '@/pages/notes/NoteSources';
import { useSystemStore } from '@/store/useSystemStore';
import type { WorkbenchCitation } from '@/types/workbench';
import { CitationPill, type AssetCitation } from './workbench/CitationPill';
import { WorkbenchCitationContext, stripStreamingCitations, workbenchCitationMarkdown } from './workbench/workbenchCitations';

const noCitations: WorkbenchCitation[] = [];
const noAssetCitations: AssetCitation[] = [];

function StreamingText({ content }: { content: string }) {
  const reduceMotion = useSystemStore(state => state.reduceMotion);
  const root = React.useRef<HTMLParagraphElement>(null);
  const previous = React.useRef('');
  React.useLayoutEffect(() => {
    const start = content.startsWith(previous.current) ? Array.from(previous.current).length : 0;
    previous.current = content;
    if (reduceMotion || window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
    const children = Array.from(root.current?.children ?? []);
    const animations = children.slice(Math.max(start, children.length - 4)).map((child, index) =>
      child.animate([{ opacity: .8, filter: 'blur(1px)' }, { opacity: 1, filter: 'blur(0)' }], {
        duration: 100, delay: index * 10, easing: 'ease-out', fill: 'backwards',
      }));
    return () => animations.forEach(animation => animation.cancel());
  }, [content, reduceMotion]);
  return <p ref={root} className="um-streaming-text" aria-live="polite">{Array.from(content).map((char, index) => char === '\n' ? <br key={index} /> : <span key={index}>{char}</span>)}</p>;
}

export interface ChatBubbleMessage {
  role: 'user' | 'assistant';
  content: string;
  id?: number;
  feedback?: boolean | null;
  metadata?: Record<string, unknown>;
}

interface ChatBubbleProps {
  native?: boolean;
  msg: ChatBubbleMessage;
  isUser: boolean;
  isThinking?: boolean;
  index: number;
  botGradient?: string;
  botAvatar?: string;
  /** Hide avatar and use tighter spacing */
  compact?: boolean;
  streaming?: boolean;
  generatedImages?: boolean;
  markdownComponents?: Components;
}

const ChatBubble: React.FC<ChatBubbleProps> = React.memo(({
  msg,
  isUser,
  isThinking = false,
  index,
  botGradient = 'from-violet-500 to-indigo-500',
  botAvatar,
  compact = false,
  streaming = false,
  generatedImages = false,
  native = false,
  markdownComponents,
}) => {
  useLocale();
  const [feedback, setFeedback] = useState<boolean | null | undefined>(msg.feedback);
  const [feedbackSource, setFeedbackSource] = useState({ id: msg.id, feedback: msg.feedback });
  if (feedbackSource.id !== msg.id || feedbackSource.feedback !== msg.feedback) {
    setFeedbackSource({ id: msg.id, feedback: msg.feedback });
    setFeedback(msg.feedback);
  }
  const [hover, setHover] = useState(false);

  const handleFeedback = useCallback(async (value: boolean) => {
    if (!msg.id) return;
    const prev = feedback;
    // 再次点击取消反馈
    const newValue = feedback === value ? null : value;
    setFeedback(newValue);
    try {
      await api.post('/ai/feedback/', { message_id: msg.id, feedback: newValue });
    } catch {
      setFeedback(prev); // 失败回滚
    }
  }, [msg.id, feedback]);

  const workbenchContext = useContext(WorkbenchCitationContext);
  const workbench = isUser || isThinking ? null : workbenchContext;
  const citations = Array.isArray(msg.metadata?.workbench_citations) ? msg.metadata.workbench_citations as WorkbenchCitation[] : noCitations;
  const assets = Array.isArray(msg.metadata?.asset_citations) ? msg.metadata.asset_citations as AssetCitation[] : noAssetCitations;
  const citedMarkdown = useMemo(() => !isUser && !isThinking && !streaming
    ? workbenchCitationMarkdown(citations, workbench,
      generatedImages ? { pre: GeneratedImageBlock, ...markdownComponents } : markdownComponents, assets)
    : undefined, [isUser, isThinking, workbench, citations, assets, streaming, generatedImages, markdownComponents]);
  const imageStream = generatedImages && streaming && !isUser ? generatedImageStream(msg.content) : null;

  const showFeedback = !isUser && !isThinking && msg.content && msg.id;

  return (
    <div
      className={cn("flex w-full group", native && 'um-native-chat-bubble', compact ? "gap-0" : "gap-2", isUser ? "flex-row-reverse" : "flex-row")}
      style={{ animationDelay: `${Math.min(index * 40, 200)}ms` }}
      onMouseEnter={() => setHover(true)}
      onMouseLeave={() => setHover(false)}
    >
      {!isUser && !compact && !native && (
        <div className={cn("h-6 w-6 rounded-full overflow-hidden shrink-0 mt-0.5", botAvatar ? "" : `bg-gradient-to-br ${botGradient} flex items-center justify-center`)}>
          {botAvatar ? (
            <ProtectedImage src={botAvatar} alt="" className="w-full h-full object-cover" />
          ) : (
            <Sparkle className="h-3 w-3 text-white" />
          )}
        </div>
      )}
      <div className={cn("flex flex-col max-w-[85%]", isUser ? "items-end" : "items-start")}>
        <div data-native-message={native ? (isUser ? 'user' : 'assistant') : undefined} className={cn(
          "w-fit um-motion-surface animate-in fade-in duration-[180ms] ease-out",
          compact
            ? "px-3 py-1.5 text-[13px] leading-[1.65]"
            : "px-3.5 py-2 text-[14px] leading-[1.7]",
          isUser
            ? "bg-foreground text-background font-normal rounded-[18px]"
            : "bg-muted text-foreground rounded-2xl rounded-tl-sm"
        )}>
          {isThinking ? (
            <div className="flex items-center gap-1 py-0.5">
              <span className="inline-block w-1 h-1 rounded-full bg-foreground/40 animate-bounce" style={{ animationDelay: '0ms' }} />
              <span className="inline-block w-1 h-1 rounded-full bg-foreground/40 animate-bounce" style={{ animationDelay: '150ms' }} />
              <span className="inline-block w-1 h-1 rounded-full bg-foreground/40 animate-bounce" style={{ animationDelay: '300ms' }} />
            </div>
          ) : (
            <div className={cn(
              "prose prose-sm max-w-full text-left overflow-x-auto",
              "prose-p:my-2 prose-p:leading-[1.7] prose-li:my-1",
              isUser ? "prose-p:my-0 prose-p:leading-[1.6] prose-p:text-background prose-strong:text-background prose-li:text-background" : "dark:prose-invert prose-p:text-foreground prose-strong:text-foreground prose-li:text-foreground",
              "prose-headings:font-semibold prose-headings:tracking-tight prose-strong:font-semibold",
              "prose-table:text-[13px] prose-table:border-collapse prose-table:my-3 prose-table:min-w-[200px]",
              "prose-th:px-2.5 prose-th:py-1.5 prose-th:text-left prose-th:font-semibold prose-th:bg-primary/5 prose-th:border prose-th:border-border prose-th:whitespace-nowrap",
              "prose-td:px-2.5 prose-td:py-1.5 prose-td:border prose-td:border-border",
              "prose-thead:border-b-2 prose-thead:border-primary/20",
              "prose-code:before:content-none prose-code:after:content-none prose-code:text-[12.5px] prose-code:font-normal prose-code:bg-muted prose-code:px-1.5 prose-code:py-0.5 prose-code:rounded-[5px]",
              "prose-pre:bg-muted prose-pre:border prose-pre:border-border prose-pre:rounded-[10px]",
              // KaTeX display math spacing
              "prose-[.katex-display]:my-2 prose-[.katex-display]:overflow-x-auto",
            )}>
              {streaming ? (
                <>
                  <StreamingText content={isUser ? msg.content : stripStreamingCitations(imageStream?.text ?? msg.content)} />
                  {imageStream?.pending && <p role="status">{t('正在生成图片…')}</p>}
                </>
              ) : <MarkdownContent content={msg.content} components={markdownComponents} {...citedMarkdown} />}
            </div>
          )}
        </div>

        {isUser && <NoteAttachments attachments={msg.metadata?.note_attachments} />}
      {!isUser && !isThinking && <NoteSources sources={msg.metadata?.note_sources} content={msg.content} />}
        {workbench && citations.length > 0 && <details className="um-wb-citations">
          <summary>{t('引用来源 ({0})', { 0: citations.length })}</summary>
          <div>{citations.map(citation => <CitationPill key={citation.cite_key} citation={citation} {...workbench} />)}</div>
        </details>}

        {/* Feedback row — 始终占位，hover 时显示，避免 layout shift */}
        <div className={cn(
          "flex items-center gap-0.5 mt-0.5 h-5 transition-opacity duration-150",
          showFeedback && hover ? "opacity-100" : "opacity-0 pointer-events-none",
          native && showFeedback && 'um-agent-feedback',
        )}>
          <button
            onClick={() => handleFeedback(true)}
            className={cn(
              "p-0.5 rounded transition-colors",
              feedback === true
                ? "text-green-500"
                : "text-muted-foreground/30 hover:text-green-500/70",
            )}
            title={t('有帮助')}
            aria-label={t('有帮助')}
            aria-pressed={feedback === true}
          >
            <ThumbsUp className="h-3 w-3" weight={feedback === true ? "fill" : "regular"} />
          </button>
          <button
            onClick={() => handleFeedback(false)}
            className={cn(
              "p-0.5 rounded transition-colors",
              feedback === false
                ? "text-red-400"
                : "text-muted-foreground/30 hover:text-red-400/70",
            )}
            title={t('不满意')}
            aria-label={t('不满意')}
            aria-pressed={feedback === false}
          >
            <ThumbsDown className="h-3 w-3" weight={feedback === false ? "fill" : "regular"} />
          </button>
        </div>
      </div>
    </div>
  );
});

export default ChatBubble;
