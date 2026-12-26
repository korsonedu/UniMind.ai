import { QueuedMessages } from '@/components/QueuedMessages';
import { ProtectedImage } from '@/components/ProtectedImage';
import { t, useLocale } from '@/i18n';
import { memo, useContext, useEffect, useRef, useState, type RefObject } from 'react';
import { ArrowUp, ArrowCounterClockwise, ArrowsOut, ArrowsIn, Clock, NotePencil, Sparkle, ClockCounterClockwise, X } from '@phosphor-icons/react';
import { Link, useSearchParams } from 'react-router-dom';
import { useSystemStore } from '@/store/useSystemStore';
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from '@/components/ui/dropdown-menu';
import api from '@/lib/api';
import { notesApi } from '@/lib/notes';
import { normalizeApiError } from '@/lib/apiError';
import { useAuthStore } from '@/store/useAuthStore';
import type { ExperiencePreferences } from '@/store/useSystemStore';
import { useAgentConversation, type Bot, type Message } from '@/hooks/useAgentConversation';
import { CourseSidebarContext } from '@/components/WorkspaceContext';
import { useMessageSelection } from '@/components/useMessageSelection';
import { AgentReplyContext } from '@/pages/xiaoyu/visuals/agentReplyContext';
import { InlineVisualCard } from '@/components/InlineVisualCard';
import { ToolStepMessage } from '@/components/AgentStepCard';
import ChatBubble from '@/components/ChatBubble';
import type { VisualData } from '@/pages/xiaoyu/visuals';
import { restoreVisualSteps } from '@/lib/visualHistory';
import { formatDuration } from '@/lib/utils';
import { toast } from 'sonner';
import { courseCitationComponents } from './courseCitations';
import { captureCourseFrame, CourseFrameBuffer, type CourseVisual } from '@/lib/courseVisual';

interface DraftSnapshot { position: number; visual?: CourseVisual; error?: string; textOnly?: boolean }

interface CourseAnchor {
  course_id: number;
  video_seconds: number;
  start_seconds?: number;
  end_seconds?: number;
  visual?: CourseVisual;
}

interface CourseChatPanelProps {
  courseId: number;
  videoRef: RefObject<HTMLVideoElement | null>;
  onSeek: (seconds: number) => void;
  mode: ExperiencePreferences['courseAssistantMode'];
  visible: boolean;
  onModeChange?: (mode: ExperiencePreferences['courseAssistantMode']) => void;
  onExpandSidebar?: () => void;
}

export const CourseChatPanel = memo(function CourseChatPanel(props: CourseChatPanelProps) {
  const userId = useAuthStore(state => state.user?.id);
  const [params] = useSearchParams();
  // Project navigation carries the main chat ID, not a course conversation.
  const linkedConversation = params.has('project') ? undefined : params.get('conversation') || undefined;
  return <CourseChatSession key={`${props.courseId}:${userId}:${linkedConversation || ''}`} {...props} linkedConversation={linkedConversation} />;
});

