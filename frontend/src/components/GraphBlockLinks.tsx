import { useContext, useEffect, useRef, useState, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
import { useQuery } from '@tanstack/react-query';
import { ArrowRight, ArrowUpRight, BookOpen, Cards, ChatCircleDots, Check, Circle, FileText, LinkSimple, NotePencil, Plus, PushPin, SlidersHorizontal, Stack, X } from '@phosphor-icons/react';
import { t } from '@/i18n';
import type { Message } from '@/hooks/useAgentConversation';
import { getBlockResources, resolvePublicAssetLink } from '@/lib/knowledgeBuilderApi';
import type { LearningBlock, KnowledgeTreeBuildDetail } from '@/types/knowledgeBuilder';
import type { VisualData } from '@/pages/xiaoyu/visuals';
import { useAuthStore } from '@/store/useAuthStore';
import type { ProjectSourceSummary } from '@/types/workbench';
import { NotesSidebarContext, WorkbenchSidebarContext } from './WorkspaceContext';
import { WorkbenchCitationContext } from './workbench/workbenchCitations';
import { Button } from './ui/button';
import { Textarea } from './ui/textarea';
import ChatBubble from './ChatBubble';
import { DshToolCard, type DshCard } from './DshToolCard';
import { InlineVisualCard } from './InlineVisualCard';
import { graphMessageNotes, sourceAnchor, sourcePin, type BlockLinks, type GraphAttachment, type GraphExcerpt } from './useGraphLinks';

const readerLink = 'inline-flex items-center gap-1 self-start text-sm text-primary hover:underline';

function answerCards(turn: Message[]) {
  const cards = turn.flatMap(({ metadata }) => Array.isArray(metadata?.dsh_cards) ? metadata.dsh_cards as DshCard[] : []);
  if (cards.length) return cards.map((card, i) => <DshToolCard key={i} card={card} />);
  const saved = turn.flatMap(({ metadata }) => metadata?.all_visuals ?? (metadata?.visual ? [metadata.visual] : []));
  const visuals = saved.length ? saved : turn.flatMap(({ toolStep }) =>
    toolStep?.status === 'succeeded' ? toolStep.visuals ?? (toolStep.visual ? [toolStep.visual] : []) : []);
  return visuals.map((visual, i) => <InlineVisualCard key={i} visual={visual as VisualData} />);
}

export function PassageTools({ onAsk, onPick }: {
  onAsk: (prompt: string) => void;
  onPick: (pin: GraphExcerpt, question: boolean) => void;
}) {
  const [selected, setSelected] = useState<{ pin: GraphExcerpt; x: number; y: number }>();
  useEffect(() => {
    const hide = () => setSelected(undefined);
    function show(event: Event) {
      if (event instanceof KeyboardEvent && event.key === 'Escape') return hide();
      const selection = window.getSelection();
      const chunk = selection?.anchorNode?.parentElement?.closest<HTMLElement>('[data-graph-chunk]');
      const text = selection?.toString().trim();
      if (!selection || !text || !chunk || !chunk.contains(selection.focusNode) || !chunk.contains(event.target as Node)) return hide();
      const rect = selection.getRangeAt(0).getBoundingClientRect();
      const panel = chunk.parentElement!.getBoundingClientRect();
      setSelected({ pin: sourcePin(chunk, text), x: Math.min(panel.right - 112, Math.max(panel.left + 112, rect.left + rect.width / 2)),
        y: rect.top > panel.top + 48 ? rect.top - 46 : rect.bottom + 6 });
    }
    const controller = new AbortController();
    const { signal } = controller;
    document.addEventListener('pointerup', show, { signal });
    document.addEventListener('keyup', show, { signal });
    document.addEventListener('pointerdown', hide, { signal });
    document.addEventListener('scroll', hide, { signal, capture: true });
    window.addEventListener('resize', hide, { signal });
    return () => controller.abort();
  }, []);
  if (!selected) return null;
  const { pin, x, y } = selected;
  return createPortal(<div role="toolbar" aria-label={t('原文摘录')}
    className="fixed z-50 flex -translate-x-1/2 items-center rounded-xl border bg-popover p-1 text-popover-foreground shadow-lg"
    style={{ left: x, top: y }} onPointerDown={e => { e.preventDefault(); e.stopPropagation(); }}
    onPointerUp={e => e.stopPropagation()} onClick={() => { window.getSelection()?.removeAllRanges(); setSelected(undefined); }}>
    <Button type="button" size="sm" variant="ghost" onClick={() => onAsk(t('请解释这段原文：「{0}」', { 0: pin.text }))}>{t('问小宇')}</Button>
    <Button type="button" size="sm" variant="ghost" onClick={() => onPick(pin, false)}>{t('摘录')}</Button>
    <Button type="button" size="sm" variant="ghost" onClick={() => onPick(pin, true)}>{t('疑问卡')}</Button>
  </div>, document.body);
}

export function GraphNotePicker({ sources, onPick, onClose, initialQuestion }: {
  initialQuestion?: string;
  sources: ProjectSourceSummary[];
  onPick: (item: GraphAttachment) => void;
  onClose: () => void;
}) {
  const sidebar = useContext(WorkbenchSidebarContext);
  const [question, setQuestion] = useState(initialQuestion);
  if (question !== undefined) return <>
    <strong><ChatCircleDots />{t('疑问卡')}</strong>
    <div className="grid gap-2 p-1">
      <Textarea autoFocus rows={3} className="resize-none" aria-label={t('疑问卡')} placeholder={t('哪里还没弄懂？')}
        value={question} onChange={event => setQuestion(event.target.value)} />
      <Button type="button" size="sm" className="justify-self-end" disabled={!question.trim()}
        onClick={() => onPick({ kind: 'question', title: question.trim() })}>{t('选择知识块')}<ArrowRight /></Button>
    </div>
  </>;
  return <>
    <strong><Stack />{t('添加旁注卡')}</strong>
    <button type="button" onClick={() => setQuestion('')}><ChatCircleDots />{t('疑问卡')}</button>
    {sources.map(source => <button key={source.id} type="button" title={source.title}
      onClick={() => onPick({ kind: 'source', id: source.id, title: source.title })}><FileText /><span>{source.title}</span></button>)}
    <button type="button" onClick={() => { onClose(); sidebar.open('project-sources'); }}><Plus />{t('添加资料')}</button>
  </>;
}

export function GraphBlockLinks({ tree, block, messages, pins, onUnpin, linked, sourceMoved, onUnlink, onLinkMore, linking,
  questionsOnly, questions, reviewIndex, onToggleQuestion, active, compact, onActivate, onSourceHover, onRead, onStudy, onOpenExcerpt }: BlockLinks & {
  onOpenExcerpt: (pin: GraphExcerpt) => void;
  onStudy: (source?: ProjectSourceSummary, question?: string) => void;
  tree: KnowledgeTreeBuildDetail;
  block: LearningBlock;
  messages: Message[];
  onRead: (title: string, content: ReactNode) => void;
}) {
  const buildId = tree.id;
  const userId = useAuthStore(state => state.user?.id);
  const notes = useContext(NotesSidebarContext);
  const citations = useContext(WorkbenchCitationContext);
  const [selected, setSelected] = useState(0);
  const previousQuestion = useRef(questions[0]);
  useEffect(() => {
    const added = questions[0] && questions[0] !== previousQuestion.current && !questions[0].understood;
    previousQuestion.current = questions[0];
    setSelected(added ? pins.length : 0);
  }, [pins[0], pins.length, questions[0]]);
  const count = questions.length + pins.length;
  const index = reviewIndex ?? (selected < count ? selected : 0);
  const pin = pins[index];
  const PinIcon = pin?.source ? FileText : pin?.noteId ? NotePencil : PushPin;
  const pinLabel = t(pin?.source ? '原文摘录' : pin?.noteId ? '我的笔记' : '对话摘录');
  const question = questions[index - pins.length];
  const nextNote = !questionsOnly && count > 1 && <button type="button" title={t('下一条旁注')} aria-label={t('下一条旁注')}
    onClick={() => setSelected((index + 1) % count)}>{index + 1} / {count}<ArrowRight /></button>;
  const prompt = question && t('关于「{block}」，我想问：{question}', { block: block.short_title, question: question.text });
  let asked = -1, answerIndex = -1;
  for (let i = prompt ? messages.length - 1 : -1; i >= 0; i--) {
    const message = messages[i];
    if (message.role === 'user') {
      if (message.content.trim() === prompt) { asked = i; break; }
      answerIndex = -1;
    } else if (answerIndex < 0 && !message.toolStep && !message.streaming && message.content.trim()) {
      answerIndex = i;
    }
  }
  const answer = asked >= 0 && messages[answerIndex];
  const [preview, setPreview] = useState<'top' | 'bottom'>();
  const previewTimer = useRef<number | undefined>(undefined);
  useEffect(() => () => window.clearTimeout(previewTimer.current), []);
  const [overSource, setOverSource] = useState(false);
  const { data } = useQuery({
    queryKey: ['knowledge-block-resources', userId, buildId, block.id],
    enabled: !questionsOnly && (active || !!preview || overSource),
    queryFn: () => getBlockResources(buildId, block.id, undefined, { includeCandidates: false }),
    staleTime: 60_000,
  });
  const reader = citations?.readerAnchor;
  const current = reader?.blockId === block.id && (!linked || reader.sourceId === linked.id)
    ? data?.source_alignments?.find(item => item.project_source_id === reader.sourceId &&
      (item.source_chunk_id ?? undefined) === reader.chunkId && item.excerpt_quote === reader.quote) : undefined;
  const source = current ?? (linked ? data?.source_alignments?.find(item => item.project_source_id === linked.id) : data?.source_alignments?.[0]);
  const projectSource = linked ?? citations?.projectSources?.find(item => item.id === source?.project_source_id && item.status === 'ready');
  useEffect(() => {
    const id = projectSource?.id ?? source?.project_source_id;
    if (!overSource || !id || linking) return;
    onSourceHover({ id, block: block.id });
    return () => onSourceHover();
  }, [overSource, projectSource?.id, source?.project_source_id, block.id, linking, onSourceHover]);
  const linkLabel = linking ? t('取消') : t('关联其他知识块');
  const resource = (data?.resources ?? block.resources)?.[0];
  const locate = linked && !source ? () => citations!.onSelect({ sourceId: linked.id })
    : source?.project_source_id && citations?.projectSources?.some(item => item.id === source.project_source_id)
    ? () => citations.onSelect(sourceAnchor(source)) : undefined;
  const url = source ? resolvePublicAssetLink(source.source_url || '', source.locator)
    : resource && resolvePublicAssetLink(resource.url, resource.locator);
  const { experiment, quiz, note, reply } = graphMessageNotes(messages);
  const title = linked?.title || (source ? source.source_title : resource?.title);
  const excerpt = source ? source.excerpt_quote || source.full_excerpt : linked ? linked.summary : resource?.excerpt;
  const locator = source ? source.locator : linked ? undefined : resource?.locator;
  const pinned = source && pins.some(({ source: origin }) => origin?.sourceId === source.project_source_id &&
    origin.chunkId === (source.source_chunk_id ?? undefined) && origin.quote?.trim() === excerpt?.trim());
  const sourceBody = <><span><FileText />{t('关联资料')}{locator && <small>{locator}</small>}</span>
    <strong>{title}</strong>{!pinned && excerpt && <p>{excerpt}</p>}</>;
  function detail(Icon: typeof Cards, label: string, text: string, visual?: VisualData) {
    return <button type="button" aria-controls="um-right-panel" onClick={() => onRead(label,
      visual ? <InlineVisualCard visual={visual} /> : <p className="whitespace-pre-wrap break-words">{text}</p>)}>
      <span><Icon />{label}{Icon !== PushPin && <ArrowUpRight />}</span><p>{text}</p>
    </button>;
  }
  const explanation = experiment ? detail(SlidersHorizontal, t('交互讲解'), String(experiment.payload.title || block.short_title), experiment)
    : reply && detail(BookOpen, t('小宇讲解'), reply);
  const hasSource = !sourceMoved && !!(title || block.has_source_alignment);
  const topOpen = (active || preview === 'top') && (!hasSource || !!title);
  const bottomOpen = (active && (!question?.understood || count > 1)) || preview === 'bottom';
  function marker(side: 'top' | 'bottom', Icon: typeof Cards, label: string) {
    return <button type="button" className="kb-related-marker" title={label}
      aria-label={t('查看旁注卡：{0}', { 0: block.short_title }) + ' · ' + label}
      onMouseEnter={() => {
        if (compact) previewTimer.current = window.setTimeout(() => setPreview(side), 180);
      }}
      onPointerDown={() => window.clearTimeout(previewTimer.current)}
      onMouseLeave={() => window.clearTimeout(previewTimer.current)}
      onClick={() => { onActivate(); setPreview(side); }}><Icon /></button>;
  }
  return <>
    <div className="kb-related-top" data-linked={!!linked || undefined} data-project-source={sourceMoved ? undefined : projectSource?.id}
      onMouseEnter={() => setOverSource(true)}
      onMouseLeave={() => { setPreview(undefined); setOverSource(false); }}>
      {questionsOnly ? null : sourceMoved ? explanation : !topOpen ? hasSource ? marker('top', FileText, t('关联资料')) : explanation && marker('top', BookOpen, t('小宇讲解')) : <>
      {projectSource && <button type="button" className="kb-unpin kb-link-more" aria-pressed={linking}
        aria-label={linkLabel} title={linkLabel} onClick={() => onLinkMore(projectSource)}><LinkSimple /></button>}
      {linked && <button className="kb-unpin" type="button" aria-label={t('取消关联')} title={t('取消关联')}
        onClick={onUnlink}><X /></button>}
      {title ? <button type="button" aria-controls="um-right-panel" onClick={locate ?? (() => onRead(title, <>
        {locator && <div className="um-wb-chunk-label">{locator}</div>}
        <p className="whitespace-pre-wrap break-words">{source?.full_excerpt || excerpt}</p>
        {url && <a className={readerLink} href={url} target="_blank" rel="noreferrer">{t('打开原文')}<ArrowUpRight size={14} /></a>}
      </>))}>{sourceBody}</button>
        : !hasSource && explanation}
      {linked && <button type="button" className="kb-study-source" onClick={() => onStudy(linked)}>
        {t('结合资料讲解并出题')}<ArrowRight size={14} />
      </button>}
      </>}
    </div>
    <div className="kb-related-bottom" data-pin-index={pin ? index : undefined}
      data-question-index={question ? index - pins.length : undefined} data-excerpt={!!pin?.source || undefined} data-note={!question && !!(pin || note) || undefined}
      onMouseLeave={() => setPreview(undefined)}>
      {!bottomOpen ? question ? marker('bottom', question.understood ? Check : ChatCircleDots, question.understood ? t('已弄懂') : t('疑问卡'))
        : pin ? marker('bottom', PinIcon, pinLabel) : note ? marker('bottom', NotePencil, t('我的笔记'))
        : quiz ? marker('bottom', Cards, t('练一练')) : hasSource && explanation && marker('bottom', BookOpen, t('小宇讲解'))
      : question ? <div className="kb-question">
        <span><ChatCircleDots />{t('疑问卡')}
          {nextNote}
        </span>
        <p title={question.text}>{question.text}</p>
        <div>
          {reviewIndex === undefined && <button type="button" onClick={() => {
            onToggleQuestion(question);
            setSelected(0);
            setPreview(undefined);
          }}>{question.understood ? <><Check />{t('重新打开')}</> : <><Circle />{t('我弄懂了')}</>}</button>}
          {answer ? <button type="button" onClick={() => onRead(question.text, <>
            <ChatBubble native generatedImages msg={answer} isUser={false} index={answerIndex}>
              {answerCards(messages.slice(asked + 1, answerIndex + 1))}
            </ChatBubble>
            <button className={readerLink} onClick={() => onStudy()}>{t('继续追问')}<ArrowUpRight /></button>
          </>)}>{t('查看解答')}<ArrowUpRight /></button>
            : <button type="button" onClick={() => asked >= 0 ? onStudy() : onStudy(linked, prompt)}>
              {asked >= 0 ? t('继续追问') : t('问小宇')}<ArrowUpRight />
            </button>}
        </div>
      </div> : pin ? <div className="kb-question">
        <span><PinIcon />{pinLabel}{nextNote}</span>
        <p>{pin.text}</p>
        <div>
          <button type="button" onClick={() => onUnpin(pin)}><X />{t('取消固定')}</button>
          <button type="button" onClick={() => pin.source ? citations?.onSelect({ ...pin.source, blockId: block.id })
            : pin.noteId ? notes.openNote(pin.noteId) : onRead(pinLabel, <>
            <p className="whitespace-pre-wrap break-words">{pin.text}</p>
            {pin.conversationId && <button className={readerLink} onClick={() => onOpenExcerpt(pin)}>
              {t('回到原对话')}<ArrowUpRight /></button>}
          </>)}>{t(pin.source ? '打开原文' : '查看全文')}<ArrowUpRight /></button>
        </div>
      </div>
        : note ? <button type="button" aria-controls="um-right-panel" onClick={() => notes.openNote(note.note_id)}>
          <span><NotePencil />{t('我的笔记')}<ArrowUpRight /></span><p>{note.excerpt}</p>
        </button>
        : quiz ? <button type="button" onClick={() => onStudy()}>
          <span><Cards />{t('练一练')}<ArrowUpRight /></span><p>{String(quiz.payload.title || block.short_title)}</p>
        </button>
        : hasSource && explanation}
    </div>
  </>;
}
