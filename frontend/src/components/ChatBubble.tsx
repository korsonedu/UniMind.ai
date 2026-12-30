import type { TeachingMarker } from '@/hooks/useAgentConversation';
import { LessonRail } from './LessonRail';
import { visibleExposure } from '@/lib/learningExposure';
import { ProtectedImage } from '@/components/ProtectedImage';
import { t, useLocale } from '@/i18n';
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from './ui/dropdown-menu';
import { notesApi } from '@/lib/notes';
import { SentMaterials, type Origin } from './ChatMaterials';
import { NoteAttachments } from '@/pages/notes/NoteMentions';
import { ProjectSourceChip, type ProjectAttachment } from './workbench/ProjectSourceChip';
import React, { useState, useCallback, useContext, useId, useMemo } from 'react';
import { Star, CaretDown, CheckCircle, Circle, Copy, DotsThree, ArrowUUpLeft, PencilSimple, DotsSixVertical, Sparkle, ThumbsUp, ThumbsDown } from '@phosphor-icons/react';
import { CopyButton } from '@/components/ui/copy-button';
import { useAgentReply } from '@/pages/xiaoyu/visuals/agentReplyContext';
import { TouchMessageMenu } from './TouchMessageMenu';
import type { Components } from 'react-markdown';
import { MarkdownContent } from '@/components/MarkdownContent';
import { DarkroomImagePending, GeneratedImageBlock } from '@/components/GeneratedChatImage';
import { generatedImageStream } from '@/components/generatedImageStream';
import { cn } from '@/lib/utils';
import { readIsMobile } from '@/lib/useIsMobile';
import api from '@/lib/api';
import { toast } from 'sonner';
import { NoteSources } from '@/pages/notes/NoteSources';
import { useSystemStore } from '@/store/useSystemStore';
import type { SourcePassage, WorkbenchCitation } from '@/types/workbench';
import { CitationHighlightProvider, CitationPill, type AssetCitation } from './workbench/CitationPill';
import { WorkbenchCitationContext, stripStreamingCitations, workbenchCitationMarkdown } from './workbench/workbenchCitations';

const noCitations: WorkbenchCitation[] = [];
const noAssetCitations: AssetCitation[] = [];
const MAX_VISIBLE_SOURCE_CHIPS = 6;
const SOURCE_CHIP_TONES = [
  'bg-blue-500/15 text-blue-700 dark:text-blue-300 border-blue-500/30',
  'bg-emerald-500/15 text-emerald-700 dark:text-emerald-300 border-emerald-500/30',
  'bg-amber-500/15 text-amber-700 dark:text-amber-300 border-amber-500/30',
  'bg-violet-500/15 text-violet-700 dark:text-violet-300 border-violet-500/30',
  'bg-rose-500/15 text-rose-700 dark:text-rose-300 border-rose-500/30',
  'bg-cyan-500/15 text-cyan-700 dark:text-cyan-300 border-cyan-500/30',
] as const;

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
  _id?: string;
  presenting?: boolean;
  timestamp?: string;
  feedback?: boolean | null;
  metadata?: Record<string, unknown> & { lesson_step?: number | null };
}