function CourseChatSession({ courseId, videoRef, onSeek, mode, visible, onModeChange, onExpandSidebar, linkedConversation }: CourseChatPanelProps & { linkedConversation?: string }) {
  useLocale();
  const userId = useAuthStore(state => state.user?.id);
  const sentSnapshot = useRef<DraftSnapshot>({ position: 0 });
  const draftRef = useRef<DraftSnapshot | null>(null);
  const draftTextRef = useRef('');
  const buffer = useRef(new CourseFrameBuffer());
  const [draft, setDraft] = useState<DraftSnapshot | null>(null);
  const sendShortcut = useSystemStore(state => state.sendShortcut);
  const [loadError, setLoadError] = useState('');
  const [loadVersion, setLoadVersion] = useState(0);
  const [open, setOpen] = useState(!!linkedConversation);
  const [expanded, setExpanded] = useState(!!linkedConversation);
  const [savingNote, setSavingNote] = useState<number | null>(null);
  const [savedNotes, setSavedNotes] = useState<Record<number, number>>({});
  const launcherRef = useRef<HTMLButtonElement>(null);
  const composerRef = useRef<HTMLTextAreaElement>(null);
  const floating = mode === 'floating';
  const { setBot, setInitialized, groupIntoSessions, setSessions, handleLoadSession,
    conversationId, input, setInput, messages, loading, queuedTexts, initialized, bindScrollPane, scrollToLatest, doSend,
    handleReset, sessions, handleRefreshSessions, deleteMessages, syncFeedback,
    coursePosition, setCoursePosition } = useAgentConversation({
    courseId,
    initialConversationId: linkedConversation,
    getExtraPayload: () => ({ course_context: {
      course_id: courseId, video_seconds: sentSnapshot.current.position,
      ...(sentSnapshot.current.visual ? { visual: sentSnapshot.current.visual } : {}),
    } }),
  });
  const updateDraft = (snapshot: DraftSnapshot | null) => {
    draftRef.current = snapshot;
    setDraft(snapshot);
    setCoursePosition(snapshot?.position ?? null);
  };

  useEffect(() => {
    if (!userId) return;
    let cancelled = false;
    setInitialized(false);
    const load = async () => {
      try {
        const { data: [bot] } = await api.get<Bot[]>('/ai/bots/');
        if (cancelled) return;
        if (!bot) throw new Error(t('暂时无法连接小宇。'));
        setBot(bot);
        const history = await api.get('/ai/history/', { params: { bot_id: bot.id, course_id: courseId } });
        if (cancelled) return;
        const sessions = groupIntoSessions(restoreVisualSteps((history.data as Message[])
          .filter(message => message.content !== '[Thinking...]')
          .map(message => ({ ...message, visible: true }))));
        setSessions(sessions);
        if (sessions.length) handleLoadSession(sessions.find(row => row.conversationId === linkedConversation) ?? sessions[sessions.length - 1], true);
        setInitialized(true);
      } catch (error) {
        if (!cancelled) setLoadError(error instanceof Error ? error.message : t('课程问答加载失败。'));
      }
    };
    void load();
    return () => { cancelled = true; };
  }, [courseId, userId, linkedConversation, loadVersion, setBot, setInitialized, groupIntoSessions, setSessions, handleLoadSession]);

  const selectedPosition = draft?.position ?? null;
  useEffect(() => { draftTextRef.current = input; }, [input]);

  // Restored drafts keep their fragment; without a captured frame they send as transcript-only.
  useEffect(() => {
    if (!initialized || draftRef.current || coursePosition === null || !input.trim()) return;
    updateDraft({ position: coursePosition, textOnly: true });
  }, [initialized, coursePosition, input]);

  useEffect(() => {
    let attached: HTMLVideoElement | null = null;
    const clear = () => buffer.current.clear();
    const sample = () => {
      const video = videoRef.current;
      if (video !== attached) {
        attached?.removeEventListener('seeking', clear);
        attached?.removeEventListener('emptied', clear);
        clear(); attached = video;
        attached?.addEventListener('seeking', clear);
        attached?.addEventListener('emptied', clear);
      }
      if (!video) return;
      const last = buffer.current.frames[buffer.current.frames.length - 1];
      // Release expired samples even if decoding/capture subsequently fails or playback is paused.
      if (last && video.currentTime - last.video_seconds >= 8) clear();
      if (video.paused || video.seeking) return;
      if (last && video.currentTime - last.video_seconds < 1) return;
      try {
        buffer.current.add(captureCourseFrame(video));
      }
      catch { /* Draft capture surfaces the concrete error; sampling sends nothing. */ }
    };
    sample();
    const timer = window.setInterval(sample, 1000);
    return () => { window.clearInterval(timer); attached?.removeEventListener('seeking', clear); attached?.removeEventListener('emptied', clear); clear(); };
  }, [videoRef]);

  const freeze = (): DraftSnapshot => {
    try {
      const frame = captureCourseFrame(videoRef.current);
      const previous = buffer.current.previous(frame.video_seconds);
      return { position: frame.video_seconds, visual: { current: frame, ...(previous ? { previous } : {}) } };
    } catch (error) {
      return { position: videoRef.current?.currentTime ?? 0, error: error instanceof Error ? error.message : t('无法读取视频画面。') };
    }
  };
  const editDraft = (text: string) => {
    if (!text.trim()) updateDraft(null);
    else if (!draftTextRef.current.trim() || !draftRef.current) updateDraft(freeze());
    draftTextRef.current = text;
    setInput(text);
  };
  const send = (text: string, fromDraft = false) => {
    if (!text.trim() || !initialized) return;
    const snapshot = fromDraft && draftRef.current ? draftRef.current : freeze();
    updateDraft(snapshot);
    if (!snapshot.visual && !snapshot.textOnly) {
      if (!fromDraft) { draftTextRef.current = text; setInput(text); }
      return;
    }
    sentSnapshot.current = { position: snapshot.position, visual: snapshot.visual };
    void doSend(text.trim());
  };

  useEffect(() => {
    if (!visible || (floating && !open)) return;
    composerRef.current?.focus();
    scrollToLatest('instant');
  }, [open, floating, visible, initialized, scrollToLatest]);

  const close = () => {
    setOpen(false);
    requestAnimationFrame(() => launcherRef.current?.focus());
  };
  const saveNote = async (messageId: number) => {
    setSavingNote(messageId);
    try {
      const note = await notesApi.saveCourseReply(messageId);
      setSavedNotes(current => ({ ...current, [messageId]: note.id }));
      toast.success(t('已保存到“我的笔记”。'));
    } catch (error) {
      toast.error(normalizeApiError(error, t('笔记保存失败，请稍后再试。')).message);
    } finally {
      setSavingNote(null);
    }
  };
  const { recordRecent } = useContext(CourseSidebarContext);
  const recentTitle = sessions.find(session => session.conversationId === conversationId)?.title || messages.find(message => message.role === 'user')?.content;
  useEffect(() => {
    if (visible && initialized && recentTitle) recordRecent({ key: `course-chat:${courseId}:${conversationId}`, view: 'chat', title: recentTitle.slice(0, 80), courseId, conversationId });
  }, [visible, initialized, recentTitle, courseId, conversationId, recordRecent]);
  const lastQuestion = messages.map(message => message.role).lastIndexOf('user');
  const visibleMessages = !floating || expanded ? messages : messages.slice(Math.max(0, lastQuestion));
  const { selection, bar: selectionBar, exitOnBlank } = useMessageSelection(conversationId, visibleMessages, loading ? undefined : deleteMessages);

  return <div hidden={!visible} className="um-course-assistant" data-mode={mode} data-expanded={(floating && expanded) || undefined}>
    {floating && !open && <button ref={launcherRef} type="button" className="um-course-assistant-launcher" aria-label={t('打开小宇课程助手')} aria-expanded={false} onClick={() => setOpen(true)}>
      <span className="um-course-assistant-orb" data-thinking={loading || undefined}><Sparkle size={19} weight="fill" /></span>
      <span>{loading ? t('正在处理…') : t('问小宇')}</span>
    </button>}
    <section hidden={floating && !open} className="um-course-chat" role={floating ? 'dialog' : 'region'} aria-modal={floating ? false : undefined} aria-label={t('小宇课程助手')} onKeyDown={event => { if (floating && event.key === 'Escape') close(); }}>
    <header className="um-course-chat-header">
      <span className="um-course-assistant-orb" data-thinking={loading || undefined}><Sparkle size={18} weight="fill" /></span>
      <div className="um-course-chat-heading"><h2>{t('小宇')}</h2></div>
      <DropdownMenu onOpenChange={value => { if (value) void handleRefreshSessions(); }}>
        <DropdownMenuTrigger asChild><button type="button" className="um-course-assistant-icon" aria-label={t('本课对话')} title={t('本课对话')} disabled={!initialized}><ClockCounterClockwise size={18} /></button></DropdownMenuTrigger>
        <DropdownMenuContent className="um-course-chat-history" align="end">
          {sessions.length ? [...sessions].reverse().map(session => <DropdownMenuItem key={session.id} aria-current={session.conversationId === conversationId ? 'true' : undefined} onSelect={() => handleLoadSession(session)}>{session.label}</DropdownMenuItem>) : <DropdownMenuItem disabled>{t('暂无本课历史对话')}</DropdownMenuItem>}
        </DropdownMenuContent>
      </DropdownMenu>
      {onModeChange && <div className="um-course-chat-modes" role="group" aria-label={t('小宇显示方式')}>
        <button type="button" aria-pressed={floating} onClick={() => { setOpen(true); onModeChange('floating'); }}>{t('浮动')}</button>
        <button type="button" aria-pressed={!floating} onClick={() => { onModeChange('sidebar'); onExpandSidebar?.(); }}><span className="um-course-mode-desktop">{t('右侧')}</span><span className="um-course-mode-mobile">{t('页内')}</span></button>
      </div>}
      {floating && <>
        <button type="button" className="um-course-assistant-icon" onClick={() => setExpanded(value => !value)} aria-label={expanded ? t('收起文字与公式') : t('展开文字与公式')} aria-expanded={expanded}>{expanded ? <ArrowsIn size={16} /> : <ArrowsOut size={16} />}</button>
        <button type="button" className="um-course-assistant-icon" aria-label={t('收起小宇')} onClick={close}><X size={17} /></button>
      </>}
    </header>
    {loadError ? <div role="alert" className="um-course-chat-status"><p>{loadError}</p><button type="button" onClick={() => { setLoadError(''); setLoadVersion(version => version + 1); }}>{t('重新加载')}</button></div>
      : !initialized ? <p className="um-course-chat-status" role="status">{t('正在加载课程问答…')}</p>
      : <>
        <AgentReplyContext.Provider value={{ onReply: send, selection,
          quoteMessage: quote => { editDraft(quote + input); composerRef.current?.focus(); } }}>
          <div className="um-course-chat-messages" ref={bindScrollPane} onClick={exitOnBlank} aria-live="polite">
            {!messages.length && <div className="um-course-chat-empty"><p>{t('哪里没听懂，直接问我')}</p>
              <div className="um-course-chat-suggestions"><button type="button" onClick={() => send(t('请解释一下这里的核心概念。'))}>{t('解释这一步')}</button><button type="button" onClick={() => send(t('结合这里的讲解，举一个简单的例子。'))}>{t('举个例子')}</button></div>
            </div>}
            {visibleMessages.map((message, index) => {
              const anchor = message.metadata?.course_context as CourseAnchor | undefined;
              const noteId = message.id
                ? savedNotes[message.id] ?? (message.metadata?.saved_note_id as number | undefined)
                : undefined;
              return <div className="um-course-chat-message" key={message._id ?? message.id ?? index}>
                {anchor && message.role === 'user' && <button type="button" className="um-course-chat-time" onClick={() => onSeek(anchor.video_seconds)} aria-label={t('回到提问位置 {0}', { 0: formatDuration(anchor.video_seconds) })}><Clock size={13} />{formatDuration(anchor.video_seconds)}</button>}
                {anchor?.visual && message.role === 'user' && <CourseVisualPreview visual={anchor.visual} />}
                {message.toolStep ? <ToolStepMessage step={message.toolStep} /> : <>
                  {(message.metadata?.dsh_cards as VisualData[] | undefined)?.map((visual, cardIndex) => <InlineVisualCard key={cardIndex} visual={visual} />)}
                  <ChatBubble generatedImages native compact onFeedbackSaved={syncFeedback} msg={message} isUser={message.role === 'user'} index={index} streaming={message.streaming} markdownComponents={courseCitationComponents(message.metadata?.course_context, courseId, onSeek)} />
                </>}
                {anchor?.start_seconds !== undefined && anchor.end_seconds !== undefined && message.role === 'assistant' && <button type="button" className="um-course-chat-source" onClick={() => onSeek(anchor.start_seconds!)}><Clock size={13} />{t('讲稿参考')} {formatDuration(anchor.start_seconds)}–{formatDuration(anchor.end_seconds)}</button>}
                {anchor && message.role === 'assistant' && !message.toolStep && message.id && !message.streaming && <div className="um-course-chat-note">
                  {noteId ? <Link to={`/notes/${noteId}`}><NotePencil size={13} />{t('打开笔记')}</Link>
                    : <button type="button" disabled={savingNote !== null} onClick={() => void saveNote(message.id!)}><NotePencil size={13} />{savingNote === message.id ? t('正在保存…') : t('存为笔记')}</button>}
                </div>}
              </div>;
            })}
            <QueuedMessages queuedTexts={queuedTexts} />
            {loading && !messages.some(message => message.streaming) && <p className="um-course-chat-status" role="status">{t('小宇正在查看课程内容…')}</p>}
          </div>
        </AgentReplyContext.Provider>
        {draft?.visual && <CourseVisualPreview visual={draft.visual} />}
        {draft?.error && <div className="um-course-visual-error" role="alert"><p>{draft.error}</p>
          {draft.textOnly ? <p>{t('已选择仅用讲稿提问。')}</p> : <button type="button" onClick={() => { if (draftRef.current) updateDraft({ ...draftRef.current, textOnly: true }); }}>{t('仅用讲稿提问')}</button>}
        </div>}
        {selectionBar ?? <form className="um-course-chat-composer" onSubmit={event => { event.preventDefault(); send(input, true); }}>
          {input.trim() && <div className="um-course-chat-fragment"><span><Clock size={14} />{selectedPosition !== null
            ? t('已固定 {0}–{1}', { 0: formatDuration(Math.max(0, selectedPosition - 30)), 1: formatDuration(selectedPosition + 30) })
            : t('未选择提问片段')}</span>
            <div>{input.trim() && selectedPosition !== null && <button type="button" disabled={loading} onClick={() => onSeek(Math.max(0, selectedPosition - 30))}>{t('回看')}</button>}
              <button type="button" disabled={!input.trim()} onClick={() => { updateDraft(freeze()); }}>{t('改问当前片段')}</button></div>
          </div>}
          <div className="um-course-chat-field">
            <textarea ref={composerRef} value={input} onChange={event => editDraft(event.target.value)} aria-label={t('向小宇提问')} placeholder={t('问问这段课程…')} rows={2}
              onKeyDown={event => { if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing && (sendShortcut === 'enter' || event.ctrlKey || event.metaKey)) { event.preventDefault(); send(input, true); } }} />
            <div className="um-course-chat-send-row">
              <button type="submit" disabled={!input.trim() || (!draft?.visual && !draft?.textOnly)} aria-label={t('发送课程问题')}><ArrowUp size={18} /></button></div>
          </div>
        </form>}
        {messages.length > 0 && <footer className="um-course-chat-footer">{floating && <button type="button" className="um-course-chat-details" onClick={() => setExpanded(value => !value)}>{expanded ? t('收起本次对话') : t('展开本次对话')}</button>}<button className="um-course-chat-new" type="button" disabled={loading} onClick={() => { updateDraft(null); draftTextRef.current = ''; setInput(''); handleReset(false); }}><ArrowCounterClockwise size={13} />{t('新对话')}</button></footer>}
      </>}
  </section>
  </div>;
}

function CourseVisualPreview({ visual }: { visual: CourseVisual }) {
  useLocale();
  return <details className="um-course-visual">
    <summary><ProtectedImage src={visual.current.image} alt={t('提问画面缩略图')} />{t('画面')} {formatDuration(visual.current.video_seconds)} {t('· 查看原图')}</summary>
    <div className="um-course-visual-content">
      <ProtectedImage src={visual.current.image} alt={t('提问时的完整画面 {0}', { 0: formatDuration(visual.current.video_seconds) })} />
      {visual.previous && <>
        <p>{t('此前画面')} {formatDuration(visual.previous.video_seconds)}</p>
        <ProtectedImage src={visual.previous.image} alt={t('此前的完整画面 {0}', { 0: formatDuration(visual.previous.video_seconds) })} />
      </>}
    </div>
  </details>;
}