interface ChatBubbleProps {
  children?: React.ReactNode;
  native?: boolean;
  graphDrag?: boolean;
  teachingRequest?: boolean;
  msg: ChatBubbleMessage;
  onFeedbackSaved?: (messageId: number, feedback: boolean | null) => void;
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

const ChatBubble: React.FC<ChatBubbleProps> = React.memo(({
  children,
  msg,
  onFeedbackSaved,
  isUser,
  isThinking = false,
  index,
  botGradient = 'from-violet-500 to-indigo-500',
  botAvatar,
  compact = false,
  streaming = false,
  generatedImages = false,
  native = false,
  graphDrag = false,
  teachingRequest,
  markdownComponents,
}) => {
  useLocale();
  const [feedback, setFeedback] = useState<boolean | null | undefined>(msg.feedback);
  const [feedbackSource, setFeedbackSource] = useState({ id: msg.id, feedback: msg.feedback });
  if (feedbackSource.id !== msg.id || feedbackSource.feedback !== msg.feedback) {
    setFeedbackSource({ id: msg.id, feedback: msg.feedback });
    setFeedback(msg.feedback);
  }
  const [hoveredCitationKey, setHoveredCitationKey] = useState<string | null>(null);
  const [citationsOpen, setCitationsOpen] = useState(false);
  const citationsPanelId = useId();
  const ulpId = !isUser && !streaming && msg.metadata?.ulp && msg.content ? msg.id : undefined;
  const savingFeedback = React.useRef(false);
  const handleFeedback = useCallback(async (value: boolean) => {
    if (!msg.id || savingFeedback.current) return;
    savingFeedback.current = true;
    const prev = feedback;
    // 再次点击取消反馈
    const newValue = feedback === value ? null : value;
    setFeedback(newValue);
    try {
      await api.post('/ai/feedback/', { message_id: msg.id, feedback: newValue });
      onFeedbackSaved?.(msg.id, newValue);
    } catch {
      setFeedback(prev);
      toast.error(t('反馈失败，请重试'));
    } finally {
      savingFeedback.current = false;
    }
  }, [msg.id, feedback, onFeedbackSaved]);

  const workbenchContext = useContext(WorkbenchCitationContext);
  const workbench = isUser || isThinking ? null : workbenchContext;
  const lesson = !isUser ? msg.metadata?.ulp as TeachingMarker | undefined : undefined;
  const source = lesson?.source;
  const textbook = source && workbench?.projectSources?.find(row => row.id === source.sourceId &&
    row.status === 'ready' && row.is_selected && Date.parse(row.updated_at) === Date.parse(source.updated));
  const citations = Array.isArray(msg.metadata?.workbench_citations) ? msg.metadata.workbench_citations as WorkbenchCitation[] : noCitations;
  const assets = Array.isArray(msg.metadata?.asset_citations) ? msg.metadata.asset_citations as AssetCitation[] : noAssetCitations;
  const citedMarkdown = useMemo(() => !isUser && !isThinking && !streaming
    ? workbenchCitationMarkdown(citations, workbench,
      generatedImages ? { pre: GeneratedImageBlock, ...markdownComponents } : markdownComponents, assets)
    : undefined, [isUser, isThinking, workbench, citations, assets, streaming, generatedImages, markdownComponents]);
  const imageStream = generatedImages && streaming && !isUser ? generatedImageStream(msg.content) : null;

  const streamText = streaming && !isUser ? stripStreamingCitations(imageStream?.text ?? msg.content) : msg.content;
  const mobileReply = streaming && native && !isUser && readIsMobile();
  const passage = (msg.metadata?.chat_materials as { passage?: SourcePassage })?.passage;
  const original = passage && workbenchContext?.projectSources?.find(row => row.id === passage.sourceId &&
    row.updated_at === passage.updated && row.status === 'ready');
  const attachments = msg.metadata?.workbench_attachments as ProjectAttachment[] | undefined;
  const showCopy = !isThinking && !streaming && !!msg.content.trim();
  const touch = window.matchMedia('(any-pointer: coarse)').matches;
  const { selection, quoteMessage, revise, locate, markImportant, conversationId, projectId: chatProject } = useAgentReply();
  const origin = (msg.metadata?.chat_materials as { origin?: Origin })?.origin;
  const savingNote = React.useRef(false);
  const saveExcerpt = async () => {
    if (savingNote.current || !conversationId || !msg.id) return;
    savingNote.current = true;
    try { await saveChatExcerpts(conversationId, chatProject, [msg]); }
    finally { savingNote.current = false; }
  };
  const selectable = showCopy && msg.id && selection?.ids ? msg.id : undefined;
  const checked = selectable && selection?.ids?.includes(selectable);
  const copyText = showCopy && !isUser ? stripStreamingCitations(msg.content) : msg.content;
  const showFeedback = showCopy && !isUser && !!msg.id;
  const sentAt = msg.timestamp ? new Date(msg.timestamp) : null;
  const messageTime = showCopy && sentAt && Number.isFinite(sentAt.getTime()) && (
    <time dateTime={msg.timestamp} className="mr-1.5 text-[13px] text-[var(--um-color-text-muted)] tabular-nums opacity-80">{sentAt.toTimeString().slice(0, 5)}</time>
  );
  const file = msg.metadata?.project_file_receipt as { project_id?: number; folder_id?: string; path?: string } | undefined;
  const filePath = !isUser && !isThinking && !streaming && typeof file?.path === 'string' ? file.path : '';
  const bridge = window.unimindDesktop?.projectFiles;
  const projectId = file?.project_id;
  const teaching = msg.metadata?.ulr_teaching as { presentation?: string; action?: string } | undefined;
  const surface = !isUser && teaching?.presentation === 'unknown'
    ? teaching.action === 'offer_recheck' ? (children ? 'recheck_card' : undefined) : msg.content ? 'hint_reply' : undefined
    : undefined;
  const folderId = file?.folder_id;
  const openFile = bridge && typeof projectId === 'number' && typeof folderId === 'string' && filePath
    ? () => void bridge({ projectId, folderId, action: 'open', path: filePath })
        .catch(() => toast.error(t('无法打开本地文件。')))
    : undefined;

  return (
    <div
      ref={visibleExposure(msg.id, surface === 'hint_reply' ? surface : undefined)}
      data-reply-cards={children ? '' : undefined}
      className={cn("um-chat-bubble flex w-full group", selectable && "relative pl-10 min-h-11", native && 'um-native-chat-bubble', compact ? "gap-0" : "gap-2", isUser ? "flex-row-reverse" : "flex-row")}
      style={{ animationDelay: `${Math.min(index * 40, 200)}ms` }}
    >
      {selectable && <button type="button" role="checkbox" aria-checked={!!checked} aria-label={copyText.slice(0, 50)}
        className="absolute inset-y-0 left-0 z-10 flex w-11 items-center pl-1 rounded-xl"
        onClick={() => selection?.toggle(selectable)}>
        {checked ? <CheckCircle size={24} weight="fill" className="text-primary" /> : <Circle size={24} className="text-muted-foreground" />}
      </button>}
      {!isUser && !compact && !native && (
        <div className={cn("h-6 w-6 rounded-full overflow-hidden shrink-0 mt-0.5", botAvatar ? "" : `bg-gradient-to-br ${botGradient} flex items-center justify-center`)}>
          {botAvatar ? (
            <ProtectedImage src={botAvatar} alt="" className="w-full h-full object-cover" />
          ) : (
            <Sparkle className="h-3 w-3 text-white" />
          )}
        </div>
      )}
      <CitationHighlightProvider hoveredKey={hoveredCitationKey} onHoverChange={setHoveredCitationKey}>
        <div className={cn("flex flex-col max-w-[85%]", isUser ? "items-end" : "items-start")}>
          {origin && locate && <button className="mb-1 text-xs text-muted-foreground hover:underline"
            onClick={() => locate(origin.message, msg.metadata?.origin_conversation as string | undefined, origin.excerpt)}>
            {t(origin.action === 'edit' ? '查看原问题' : origin.action === 'branch' ? '返回原句' : origin.action === 'reply' ? '查看讨论依据' : '查看原讲解')}
          </button>}
          <TouchMessageMenu text={touch && showCopy ? copyText : undefined} messageId={msg.id}
            feedback={feedback} onFeedback={showFeedback ? handleFeedback : undefined}>
          <div onClickCapture={selectable ? event => {
            event.preventDefault();
            event.stopPropagation();
            selection?.toggle(selectable);
          } : undefined} data-message-key={native && !streaming ? msg.id ?? msg._id ?? index : undefined}
            data-native-message={native ? (isUser ? 'user' : 'assistant') : undefined} className={cn(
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
              <div ref={visibleExposure(ulpId, 'ulp_reply')} className={cn(
                "prose prose-sm max-w-full text-left overflow-x-auto",
                "prose-p:my-2 prose-p:leading-[1.7] prose-li:my-1",
                !!msg.metadata?.ulp && "um-ulp-reply [&_p]:whitespace-pre-wrap",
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
                    {mobileReply ? (
                      <div className="um-streaming-text" aria-live="polite">
                        {streamText.split(/\n{2,}/).map((paragraph, i) => <p key={i}>{paragraph}</p>)}
                      </div>
                    ) : <StreamingText content={streamText} />}
                    {imageStream?.pending && <DarkroomImagePending />}
                  </>
                ) : msg.id && !isUser && (lesson || (msg.metadata?.dsh_cards as { type: string }[] | undefined)?.some(card => card.type === 'storyboard'))
                  ? <LessonRail message={msg.id} presenting={msg.presenting} saved={msg.metadata?.lesson_step}>
                    <MarkdownContent content={msg.content} components={markdownComponents} {...citedMarkdown} />
                  </LessonRail>
                  : <MarkdownContent content={msg.content} components={isUser && markdownComponents?.strong ? { ...markdownComponents, strong: undefined } : markdownComponents} {...citedMarkdown} />}
              </div>
            )}
          </div>
          </TouchMessageMenu>

          {filePath && (
            <div className="mt-1 flex flex-wrap items-center gap-2 break-all text-xs text-muted-foreground">
              <span>{filePath}</span>
              {openFile && <button type="button" className="um-agent-button underline" onClick={openFile}>{t('打开文件')}</button>}
            </div>
          )}
          {isUser && !!attachments?.length && <div className="mt-1.5 flex max-w-full flex-wrap justify-end gap-1.5">
            {attachments.map(source => <ProjectSourceChip key={source.id} source={source} />)}
          </div>}
          {isUser && passage && (original && workbenchContext
            ? <button className="block max-w-full truncate text-xs text-primary underline" onClick={() => workbenchContext.onSelect(passage)}>
              {t('回到原文')} · {passage.quote || original.title}</button>
            : workbenchContext?.projectSources && <small>{t('原资料已变化或不可用')}</small>)}
          {isUser && <SentMaterials metadata={msg.metadata} />}
          {isUser && <NoteAttachments attachments={msg.metadata?.note_attachments} />}
          {!isUser && !isThinking && <NoteSources sources={msg.metadata?.note_sources} content={msg.content} />}
          {source && workbench && (textbook ? <button className="my-1 max-w-full truncate text-xs text-primary hover:underline"
            onClick={() => workbench.onSelect({ sourceId: source.sourceId, chunkId: source.chunkId, span: source.span, blockId: lesson.block })}>
            {t('查看原文')} · {textbook.title} {source.locator}</button>
            : workbench.projectSources && <small className="text-muted-foreground">{t('原资料已变化或不可用')}</small>)}
          {workbench && citations.length > 0 && (
            <div className="um-wb-citations w-full">
              <div className="inline-flex max-w-full flex-wrap items-center gap-2 rounded-full border border-border/70 bg-secondary/45 px-2.5 py-1 transition-colors hover:border-border">
                <div className="flex items-center -space-x-1.5" role="group" aria-label={t('引用来源')}>
                  {citations.slice(0, MAX_VISIBLE_SOURCE_CHIPS).map((citation, chipIdx) => {
                    const isHighlighted = hoveredCitationKey === citation.cite_key;
                    const tone = SOURCE_CHIP_TONES[Math.abs((citation.index ?? chipIdx + 1) - 1) % SOURCE_CHIP_TONES.length];
                    return (
                      <button
                        key={citation.cite_key}
                        type="button"
                        className={cn(
                          'um-source-chip relative inline-flex h-5 w-5 items-center justify-center rounded-full border text-[10px] font-semibold ring-2 ring-background transition-[transform,box-shadow] duration-150',
                          tone,
                        )}
                        data-highlighted={isHighlighted ? 'true' : 'false'}
                        title={`${citation.source_title}${citation.locator_label ? ` · ${citation.locator_label}` : ''}`}
                        aria-label={`${citation.index}. ${citation.source_title}`}
                        onMouseEnter={() => setHoveredCitationKey(citation.cite_key)}
                        onMouseLeave={() => setHoveredCitationKey(prev => (prev === citation.cite_key ? null : prev))}
                        onFocus={() => setHoveredCitationKey(citation.cite_key)}
                        onBlur={() => setHoveredCitationKey(prev => (prev === citation.cite_key ? null : prev))}
                        onClick={() => setCitationsOpen(open => !open)}
                      >
                        {citation.index}
                      </button>
                    );
                  })}
                  {citations.length > MAX_VISIBLE_SOURCE_CHIPS && (
                    <span className="relative inline-flex h-5 min-w-5 items-center justify-center rounded-full border border-border bg-muted px-1 text-[10px] font-medium text-muted-foreground ring-2 ring-background">
                      +{citations.length - MAX_VISIBLE_SOURCE_CHIPS}
                    </span>
                  )}
                </div>
                <button
                  type="button"
                  className="inline-flex items-center gap-1 text-xs font-medium text-muted-foreground transition-colors hover:text-foreground"
                  aria-expanded={citationsOpen}
                  aria-controls={citationsPanelId}
                  onClick={() => setCitationsOpen(open => !open)}
                >
                  <span>{t('引用来源 ({0})', { 0: citations.length })}</span>
                  <CaretDown
                    size={12}
                    weight="bold"
                    aria-hidden="true"
                    className={cn('transition-transform duration-200', citationsOpen && 'rotate-180')}
                  />
                </button>
              </div>
              <section
                id={citationsPanelId}
                className="um-grid-collapse w-full"
                data-open={citationsOpen ? 'true' : 'false'}
                aria-hidden={!citationsOpen}
                inert={!citationsOpen || undefined}
              >
                <div>
                  <div className="flex flex-wrap gap-1.5 pt-2">
                    {citations.map(citation => <CitationPill key={citation.cite_key} citation={citation} {...workbench} />)}
                  </div>
                </div>
              </section>
            </div>
          )}

          {surface === 'recheck_card'
            ? <div ref={visibleExposure(msg.id, surface)}>{children}</div>
            : children}

          {/* Feedback row — 始终占位，hover 时显示，避免 layout shift */}
          {touch && messageTime}
          {showCopy && (!touch || (revise && !selection?.ids)) && <div className={cn(
            "um-agent-feedback flex items-center gap-0.5 mt-0.5 h-7 text-muted-foreground transition-opacity duration-150",
            isUser && "pr-1",
          )}>
            {!touch && <>{messageTime}
            {!isUser && graphDrag && <span className="kb-reply-grip" title={t('拖到画布')}><DotsSixVertical size={16} /></span>}
            <CopyButton text={copyText} iconLabel={isUser ? t('复制') : t('复制回答')}
              label={<Copy aria-hidden="true" />} className="size-7 p-0 [&_svg]:size-4"
              failureMessage={t('复制失败，请手动选中复制。')} />
            <button
              hidden={!showFeedback}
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
              <ThumbsUp className="size-4" weight={feedback === true ? "fill" : "regular"} />
            </button>
            <button
              hidden={!showFeedback}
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
              <ThumbsDown className="size-4" weight={feedback === false ? "fill" : "regular"} />
            </button></>}
            {markImportant && msg.id && !selectable && <button aria-label={msg.metadata?.important ? t('取消重要标记') : t('标为重要')}
              aria-pressed={!!msg.metadata?.important} onClick={() => markImportant(msg.id!, !msg.metadata?.important)}>
              <Star size={16} weight={msg.metadata?.important ? 'fill' : 'regular'} /></button>}
            {revise && msg.id && !selectable && (isUser ?
              <button aria-label={t('编辑问题')} onClick={() => revise(msg.id!, 'edit', msg.content)}><PencilSimple size={16} /></button>
              : <DropdownMenu>
                <DropdownMenuTrigger asChild><button aria-label={t('更多操作')}><DotsThree size={20} /></button></DropdownMenuTrigger>
                <DropdownMenuContent align="start">
                  <DropdownMenuItem onSelect={saveExcerpt}>{t('添加到笔记')}</DropdownMenuItem>
                  {selection && <DropdownMenuItem onSelect={() => selection.start(msg.id!, false, true)}>{t('整理多轮讨论')}</DropdownMenuItem>}
                  {!!msg.metadata?.ulp || teaching || teachingRequest
                    ? <DropdownMenuItem onSelect={() => revise(msg.id!, 'explain', msg.content)}>{t('换一种讲法')}</DropdownMenuItem>
                    : <DropdownMenuItem onSelect={() => revise(msg.id!, 'regenerate', msg.content)}>{t('重新生成')}</DropdownMenuItem>}
                </DropdownMenuContent>
              </DropdownMenu>)}
          </div>}
        </div>
      </CitationHighlightProvider>
      {showCopy && !selectable && !!quoteMessage && <button type="button" aria-label={t('回复')}
        className="um-agent-feedback mt-1 flex size-8 shrink-0 items-center justify-center rounded-full text-muted-foreground hover:bg-muted"
        onClick={() => quoteMessage('> ' + copyText.slice(0, 240).replaceAll('\n', '\n> ') + '\n\n', msg.id)}>
        <ArrowUUpLeft size={16} />
      </button>}
    </div>
  );
});

export default ChatBubble;
