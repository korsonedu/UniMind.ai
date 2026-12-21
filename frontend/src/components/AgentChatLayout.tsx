import { QueuedMessages } from '@/components/QueuedMessages';
import { focusComposerInput } from '@/lib/composerFocus';
import { getLocale, t, useLocale } from '@/i18n';
import { XiaoYuComposerMark } from '@/components/XiaoYuComposerMark';
import { UniMindBrandMark } from '@/components/MobileNavPrimitives';
import { activeWorkspace } from '@/lib/activeWorkspace';
import { useNoteMentions } from '@/pages/notes/useNoteMentions';
import React, { useState, useEffect, useLayoutEffect, useRef, useCallback, useMemo } from 'react';
import { useSystemStore } from '@/store/useSystemStore';
import { Button } from '@/components/ui/button';
import { Portal as TooltipPortal } from '@radix-ui/react-tooltip';
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from '@/components/ui/tooltip';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';
import { PaperPlaneTilt, Spinner, ArrowCounterClockwise, Lightbulb, ClockCounterClockwise, Trash, Sparkle, Plus, ArrowUp, ArrowDown, MagnifyingGlass, Folder, Check, CaretDown } from '@phosphor-icons/react';
import api from '@/lib/api';
import { useIsMobile } from '@/lib/useIsMobile';
import { reportMessageExposure } from '@/lib/learningExposure';
import { cn } from '@/lib/utils';
import { useTypewriter } from '@/hooks/useTypewriter';
import ChatBubble from '@/components/ChatBubble';
import { ThinkingSphere } from '@/components/ThinkingSphere';
import { ToolStepGroup, ToolStepMessage } from '@/components/AgentStepCard';
import { DshToolCard, type DshCard } from '@/components/DshToolCard';
import { InlineVisualCard } from '@/components/InlineVisualCard';
import {
  CHAT_FOLLOW_DISTANCE,
  type Bot,
  type Message,
  type ConversationSession,
  type ConversationPatch,
  type ThinkingStage,
} from '@/hooks/useAgentConversation';
import { toolStepGroupKey, type AgentStep } from '@/types/toolRun';
import type { Icon } from '@phosphor-icons/react';
import type { VisualData } from '@/pages/xiaoyu/visuals';
import { AgentReplyContext } from '@/pages/xiaoyu/visuals/agentReplyContext';
import { NativeAgentShell, type AgentWorkspace } from '@/components/NativeAgentShell';
import { useConversationProjects, type ConversationProjectControls } from '@/hooks/useConversationProjects';
import { useChatUnreadStore } from '@/store/useChatUnreadStore';
import { useXiaoYuChat } from '@/pages/xiaoyu/xiaoYuChatContext';
import { ContactAdminModal } from '@/components/ContactAdminModal';
import { learningReset, type AIUsage, type LearningAccess } from '@/types/learning';
import { projectCourseLinks } from './course/projectCourseLinks';

// Keep the original turn intact for tool routing and history. Only the student’s
// explanation or chosen activity belongs in the visible bubble.
function lessonMessageForDisplay(msg: Message) {
  if (msg.role !== 'user') return msg;
  const { content } = msg;
  if (content.startsWith('【讲给小宇听】\n知识块：') || content.startsWith('【Explain it to XiaoYu】\nBlock: ')) {
    const marker = content.startsWith('【讲给小宇听】') ? '\n\n【我的解释】\n' : '\n\n【My explanation】\n';
    const index = content.indexOf(marker);
    if (index >= 0) return { ...msg, content: content.slice(index + marker.length) };
  }
  if (content.startsWith('我想动手试试，请为这幕微课制作交互实验。\n\n【本幕资料】\n')
    || content.startsWith('I’d like to try this myself. Please create an interactive experiment for this part of the lesson.\n\n[Lesson data]\n')) {
    const activity = content.match(/\n(?:动手任务「|Activity “)(.+)[」”]$/s);
    if (activity) return { ...msg, content: content.slice(0, content.indexOf('\n')) + '\n' + activity[1] };
  }
  return msg;
}

// ── Types ──

export interface Skill {
  icon: Icon;
  label: string;
  prompt: string;
}

export interface RightPanelProps {
  bot: Bot;
  messages: Message[];
  loading: boolean;
  conversationId: string;
  visual: VisualData | VisualData[] | null;
  setVisual: React.Dispatch<React.SetStateAction<VisualData | VisualData[] | null>>;
  handleRefreshSessions: () => void;
  doSend: (text: string) => void;
  setSessions: React.Dispatch<React.SetStateAction<ConversationSession[]>>;
  groupIntoSessions: (msgs: Message[]) => ConversationSession[];
}

export interface ChatComposerControls {
  input: React.ComponentProps<'textarea'> & { value: string };
  setDraft: React.Dispatch<React.SetStateAction<string>>;
  renderCompact: (field?: React.ReactNode, pending?: boolean) => React.ReactNode;
  panel: React.ReactNode;
  actions: React.ReactNode;
}

function ComposerSlot({ controls, render, children }: {
  controls: ChatComposerControls;
  render?: (controls: ChatComposerControls) => React.ReactNode;
  children?: React.ReactNode;
}) {
  return render?.(controls) ?? children;
}

export interface AgentChatLayoutProps {
  workspace?: AgentWorkspace;
  composerId?: string;
  appearance?: 'native';
  // Skills
  skills: Skill[];
  typewriterWords: string[];
  chatPlaceholder: string;

  // Landing page
  landingTitle: string;
  landingDescription: string;
  landingShortcuts?: React.ReactNode | ((actions: { fillPrompt: (prompt: string) => void }) => React.ReactNode);
  skillTooltip?: string;

  // Chat header
  botDisplayName: string;

  // useAgentConversation callbacks
  getExtraPayload?: () => Record<string, unknown>;
  beforeSend?: () => Promise<void>;
  enableNoteMentions?: boolean;
  contextPanel?: (props: { bot: Bot | null; conversationId: string }) => React.ReactNode;
  /** Called after SSE 'done'. Receives refreshSessions; defaults to calling it. */
  onDone?: (refreshSessions: () => void) => void;

  /** Called when doSend is ready, exposing it for external message injection */
  onSendReady?: (doSend: (text: string) => void) => void;

  /** Optional extra button in the input toolbar, next to skills */
  toolbarAction?: {
    icon: Icon;
    label: string;
    tooltip: string;
    onClick: () => void;
  };

  // Visual step handling — called internally by the layout for every render_visual step
  /** Return a visual object from a step, or null if not a visual step */
  extractVisualFromStep?: (step: AgentStep) => VisualData | null;

  /** Called when quick_generate yields question data — for populating QuestionPanel */
  onQuestionsGenerated?: (questions: AgentStep['questions']) => void;

  // Session & reset wrappers
  onLoadSession?: (session: ConversationSession, defaultHandler: (s: ConversationSession) => void) => void;
  onOpenProject?: (projectId: number) => void;
  onReset?: (defaultHandler: () => void) => void;
  onDeleteSession?: (session: ConversationSession) => void;

  /** 布局模式。'split' = 左右分屏（默认），'inline' = 单栏对话流 */
  layout?: 'split' | 'inline';

  // Right panel（仅 split 模式使用）
  renderRightPanel?: (props: RightPanelProps) => React.ReactNode;

  /** 当 hasConversation 状态变化时回调，用于父组件同步布局 */
  onHasConversation?: (hasConversation: boolean) => void;

  workbench?: {
    renderEmpty: (onSend: (text: string) => void, canSend: boolean) => React.ReactNode;
    renderStudy?: (onSend: (text: string) => void, canSend: boolean, conversation: React.ReactNode) => React.ReactNode;
    studyDraft?: {
      input: string;
      setInput: (value: string) => void;
      placeholder: string;
      message: (value: string) => string;
    };
    studySceneKey?: string;
    interactiveStage?: boolean;
    closedBook?: boolean;
    canSend: boolean;
    hasGraph?: boolean;
    onExcerptPointerDown?: React.PointerEventHandler<HTMLElement>;
    excerptCanvas?: React.ReactNode;
    sidebarChat?: boolean;
    graphContext?: string;
    canvas?: React.ReactNode | ((projectTitle: React.ReactNode, controls: ChatComposerControls) => React.ReactNode);
    renderComposer?: (controls: ChatComposerControls) => React.ReactNode;
    onDraftSent?: () => void;
    chatHeader?: React.ReactNode;
    hideBefore?: number;
  };

  /** Landing 页面标题下方额外内容（如数据卡片） */
  landingBanner?: React.ReactNode;

  /** Guided tour: CSS class for the input container */
  inputTourClass?: string;

  /** 当 sessions 加载/变化时通知父组件（用于外部 session 切换器） */
  onSessionsReady?: (data: {
    sessions: ConversationSession[];
    activeSessionId: number | null;
    loadSession: (session: ConversationSession) => void;
    deleteSession: (session: ConversationSession) => void;
    newConversation: () => void;
  }) => void;

  /** 左侧栏 render prop，传入 session 相关数据，返回 ReactNode */
  sidebar?: (props: {
    claimMenuRequest: (key: string) => boolean;
    projectControls: ConversationProjectControls;
    onNewInProject: (id: number) => void;
    sessions: ConversationSession[];
    activeSessionId: number | null;
    thinkingIds: string[];
    unreadIds: ReadonlySet<string>;
    onLoadSession: (session: ConversationSession) => void;
    onDeleteSession?: (session: ConversationSession) => void;
    onUpdateSession: (session: ConversationSession, patch: ConversationPatch) => Promise<boolean>;
    onNewConversation: () => void;
    botDisplayName: string;
  }) => React.ReactNode;
}

// ── Thinking status ──

function thinkingStageLabel(stage: ThinkingStage): string {
  switch (stage) {
    case 'exploring':
      return t('正在探索宇宙…');
    case 'tools':
      return t('正在校准星图…');
    case 'reasoning':
      return t('正在深空推演…');
    case 'responding':
      return t('正在传回信号…');
  }
}

function ThinkingStatus({ thinkingStage, quiet }: { thinkingStage: ThinkingStage | null; quiet: boolean }) {
  useLocale();
  const stage = thinkingStage ?? 'exploring';

  return (
    <div className="um-agent-thinking-status" role="status" aria-live="polite">
      <ThinkingSphere />
      {quiet ? <span className="sr-only">{t('正在思考…')}</span> : (
        <span key={stage} className="animate-in fade-in duration-300">
          {thinkingStageLabel(stage)}
        </span>
      )}
    </div>
  );
}

// ── Component ──

export default function AgentChatLayout(props: AgentChatLayoutProps) {
  useLocale();
  const isMobile = useIsMobile();
  const composerFrameRef = useRef<HTMLDivElement>(null);
  const sendShortcut = useSystemStore(state => state.sendShortcut);
  const shouldSend = (event: React.KeyboardEvent<HTMLTextAreaElement>) => event.key === 'Enter' && !event.shiftKey
    && (sendShortcut === 'enter' || event.ctrlKey || event.metaKey);
  const {
    skills, typewriterWords, chatPlaceholder,
    landingTitle, landingDescription, landingShortcuts, skillTooltip = t('技能'),
    botDisplayName,
    getExtraPayload, beforeSend, enableNoteMentions = false, contextPanel, onDone, onSendReady,
    extractVisualFromStep,
    onQuestionsGenerated,
    onLoadSession, onOpenProject, onReset, onDeleteSession,
    renderRightPanel,
    toolbarAction,
    layout = 'split',
    onHasConversation,
    landingBanner,
    inputTourClass,
    sidebar,
    onSessionsReady,
    appearance, workspace, composerId, workbench,
  } = props;

  const setPageHeader = useSystemStore(state => state.setPageHeader);
  const [visual, setVisual] = useState<VisualData | VisualData[] | null>(null);
  const pendingVisualsRef = useRef<VisualData[]>([]);
  const dashboardRef = useRef<HTMLDivElement>(null);
  const nativeInputRef = useRef<HTMLTextAreaElement>(null);
  const noteMentionsRef = useRef<ReturnType<typeof useNoteMentions> | null>(null);
  const { chat, activate, setPageHooks, unreadIds, openProject } = useXiaoYuChat();
  const removeUnread = useChatUnreadStore(state => state.remove);
  const [projectPickerOpen, setProjectPickerOpen] = useState(false);
  const [projectQuery, setProjectQuery] = useState('');
  const menuRequestRef = useRef<string | null>(null);
  const claimMenuRequest = useCallback((key: string) => {
    if (menuRequestRef.current === key) return false;
    menuRequestRef.current = key;
    return true;
  }, []);
  const [aiUsage, setAIUsage] = useState<AIUsage | null>(null);
  const [quotaError, setQuotaError] = useState(false);
  const [quotaOpen, setQuotaOpen] = useState(false);
  const [contactOpen, setContactOpen] = useState(false);
  const [awayFromLatestConversation, setAwayFromLatestConversation] = useState<string | null>(null);
  const studyMessagesRef = useRef<HTMLDivElement>(null);

  const {
    bot, messages, loading, waitingForReply, thinkingStage, queuedTexts, generatingIds, isComposing, initialized, skillOpen,
    sessions, activeSessionId, sessionOpen, chatWidth, dragging, hasConversation, conversationId, taskList,
    scrollRef, bindScrollPane, getLatestScrollTop, scrollToStart, followNextReply, scrollToLatest, projectId, setProjectId,
    setSkillOpen, setSessionOpen, setIsComposition, setSessions,
    handleDragStart, handleLoadSession, handleRefreshSessions, handleDeleteSession, handleUpdateSession, handleReset,
    handleSkillSelect, groupIntoSessions, doSend, recoverMissingConversation,
  } = chat;

  useEffect(() => { activate(); }, [activate]);
  useEffect(() => {
    if (!initialized || !hasConversation) return;
    for (const message of messages) reportMessageExposure(message, layout === 'inline');
  }, [initialized, hasConversation, messages, layout]);

  const sidebarChat = !!workbench?.sidebarChat;
  const showWorkbenchCanvas = !!workbench?.canvas;
  const showWorkbenchEmpty = !!workbench && messages.length === 0;
  const showWorkbenchStudy = !!workbench?.renderStudy && !showWorkbenchCanvas;
  const showWorkbenchLanding = appearance === 'native' && showWorkbenchEmpty && !hasConversation && !showWorkbenchCanvas
    && !showWorkbenchStudy && !workbench?.closedBook;
  const showNativeLanding = appearance === 'native' && !hasConversation && (!workbench || showWorkbenchLanding);
  const showLandingXiaoyu = !isMobile && appearance === 'native' && !hasConversation
    && (showWorkbenchLanding || (!workbench && projectId === null && activeWorkspace() === 'personal'));
  const personalLanding = showLandingXiaoyu && !workbench && !contextPanel;
  const studyDraft = showWorkbenchStudy ? workbench.studyDraft : undefined;
  const { input, setInput } = studyDraft ?? chat;
  const usingStudyDraft = !!studyDraft;
  useLayoutEffect(() => {
    if (usingStudyDraft) nativeInputRef.current?.focus({ preventScroll: true });
  }, [usingStudyDraft]);
  const studySceneKey = workbench?.studySceneKey;
  const bindStudyScrollPane = useCallback((pane: HTMLDivElement | null) =>
    bindScrollPane(pane, () => studyMessagesRef.current), [bindScrollPane]);
  useLayoutEffect(() => {
    if (initialized && showWorkbenchStudy) scrollToStart();
  }, [initialized, showWorkbenchStudy, studySceneKey, scrollToStart]);

  const hasNativeTimeline = initialized && appearance === 'native' && layout === 'inline' && (!showWorkbenchCanvas || sidebarChat) && !workbench?.closedBook
    && messages.length > 0 && (hasConversation || !!workbench);
  const timelineInSidebar = sidebarChat || !!workspace?.active;
  useEffect(() => {
    const pane = scrollRef.current;
    if (!hasNativeTimeline || !pane) return;
    const update = () => {
      if (!pane.clientHeight) return;
      const distance = getLatestScrollTop() - pane.scrollTop;
      setAwayFromLatestConversation(distance >= CHAT_FOLLOW_DISTANCE ? conversationId : null);
    };
    const observer = new ResizeObserver(update);
    observer.observe(pane);
    if (pane.firstElementChild) observer.observe(pane.firstElementChild);
    if (studyMessagesRef.current) observer.observe(studyMessagesRef.current);
    pane.addEventListener('scroll', update, { passive: true });
    return () => {
      observer.disconnect();
      pane.removeEventListener('scroll', update);
    };
  }, [hasNativeTimeline, timelineInSidebar, showWorkbenchStudy, conversationId, scrollRef, getLatestScrollTop]);

  const jumpToLatestReply = () => {
    const pane = scrollRef.current;
    if (!pane) return;
    pane.focus({ preventScroll: true });
    const reduced = document.documentElement.dataset.reduceMotion === 'true'
      || window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    scrollToLatest(loading || reduced ? 'instant' : 'smooth');
  };

  useLayoutEffect(() => {
    setPageHooks({
      beforeSend: async () => { await beforeSend?.(); await noteMentionsRef.current?.beforeSend(); },
      getExtraPayload: () => ({ ...getExtraPayload?.(), ...(enableNoteMentions ? noteMentionsRef.current?.payload() : {}) }),
      onDone: () => onDone?.(handleRefreshSessions),
      onStepDoneEffect: extractVisualFromStep ? (step) => {
        const v = extractVisualFromStep(step);
        if (v) pendingVisualsRef.current.push(v);
      } : undefined,
      onAllVisuals: (visuals) => {
        pendingVisualsRef.current = [];
        setVisual(visuals as VisualData[]);
      },
      onStepQuestions: onQuestionsGenerated,
    });
    return () => setPageHooks(null);
  }, [setPageHooks, beforeSend, getExtraPayload, enableNoteMentions, onDone, handleRefreshSessions, extractVisualFromStep, onQuestionsGenerated]);

  const previousConversationRef = useRef<string | null>(null);
  useEffect(() => {
    if (previousConversationRef.current === conversationId) return;
    previousConversationRef.current = conversationId;
    const last = [...messages].reverse().find(message => message.metadata?.all_visuals?.length || message.metadata?.visual);
    const restored = last?.metadata?.all_visuals?.length ? last.metadata.all_visuals : last?.metadata?.visual;
    setVisual(restored ? restored as VisualData | VisualData[] : null);
  }, [conversationId, messages]);

  const noteMentions = useNoteMentions({
    enabled: enableNoteMentions, disabled: usingStudyDraft && loading, botId: bot?.id, conversationId,
    input, setInput, textareaRef: nativeInputRef, onMissingConversation: recoverMissingConversation,
  });
  useLayoutEffect(() => { noteMentionsRef.current = noteMentions; }, [noteMentions]);
  const projectControls = useConversationProjects(appearance === 'native', projectId, setProjectId, setSessions, openProject, workbench?.hasGraph);
  const selectedProjectName = projectControls.projects.find(project => project.id === projectId)?.name;
  const mobileLayout = Boolean(landingShortcuts) || (isMobile && !!workbench);
  const markdownComponents = useMemo(() => {
    const components = projectCourseLinks(projectId, conversationId);
    if (mobileLayout) {
      components.table = input => {
        const tableProps = { ...input };
        delete tableProps.node;
        return <div className="um-agent-message-table" role="region" aria-label={t('表格')} tabIndex={0}><table {...tableProps} /></div>;
      };
    }
    return components;
  }, [projectId, conversationId, mobileLayout]);

  useEffect(() => {
    if (appearance !== 'native' || generatingIds.length > 0) return;
    const controller = new AbortController();
    void api.get<LearningAccess>('/users/learning/access/', { signal: controller.signal })
      .then(({ data }) => { setAIUsage(data.ai_usage); setQuotaError(false); })
      .catch(() => { if (!controller.signal.aborted) setQuotaError(true); });
    return () => controller.abort();
  }, [appearance, generatingIds.length]);

  // Expose doSend to parent
  useEffect(() => {
    if (onSendReady && doSend) onSendReady(doSend);
  }, [onSendReady, doSend]);

  // Action card reply → send as chat message
  const onActionReply = useCallback((value: string) => {
    followNextReply();
    void doSend(value, true, { preserveDraft: showWorkbenchStudy });
  }, [doSend, followNextReply, showWorkbenchStudy]);

  // 从 messages 或当前 session 中提取标题（与侧栏保持同一来源）
  const conversationTitle = React.useMemo(() => {
    // 新对话（无活跃会话，标题尚未生成）→ 空
    if (activeSessionId === null) return '';
    // 优先从消息中取（AI 刚生成的标题）
    const fromMsg = messages.find(m => m.conversation_title)?.conversation_title;
    if (fromMsg) return fromMsg;
    // 从当前 session 取 title（Conversation 模型中的 AI 标题）
    const activeSession = sessions.find(s => s.id === activeSessionId);
    if (activeSession?.title) return activeSession.title;
    // 取当前 session 的 label（首条用户消息截断，与侧栏一致）
    if (activeSession?.label) return activeSession.label;
    return '';
  }, [messages, sessions, activeSessionId]);

  // 通知父组件 sessions 变化（用于外部 session 切换器）


  // Apply pending visuals after messages state updates
  const prevMsgLenRef = useRef(0);
  useEffect(() => {
    if (messages.length !== prevMsgLenRef.current && pendingVisualsRef.current.length > 0) {
      prevMsgLenRef.current = messages.length;
      const collected = [...pendingVisualsRef.current];
      pendingVisualsRef.current = [];
      setVisual(collected.length === 1 ? collected[0] : collected);
    }
  }, [messages]);

  const placeholder = useTypewriter({
    words: typewriterWords,
    typingSpeed: 100, deletingSpeed: 100, pauseDuration: 170,
  });

  useEffect(() => {
    setPageHeader('');
    return () => setPageHeader('');
  }, [setPageHeader]);

  useEffect(() => {
    const textarea = nativeInputRef.current;
    if (appearance !== 'native' || !textarea) return;
    const resize = () => {
      textarea.style.height = 'auto';
      textarea.style.height = `${Math.min(textarea.scrollHeight, 176)}px`;
    };
    resize();
    window.addEventListener('resize', resize);
    return () => window.removeEventListener('resize', resize);
  }, [input, appearance, hasConversation, initialized, selectedProjectName, showWorkbenchCanvas]);

  // 通知父组件 hasConversation 变化（用于控制外层容器宽度）
  // useLayoutEffect 确保在浏览器绘制前同步更新父组件，避免 landing→面板 的闪烁
  // ⚠️ 注意：初始化阶段不回调父组件，因为此时 hook 的 hasConversation 始终为 false，
  // 会覆盖父组件（Workbench）自己通过 API 并行获取到的正确值，导致左侧面板不显示
  useLayoutEffect(() => {
    if (!initialized) return;
    onHasConversation?.(hasConversation);
  }, [hasConversation, onHasConversation, initialized]);

  // ── Session load/reset wrappers ──

  const wrappedLoadSession = useCallback((session: ConversationSession) => {
    if (onLoadSession) {
      onLoadSession(session, handleLoadSession);
    } else {
      handleLoadSession(session);
    }
    setSessionOpen(false);
  }, [handleLoadSession, onLoadSession, setSessionOpen]);

  const wrappedDeleteSession = useCallback((session: ConversationSession) => {
    if (session.conversationId) removeUnread(session.conversationId);
    return handleDeleteSession(session);
  }, [handleDeleteSession, removeUnread]);

  const wrappedReset = useCallback((notify = true, nextProjectId: number | null = null) => {
    if (onReset) {
      onReset(() => handleReset(notify));
    } else {
      handleReset(notify);
    }
    if (appearance === 'native') setProjectId(nextProjectId);
    setVisual(null);
  }, [appearance, handleReset, onReset, setProjectId]);

  useEffect(() => {
    onSessionsReady?.({
      sessions,
      activeSessionId,
      loadSession: wrappedLoadSession,
      deleteSession: wrappedDeleteSession,
      newConversation: wrappedReset,
    });
  }, [sessions, activeSessionId, onSessionsReady, wrappedLoadSession, wrappedDeleteSession, wrappedReset]);

  const selectNewProject = (id: number | null) => {
    if (id) {
      if (onOpenProject) onOpenProject(id);
      else void openProject(id);
    }
    else wrappedReset(false, null);
    setProjectPickerOpen(false);
    setProjectQuery('');
  };

  // ── Loading ──

  if (!initialized) {
    return (
      <div className="h-full flex items-center justify-center">
        <Spinner className="h-4 w-4 animate-spin text-muted-foreground/40" />
      </div>
    );
  }

  // ── Landing state ──

  const sessionDirectory = sidebar?.({
    claimMenuRequest,
    projectControls: { ...projectControls, remove: async id => {
      const removed = await projectControls.remove(id);
      if (removed && projectId === id) wrappedReset(false, null);
      return removed;
    } }, onNewInProject: id => wrappedReset(false, id),
    sessions, activeSessionId: showWorkbenchCanvas ? null : activeSessionId, thinkingIds: generatingIds, unreadIds, onLoadSession: wrappedLoadSession,
    onDeleteSession: onDeleteSession ? wrappedDeleteSession : undefined,
    onUpdateSession: handleUpdateSession,
    onNewConversation: wrappedReset, botDisplayName,
  });

  const quotaExhausted = aiUsage && !aiUsage.unlimited && aiUsage.remaining === 0;
  const quotaLow = aiUsage && !aiUsage.unlimited && aiUsage.remaining !== null && aiUsage.remaining > 0 && aiUsage.remaining <= 5;
  const compactComposer = appearance === 'native';
  const queue = <QueuedMessages queuedTexts={queuedTexts} />;
  const canSend = (!loading || !usingStudyDraft) && !!bot && (workbench?.canSend ?? true) && !workbench?.closedBook;
  const sendDraft = () => {
    if (!canSend || !input.trim()) return;
    followNextReply();
    if (studyDraft) {
      void doSend(studyDraft.message(input.trim()), false, { onExternalDraftDelivered: () => studyDraft.setInput('') });
      return;
    }
    const context = sidebarChat && workbench?.graphContext;
    void doSend(context ? t('当前知识块「{block}」\n{question}', { block: context, question: input }) : input, false, {
      onDraftSent: workbench?.onDraftSent ?? (isMobile && compactComposer ? () => {
        const frame = composerFrameRef.current;
        const textarea = nativeInputRef.current;
        if (!frame?.animate || !textarea || document.documentElement.dataset.reduceMotion === 'true'
          || window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;

        const bounds = frame.getBoundingClientRect();
        const inputBounds = textarea.getBoundingClientRect();
        const style = getComputedStyle(frame);
        const singleLineHeight = bounds.height - Math.max(0, inputBounds.height - parseFloat(style.getPropertyValue('--um-composer-control-size')));
        const duration = 400;
        const isRtl = style.direction === 'rtl';
        const echo = textarea.cloneNode(false) as HTMLTextAreaElement;
        echo.removeAttribute('id');
        echo.setAttribute('aria-hidden', 'true');
        echo.disabled = false;
        echo.inert = true;
        echo.classList.add('um-agent-composer-echo');
        echo.style.width = `${inputBounds.width}px`;
        echo.style.height = `${inputBounds.height}px`;
        echo.value = textarea.value;
        frame.append(echo);
        frame.dataset.composerCompressing = 'true';
        echo.scrollTop = textarea.scrollTop;
        const removeEcho = () => { echo.remove(); delete frame.dataset.composerCompressing; };
        echo.animate([
          { transform: 'scale(1)', opacity: 1 },
          { transform: `translateX(${isRtl ? -24 : 24}px) scale(.06, .34)`, opacity: 0 },
        ], { duration: 210, easing: 'cubic-bezier(.45,0,.72,1)', fill: 'forwards' }).finished.then(removeEcho, removeEcho);
        textarea.animate([{ opacity: 0 }, { opacity: 0, offset: .5 }, { opacity: 1 }], duration);
        frame.animate([
          { height: `${bounds.height}px`, transform: 'scale(1)' },
          { height: `${singleLineHeight - 2}px`, transform: 'scale(.965, .96)', offset: .5, easing: 'cubic-bezier(.2,.8,.3,1)' },
          { height: `${singleLineHeight + 1}px`, transform: 'scale(1.012, 1.025)', offset: .77 },
          { height: `${singleLineHeight}px`, transform: 'scale(1)' },
        ], { duration, easing: 'cubic-bezier(.22,.7,.26,1)' });
      } : undefined),
    });
  };
  const compactSendButton = <button type="button" className="um-agent-compact-send" disabled={!canSend || !input.trim()}
    onClick={sendDraft} aria-label={t('发送消息')}>
    <span aria-hidden="true">{loading && !input.trim() ? <Spinner size={18} className="animate-spin motion-reduce:animate-none" /> : <ArrowUp size={18} weight="bold" />}</span>
  </button>;
  const quotaText = quotaError ? t('AI 额度暂时无法读取，请稍后查看。') : !aiUsage ? t('正在读取 AI 额度…') : aiUsage.unlimited ? t('AI 问答不限次数') : (
    (aiUsage.configured ? t('本周 AI 剩余 {0} 次', { 0: aiUsage.base_remaining }) : t('基础周额度待配置'))
    + (aiUsage.addon_remaining > 0 ? t(' · 已购额度剩余 {0} 次', { 0: aiUsage.addon_remaining }) : '')
    + (quotaLow ? t(' · 额度不多了') : '')
  );
  const quotaReset = !quotaError && quotaExhausted && aiUsage?.configured && `${learningReset(aiUsage.resets_at)}${t('恢复基础额度')}`;
  const quotaActions = !quotaError && aiUsage && !aiUsage.unlimited && <>
    {(quotaExhausted || !aiUsage.configured) && <button type="button" className="underline underline-offset-2 hover:text-foreground" onClick={() => { setQuotaOpen(false); setContactOpen(true); }}>{t('联系我们')}</button>}
  </>;
  const quotaPercent = quotaError || !aiUsage ? 0 : aiUsage.unlimited ? 100 : aiUsage.limit && aiUsage.base_remaining !== null
    ? Math.min(100, Math.max(0, aiUsage.base_remaining / aiUsage.limit * 100)) : 0;
  const quotaIndicator = compactComposer && <Popover open={quotaOpen} onOpenChange={setQuotaOpen}>
    <Tooltip>
      <TooltipTrigger asChild><PopoverTrigger asChild>
        <button type="button" className={cn('um-agent-quota', quotaLow && 'um-agent-quota-low')} aria-label={t('AI 额度')}>
          <span aria-hidden="true" style={{ '--um-quota-remaining': `${quotaPercent}%` } as React.CSSProperties} />
        </button>
      </PopoverTrigger></TooltipTrigger>
      {!quotaOpen && <TooltipPortal><TooltipContent side="top" className="max-w-[calc(100vw-2rem)] text-xs">{quotaText}{quotaReset && <div>{quotaReset}</div>}</TooltipContent></TooltipPortal>}
    </Tooltip>
    <PopoverContent side="top" align="end" aria-label={t('AI 额度')} className="w-auto max-w-[calc(100vw-2rem)] p-3 text-xs leading-5">
      <p>{quotaText}</p>
      {quotaReset && <p>{quotaReset}</p>}
      <div className="flex flex-wrap gap-x-3 empty:hidden">{quotaActions}</div>
    </PopoverContent>
  </Popover>;
  const quotaContact = compactComposer && <ContactAdminModal open={contactOpen} onOpenChange={setContactOpen} />;

  const nativeToolbarAction = toolbarAction && (
    <button type="button" className="um-agent-icon-button" onClick={toolbarAction.onClick}
      aria-label={toolbarAction.label} title={toolbarAction.tooltip}>
      <toolbarAction.icon size={18} aria-hidden="true" />
    </button>
  );
  const exitProject = projectId !== null ? () => wrappedReset(false) : undefined;

  const fillPromptFromCard = (prompt: string) => {
    setInput(prompt);
    if (composerId) {
      const el = document.getElementById(composerId);
      if (el instanceof HTMLElement) el.focus();
    }
  };
  const renderedLandingShortcuts = typeof landingShortcuts === 'function'
    ? landingShortcuts({ fillPrompt: fillPromptFromCard })
    : landingShortcuts;

  const composerControls: ChatComposerControls = {
    input: {
      id: composerId, ref: nativeInputRef, rows: 1, value: input, 'aria-label': t('和{0}对话', { 0: botDisplayName }),
      onChange: event => { setInput(event.target.value); noteMentions.updateQuery(event.target.value, event.target.selectionStart); },
      onCompositionStart: () => setIsComposition(true), onCompositionEnd: () => setIsComposition(false),
      onKeyDown: event => {
        if (noteMentions.onKeyDown(event, isComposing)) return;
        if (shouldSend(event) && !isComposing && !event.nativeEvent.isComposing && canSend && input.trim()) {
          event.preventDefault();
          sendDraft();
        }
      },
      disabled: !bot || workbench?.canSend === false || (loading && usingStudyDraft),
    },
    setDraft: chat.setInput,
    renderCompact: (field, pending) => (
      <div ref={composerFrameRef} data-composer-focus onClick={focusComposerInput} data-tour={inputTourClass}
        className="um-agent-composer um-agent-compact-composer">
        {field ?? <textarea {...composerControls.input}
          placeholder={studyDraft?.placeholder ?? (workbench?.interactiveStage ? t('有疑问？随时问小宇…') : chatPlaceholder)}
          autoComplete="off" className="scrollbar-none" />}
        <fieldset className="um-agent-composer-actions flex items-center" disabled={pending}>
          {composerControls.actions}
        </fieldset>
      </div>
    ),
    panel: <>{queue}{noteMentions.panel}{quotaContact}</>,
    actions: <>{quotaIndicator}{compactSendButton}</>,
  };
  const renderComposer = showWorkbenchCanvas ? undefined : workbench?.renderComposer;
  const nativeComposer = <ComposerSlot controls={composerControls} render={renderComposer}>
    {composerControls.panel}
    <div ref={composerFrameRef} data-composer-focus onClick={focusComposerInput} data-tour={inputTourClass} className={cn('um-agent-composer um-agent-compact-composer', showLandingXiaoyu && 'um-agent-roomy-composer relative')}>
      {showLandingXiaoyu && <XiaoYuComposerMark />}
      <textarea {...composerControls.input} className="scrollbar-none"
        placeholder={personalLanding ? t('直接提问，或输入 @ 引用笔记') : chatPlaceholder} />
      <footer>{composerControls.actions}</footer>
    </div>
  </ComposerSlot>;
  const mobileComposer = mobileLayout && <div className="um-agent-mobile-dock">{nativeComposer}</div>;

  const mobileHeaderTitle = mobileLayout ? (
    projectControls.projects.length > 0 || selectedProjectName ? (
      <Popover open={projectPickerOpen} onOpenChange={open => { setProjectPickerOpen(open); if (!open) setProjectQuery(''); }}>
        <PopoverTrigger asChild>
          <button
            type="button"
            className="um-mobile-header-title um-m-header-switcher"
            aria-label={selectedProjectName ? t('切换项目，当前为{0}', { 0: selectedProjectName }) : t('切换学习项目')}
          >
            <span>{selectedProjectName || botDisplayName}</span>
            <CaretDown size={13} weight="regular" className="um-m-header-caret" />
          </button>
        </PopoverTrigger>
        <PopoverContent side="bottom" align="start" sideOffset={8} className="um-native-agent um-native-menu um-agent-project-picker um-agent-mobile-picker" aria-label={t('切换学习项目')} onCloseAutoFocus={event => { if (!mobileLayout) { event.preventDefault(); nativeInputRef.current?.focus(); } }}>
          <label className="um-agent-project-picker-search"><MagnifyingGlass size={16} /><input autoFocus aria-label={t('搜索项目')} placeholder={t('搜索项目')} value={projectQuery} onChange={event => setProjectQuery(event.target.value)} /></label>
          <div className="um-agent-project-picker-list" role="group" aria-label={t('切换学习项目')}>{projectControls.projects.filter(project => project.name.toLowerCase().includes(projectQuery.trim().toLowerCase())).map(project => <button key={project.id} aria-pressed={project.id === projectId} onClick={() => selectNewProject(project.id)}><Folder size={16} /><span>{project.name}</span>{project.id === projectId && <Check size={16} />}</button>)}</div>
          {!projectControls.projects.some(project => project.name.toLowerCase().includes(projectQuery.trim().toLowerCase())) && <p className="um-agent-project-picker-empty">{t('没有匹配的项目')}</p>}
          <button className="um-agent-project-picker-none" onClick={() => selectNewProject(null)}>{t('自由对话')}</button>
        </PopoverContent>
      </Popover>
    ) : (
      <span className="um-mobile-header-title um-agent-mobile-title">{botDisplayName}</span>
    )
  ) : undefined;

  const projectPicker = !mobileLayout && selectedProjectName ? <Popover open={projectPickerOpen} onOpenChange={open => { setProjectPickerOpen(open); if (!open) setProjectQuery(''); }}>
      <PopoverTrigger asChild><button className="um-agent-project-picker-trigger" aria-label={t('切换项目，当前为{0}', { 0: selectedProjectName })}>{selectedProjectName}</button></PopoverTrigger>
      <PopoverContent side="top" align="center" sideOffset={12} className="um-native-agent um-native-menu um-agent-project-picker" aria-label={t('切换学习项目')} onCloseAutoFocus={event => { event.preventDefault(); nativeInputRef.current?.focus(); }}>
        <label className="um-agent-project-picker-search"><MagnifyingGlass size={16} /><input autoFocus aria-label={t('搜索项目')} placeholder={t('搜索项目')} value={projectQuery} onChange={event => setProjectQuery(event.target.value)} /></label>
        <div className="um-agent-project-picker-list" role="group" aria-label={t('切换学习项目')}>{projectControls.projects.filter(project => project.name.toLowerCase().includes(projectQuery.trim().toLowerCase())).map(project => <button key={project.id} aria-pressed={project.id === projectId} onClick={() => selectNewProject(project.id)}><Folder size={16} /><span>{project.name}</span>{project.id === projectId && <Check size={16} />}</button>)}</div>
        {!projectControls.projects.some(project => project.name.toLowerCase().includes(projectQuery.trim().toLowerCase())) && <p className="um-agent-project-picker-empty">{t('没有匹配的项目')}</p>}
        <button className="um-agent-project-picker-none" onClick={() => selectNewProject(null)}>{t('自由对话')}</button>
      </PopoverContent>
    </Popover> : null;
  const projectTitle = projectPicker && <>{t('我们要在')} {projectPicker} {t('中做什么？')}</>;
  const content = workbench?.canvas;
  const canvas = typeof content === 'function'
    ? <ComposerSlot controls={composerControls} render={controls => content(projectPicker, controls)} /> : content;
  const projectOverview = showWorkbenchEmpty && !showWorkbenchStudy
    && workbench?.renderEmpty(text => { void doSend(text, false, { preserveDraft: true }); }, canSend);
  const nativeLanding = showNativeLanding && (
        <div className="um-agent-landing">
          <section className="um-agent-start" data-project={!!selectedProjectName} aria-label={t('开始对话')}>
            {mobileComposer ? (
              <div className="um-m-hero">
                {showWorkbenchLanding && <UniMindBrandMark size={44} />}
                {selectedProjectName && (
                  <div className="um-m-project-badge">
                    <Folder size={13} weight="regular" />
                    <span>{selectedProjectName}</span>
                  </div>
                )}
                <h2 className="um-agent-start-title">{contextPanel ? landingTitle : t('今天想学什么？')}</h2>
                {renderedLandingShortcuts}
              </div>
            ) : (
              <>
                <h2 className="um-agent-start-title">{projectTitle ?? (contextPanel ? landingTitle : personalLanding ? t('今天想学什么？') : t('我们要做些什么？'))}</h2>
                <div className="w-full max-w-[720px]">{nativeComposer}</div>
              </>
            )}
          </section>
          {projectOverview && <div className="mx-auto max-w-[740px] px-6 pb-5">{projectOverview}</div>}
        </div>
  );
  if (!showNativeLanding && !workbench && !hasConversation) {
    return (
      <TooltipProvider delayDuration={300}>
        <div className="h-full overflow-y-scroll um-motion-surface animate-in fade-in duration-[180ms] ease-out" style={{ scrollSnapType: 'y mandatory' }}>
          {/* 内层：恰好一屏高度，flex 居中输入框 */}
          <div className="h-full flex flex-col items-center justify-center px-4" style={{ scrollSnapAlign: 'start' }}>
            <div className="w-full max-w-2xl">
              <div className="space-y-2 mb-6">
                <div className="flex items-center gap-2.5">
                  <img src="/unimind_logo_small.png" alt="UniMind" className="h-7 w-7 rounded-lg shrink-0" />
                  <h1 className="text-3xl font-extrabold tracking-tight text-foreground/90">{landingTitle}</h1>
                </div>
                <p className="text-xs text-foreground/60">{landingDescription}</p>
              </div>

              <div data-tour={inputTourClass} className="bg-card rounded-2xl border border-border/50 shadow-lg overflow-hidden transition-all duration-[180ms] focus-within:border-primary/40 focus-within:ring-1 focus-within:ring-primary/20">
                <textarea
                  value={input}
                  onChange={e => setInput(e.target.value)}
                  onCompositionStart={() => setIsComposition(true)}
                  onCompositionEnd={() => setIsComposition(false)}
                  placeholder={placeholder}
                  autoComplete="off"
                  className="w-full bg-transparent border-none resize-none text-sm px-4 py-3 placeholder:text-muted-foreground/55 focus:outline-none min-h-[64px]"
                  disabled={!bot}
                />
                <div className="flex items-center justify-end gap-1.5 px-3 py-2">
                  <Popover open={skillOpen} onOpenChange={setSkillOpen}>
                    <Tooltip>
                      <TooltipTrigger asChild>
                        <PopoverTrigger asChild>
                          <button className={cn("p-1 rounded-md transition-colors", skillOpen ? "text-primary/60 bg-muted" : "text-muted-foreground/55 hover:text-foreground/65 hover:bg-muted/50")}>
                            <Lightbulb className="h-3.5 w-3.5" />
                          </button>
                        </PopoverTrigger>
                      </TooltipTrigger>
                      <TooltipContent side="top" className="text-[10px]">{skillTooltip}</TooltipContent>
                    </Tooltip>
                    <PopoverContent align="end" side="top" className="w-48 p-1 rounded-xl border-border/60 shadow-lg">
                      <div className="space-y-0.5">
                        {skills.map(skill => (
                          <button key={skill.label} onClick={() => handleSkillSelect(skill.prompt)}
                            className="w-full flex items-center gap-2 px-2.5 py-2 rounded-lg hover:bg-muted/60 transition-colors text-left">
                            <skill.icon className="h-3.5 w-3.5 shrink-0 text-muted-foreground/50" />
                            <span className="text-[12px] font-medium">{skill.label}</span>
                          </button>
                        ))}
                      </div>
                    </PopoverContent>
                  </Popover>
                  {toolbarAction && appearance !== 'native' && (
                    <Tooltip>
                      <TooltipTrigger asChild>
                        <button aria-label={toolbarAction.label} onClick={toolbarAction.onClick}
                          className="p-1 rounded-md text-muted-foreground/55 hover:text-foreground/65 hover:bg-muted/50 transition-colors">
                          <toolbarAction.icon className="h-3.5 w-3.5" />
                        </button>
                      </TooltipTrigger>
                      <TooltipContent side="top" className="text-[10px]">{toolbarAction.tooltip}</TooltipContent>
                    </Tooltip>
                  )}
                  <Button
                    onClick={() => doSend(input)}
                    disabled={!bot || !input.trim()}
                    size="icon"
                    className="rounded-lg h-8 w-8 bg-foreground text-background shadow-none um-motion-control active:scale-[0.98] transition-[color,background-color,border-color,opacity,transform,scale] duration-150 shrink-0 hover:opacity-90"
                  >
                    {loading && !input.trim() ? <Spinner className="h-3.5 w-3.5 animate-spin" /> : <PaperPlaneTilt className="h-3.5 w-3.5" />}
                  </Button>
                </div>
              </div>

              {sessions.length > 0 && (
                <div className="flex justify-center mt-6">
                  <Popover open={sessionOpen} onOpenChange={setSessionOpen}>
                    <PopoverTrigger asChild>
                      <button className="text-sm font-medium text-muted-foreground hover:text-foreground transition-colors flex items-center gap-1.5 rounded-full px-3 py-0.5 bg-muted/50 hover:bg-muted">
                        <ClockCounterClockwise className="h-3.5 w-3.5" />
                        {sessions.length} {t('个历史对话')}
                      </button>
                    </PopoverTrigger>
                    <PopoverContent align="start" side="top" className="w-72 p-1.5 rounded-lg border-border/60 shadow-lg max-h-64 overflow-y-auto">
                      <div className="space-y-0.5">
                        {[...sessions].reverse().map(session => (
                          <div key={session.id}
                            className="w-full flex items-start gap-1.5 px-2.5 py-2 rounded-md hover:bg-muted/50 transition-colors group">
                            <button onClick={() => wrappedLoadSession(session)}
                              className="flex-1 flex flex-col gap-0.5 text-left min-w-0">
                              <span className="text-[12px] font-medium truncate">{session.label}</span>
                              <span className="text-[10px] text-muted-foreground/50">
                                {session.messages.length} {t('条消息')}
                                {session.lastTime && ` · ${new Date(session.lastTime).toLocaleDateString(getLocale(), { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' })}`}
                              </span>
                            </button>
                            {onDeleteSession && (
                              <button onClick={(e) => { e.stopPropagation(); onDeleteSession(session); }}
                                className="shrink-0 mt-0.5 p-0.5 rounded opacity-0 group-hover:opacity-100 text-muted-foreground/40 hover:text-destructive transition-all">
                                <Trash className="h-2.5 w-2.5" />
                              </button>
                            )}
                          </div>
                        ))}
                      </div>
                    </PopoverContent>
                  </Popover>
                </div>
              )}

            </div>
          </div>

          {/* 卡片区：在内层外面，不受居中逻辑影响 */}
          {landingBanner && (
            <div ref={dashboardRef} className="w-full max-w-2xl mx-auto px-4 py-6 min-h-full flex flex-col justify-center" style={{ scrollSnapAlign: 'start' }}>
              {landingBanner}
            </div>
          )}
        </div>
      </TooltipProvider>
    );
  }

  // ── Chat state ──

  if (layout === 'inline' || (showNativeLanding && !workbench)) {
    const useMobileDock = !!mobileComposer && (!workbench || showWorkbenchLanding);
    const start = workbench?.hideBefore ? messages.findIndex(message => message.id === workbench.hideBefore) : 0;
    const visibleMessages = messages.filter((message, i) => i >= start && (message.role === 'user' || message.visible !== false));
    const toolGroups = new Map<string, AgentStep[]>();
    if (appearance === 'native') {
      for (const { toolStep: step } of visibleMessages) {
        if (!step) continue;
        const key = toolStepGroupKey(step);
        if (!key) continue;
        const group = toolGroups.get(key);
        if (group) group.push(step);
        else toolGroups.set(key, [step]);
      }
    }
    const items: React.ReactNode[] = [];
    const liveStart = loading
      ? visibleMessages.reduce((last, message, i) => message.role === 'user' ? i : last, 0)
      : visibleMessages.length;
    let steps: React.ReactNode[] = [];
    const flushSteps = () => {
      if (!steps.length) return;
      items.push(<details key={`steps-${items.length}`} className="group text-[13px] text-[var(--um-color-text-muted)]">
        <summary className="flex w-fit cursor-pointer list-none items-center gap-1 hover:text-[var(--um-color-text)] [&::-webkit-details-marker]:hidden">
          {t('已完成 {0} 个步骤', { 0: steps.length })}
          <CaretDown size={12} aria-hidden className="group-open:rotate-180" />
        </summary>
        <div className="mt-1 space-y-1">{steps}</div>
      </details>);
      steps = [];
    };
    // 实时图表来自独立工具步骤，历史图表随正文返回。只在本轮回答中合并，保留纯卡片消息。
    let cards: React.ReactNode[] = [];
    for (const [i, msg] of visibleMessages.entries()) {
      const key = msg._id || i;
      if (msg.role === 'user' || msg.content || i >= liveStart || msg.toolStep?.status === 'failed') flushSteps();
      if (msg.role === 'user' && cards.length) {
        items.push(...cards);
        cards = [];
      }
      const step = msg.toolStep;
      if (step) {
        const visuals = step.visuals?.length ? step.visuals : (step.visual ? [step.visual] : []);
        const showVisuals = msg.role !== 'user' && step.status === 'succeeded' && visuals.length > 0;
        if (!showVisuals && step.status === 'succeeded' &&
          (step.name === 'quick_generate' || step.name === 'bulk_generate_questions' || step.name === 'render_visual' && !step.visual)) continue;
        const group = toolGroups.get(toolStepGroupKey(step));
        const target = appearance === 'native' && i < liveStart && step.status === 'succeeded' && !group?.some(row => row.status !== 'succeeded') ? steps : items;
        if (group) {
          if (group[0] === step) target.push(<ToolStepGroup key={key} steps={group} live={step.run_id === taskList?.run_id} />);
          continue;
        }
        if (!showVisuals || appearance === 'native' && step.name !== 'render_visual') {
          target.push(<ToolStepMessage key={`${key}-step`} step={step} index={i} statusLine={appearance === 'native'} live={!!msg._id && step.run_id === taskList?.run_id} />);
        }
        if (!showVisuals) continue;
        visuals.forEach((visual, index) => cards.push(
          <InlineVisualCard key={`${key}-visual-${index}`} visual={visual as VisualData} index={i} />,
        ));
      }
      if (msg.role === 'assistant' && Array.isArray(msg.metadata?.dsh_cards)) {
        const tools = msg.metadata.dsh_cards as DshCard[];
        tools.forEach((card, index) => cards.push(<DshToolCard key={`${key}-card-${index}`} card={card} />));
        if (showWorkbenchStudy && !studyDraft && workbench?.interactiveStage && tools.some(card => card.type === 'learning_experiment')) {
          cards.push(<button key={`${key}-back`} type="button" className="um-agent-button inline-flex items-center gap-1 text-sm" onClick={scrollToStart}>
            <ArrowUp size={14} aria-hidden="true" />{t('回到本幕')}
          </button>);
        }
      }
      if (!msg.content && cards.length) continue;
      items.push(<ChatBubble generatedImages graphDrag={sidebarChat} native={appearance === 'native'} key={key} msg={showWorkbenchStudy ? lessonMessageForDisplay(msg) : msg}
        isUser={msg.role === 'user'} index={i} streaming={msg.streaming} markdownComponents={markdownComponents}>
        {!msg.streaming && cards.length > 0 && cards}
      </ChatBubble>);
      cards = [];
    }
    flushSteps();
    if (!loading) items.push(...cards);
    const inlineMessages = (
      <div ref={showWorkbenchStudy ? studyMessagesRef : undefined} className={cn('max-w-[740px] mx-auto px-6 py-5', appearance === 'native' ? 'um-agent-message-list' : 'space-y-4',
        showWorkbenchStudy && 'um-zen-message-list empty:hidden')}>
        {projectOverview}
        {items}
        {appearance === 'native' && waitingForReply && (
          <ThinkingStatus key={conversationId} thinkingStage={thinkingStage} quiet={!!taskList?.items.length} />
        )}
        {appearance !== 'native' && loading && (
          <ChatBubble msg={{ role: 'assistant', content: '' }} isUser={false} isThinking index={messages.length} />
        )}
      </div>
    );
    const inlineChat = <>
          {contextPanel?.({ bot, conversationId })}

          <div className={cn("flex-1 min-w-0 flex flex-col bg-white", appearance === 'native' && 'um-agent-chat-body')}>
          {/* Header */}
          <div className={cn("shrink-0 px-4 pt-3 pb-2 flex items-center gap-2.5 border-b border-border/30", appearance === 'native' && 'um-agent-legacy-header')}>
            <div className="h-7 w-7 rounded-full bg-gradient-to-br from-primary to-primary/60 flex items-center justify-center shrink-0">
              <Sparkle className="h-3.5 w-3.5 text-primary-foreground" />
            </div>
            <span className="text-sm font-bold text-foreground flex-1 truncate">
              {conversationTitle || botDisplayName}
            </span>
            {/* 没有侧栏时保留 popover 会话切换（工作台） */}
            {!sidebar && sessions.length > 1 && (
              <Popover open={sessionOpen} onOpenChange={setSessionOpen}>
                <PopoverTrigger asChild>
                  <button className="text-[11px] font-medium text-muted-foreground hover:text-foreground transition-colors shrink-0 rounded-full px-2.5 py-0.5 bg-muted/50 hover:bg-muted">
                    {sessions.length} {t('个对话')}
                  </button>
                </PopoverTrigger>
                <PopoverContent align="start" side="bottom" className="w-56 p-1 rounded-lg border-border/60 shadow-lg max-h-52 overflow-y-auto">
                  <div className="space-y-0.5">
                    {[...sessions].reverse().map(session => (
                      <div key={session.id}
                        className={cn("w-full flex items-start gap-1 px-2 py-1.5 rounded-md transition-colors group", session.id === activeSessionId ? "bg-muted/50" : "hover:bg-muted/50")}>
                        <button onClick={() => { wrappedLoadSession(session); }}
                          className="flex-1 flex flex-col gap-0.5 text-left min-w-0">
                          <span className="text-[11px] font-medium truncate">{session.label}</span>
                          <span className="text-[10px] text-muted-foreground/55">
                            {session.messages.length} {t('条消息')}
                            {session.lastTime && ` · ${new Date(session.lastTime).toLocaleDateString(getLocale(), { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' })}`}
                          </span>
                        </button>
                        {onDeleteSession && session.id !== activeSessionId && (
                          <button onClick={(e) => { e.stopPropagation(); onDeleteSession(session); }}
                            className="shrink-0 mt-0.5 p-0.5 rounded opacity-0 group-hover:opacity-100 text-muted-foreground/40 hover:text-destructive transition-all">
                            <Trash className="h-2.5 w-2.5" />
                          </button>
                        )}
                      </div>
                    ))}
                  </div>
                </PopoverContent>
              </Popover>
            )}
            <button onClick={() => wrappedReset()}
              className="shrink-0 rounded-full px-3 py-1 text-[11px] font-medium bg-muted/60 hover:bg-muted text-muted-foreground hover:text-foreground transition-colors flex items-center gap-1">
              <Plus className="h-3 w-3" />
              {t('新对话')}
            </button>
          </div>

          {/* Messages — 内联视觉卡片 */}
          <AgentReplyContext.Provider value={{ onReply: onActionReply, projectId, conversationId }}>
            <div className="relative flex min-h-0 flex-1 flex-col">
            <div key={showWorkbenchStudy ? 'study' : showWorkbenchEmpty ? conversationId : 'timeline'} ref={showWorkbenchStudy ? bindStudyScrollPane : showWorkbenchEmpty ? undefined : bindScrollPane}
              tabIndex={-1} className="um-agent-scroll flex-1 overflow-y-auto min-h-0">
              {showWorkbenchStudy ? workbench?.renderStudy?.(text => {
                followNextReply();
                void doSend(text, false, { preserveDraft: true });
              }, canSend, workbench?.closedBook ? null : inlineMessages) : inlineMessages}
            </div>
            {hasNativeTimeline && awayFromLatestConversation === conversationId && (
              <button type="button" className="um-agent-latest-reply" data-generating={loading}
                aria-label={loading ? t('正在生成，跳到最新回复') : t('跳到最新回复')} onClick={jumpToLatestReply}>
                {loading && <ThinkingSphere />}
                <ArrowDown size={14} weight="bold" className="um-agent-latest-arrow" aria-hidden="true" />
              </button>
            )}
            </div>
          </AgentReplyContext.Provider>

          {/* Input */}
          {!useMobileDock && !workbench?.closedBook && <div className={cn("shrink-0 px-6 pb-4 pt-2", appearance === 'native' && 'um-agent-chat-input',
            showWorkbenchStudy && 'um-zen-composer')}>
            <div className="mx-auto max-w-[720px]">
              <ComposerSlot controls={composerControls} render={renderComposer}>
              {compactComposer ? <>{composerControls.panel}{composerControls.renderCompact()}</> : <>
              <div data-composer-focus onClick={focusComposerInput} data-tour={inputTourClass} className={'rounded-2xl border border-border bg-white shadow-[0_2px_12px_rgba(0,0,0,0.06),0_0_0_1px_rgba(0,0,0,0.02)] overflow-hidden focus-within:border-primary/40 focus-within:ring-1 focus-within:ring-primary/20 transition-all'}>
                {queue}
                {noteMentions.panel}
                <textarea {...composerControls.input}
                  placeholder={studyDraft?.placeholder ?? (workbench?.interactiveStage ? t('有疑问？随时问小宇…') : chatPlaceholder)}
                  autoComplete="off"
                  className="w-full bg-transparent border-none resize-none text-sm px-4 py-2 placeholder:text-muted-foreground/55 focus:outline-none min-h-[36px]"
                />
                <div className="um-agent-composer-actions flex items-center justify-end gap-1.5 px-2.5 py-1.5">
                  <Popover open={skillOpen} onOpenChange={setSkillOpen}>
                    <Tooltip>
                      <TooltipTrigger asChild>
                        <PopoverTrigger asChild>
                          <button aria-label={t('快捷任务')} className={cn("p-1.5 rounded-lg transition-colors", skillOpen ? "text-primary/60" : "text-muted-foreground/55 hover:text-foreground/70 hover:bg-muted")}>
                            <Plus className="h-4 w-4" />
                          </button>
                        </PopoverTrigger>
                      </TooltipTrigger>
                      <TooltipContent side="top" className="text-[10px]">{skillTooltip}</TooltipContent>
                    </Tooltip>
                    <PopoverContent align="start" side="top" className={cn("w-48 p-1 rounded-xl border-border/60 shadow-lg", appearance === 'native' && 'um-native-menu')}>
                      <div className="space-y-0.5">
                        {skills.map(skill => (
                          <button key={skill.label} onClick={() => handleSkillSelect(skill.prompt)}
                            className="w-full flex items-center gap-2 px-2.5 py-2 rounded-lg hover:bg-muted/60 transition-colors text-left">
                            <skill.icon className="h-3.5 w-3.5 shrink-0 text-muted-foreground/50" />
                            <span className="text-[12px] font-medium">{skill.label}</span>
                          </button>
                        ))}
                      </div>
                    </PopoverContent>
                  </Popover>
                  {toolbarAction && appearance !== 'native' && (
                    <Tooltip>
                      <TooltipTrigger asChild>
                        <button aria-label={toolbarAction.label} onClick={toolbarAction.onClick}
                          className="p-1.5 rounded-lg text-muted-foreground/55 hover:text-foreground/70 hover:bg-muted transition-colors">
                          <toolbarAction.icon className="h-3.5 w-3.5" />
                        </button>
                      </TooltipTrigger>
                      <TooltipContent side="top" className="text-[10px]">{toolbarAction.tooltip}</TooltipContent>
                    </Tooltip>
                  )}
                  <div className="flex-1" />
                  <Button aria-label={t('发送消息')} onClick={sendDraft} disabled={!canSend || !input.trim()} size="icon"
                    className="um-agent-send rounded-full h-9 w-9 bg-primary text-primary-foreground shadow-none um-motion-control active:scale-[0.98] transition-[color,background-color,border-color,opacity,transform,scale] duration-150 shrink-0 hover:opacity-90">
                    {loading && !input.trim() ? <Spinner className="h-4 w-4 animate-spin" /> : <ArrowUp className="h-4 w-4" />}
                  </Button>
                </div>
              </div>
              {quotaContact}
              </>}
              </ComposerSlot>
            </div>
          </div>}
          </div>
    </>;
    return (
      <TooltipProvider delayDuration={300}>
        <NativeAgentShell mobileHeaderTitle={mobileHeaderTitle} composer={useMobileDock ? mobileComposer : undefined} workspace={sidebarChat
            ? { active: true, activity: canvas, header: null, preserveSidebar: true } : workspace} native={appearance === 'native'} sidebar={sessionDirectory}
          directoryInitiallyCollapsed={!!workbench}
          onExitProject={exitProject}
          label={botDisplayName} action={nativeToolbarAction}
          title={(workbench || showNativeLanding ? selectedProjectName : undefined) || conversationTitle || t(workbench ? '项目' : '新对话')}>
          {workbench ? (sidebarChat ? null : canvas) ?? <section className={cn('um-wb-chat relative', showWorkbenchStudy && 'um-zen-view-enter-study',
            workbench.interactiveStage && 'um-stage-focus')}
            onDragStart={event => {
              const selection = window.getSelection();
              if (selection && !selection.isCollapsed && event.currentTarget.contains(selection.anchorNode)) {
                event.dataTransfer.setData('application/x-unimind-excerpt', selection.toString());
              }
            }}
            onPointerDown={workbench.onExcerptPointerDown}
            aria-label={t('项目对话')}>{(!sidebarChat || workbench.graphContext) && workbench.chatHeader}{showWorkbenchLanding ? nativeLanding : inlineChat}
            {workbench.excerptCanvas}
          </section>
            : showNativeLanding ? <>{contextPanel?.({ bot, conversationId })}{nativeLanding}</> : inlineChat}
        </NativeAgentShell>
      </TooltipProvider>
    );
  }

  // split mode
  return (
    <TooltipProvider delayDuration={300}>
      <div className="h-full flex um-motion-surface animate-in fade-in duration-[180ms] ease-out">
        {renderRightPanel && (
          <div className="flex-1 min-w-0 h-full" style={{ minWidth: '55%' }}>
            {renderRightPanel({
              bot: bot!,
              messages,
              loading,
              conversationId,
              visual,
              setVisual,
              handleRefreshSessions,
              doSend,
              setSessions,
              groupIntoSessions,
            })}
          </div>
        )}

        <div
          className={cn("shrink-0 flex flex-col h-full border-l border-border/60 bg-card hidden md:flex relative shadow-[-2px_0_12px_rgba(0,0,0,0.04)]", dragging && "select-none")}
          style={{ width: chatWidth }}
        >
          <div className="absolute left-0 top-0 bottom-0 w-1.5 cursor-col-resize group z-10" onMouseDown={handleDragStart}>
            <div className="w-px h-full bg-border/0 group-hover:bg-primary/30 transition-colors mx-auto" />
          </div>

          <div className="shrink-0 px-4 pt-3 pb-2 flex items-center gap-2.5 border-b border-border/30">
            {conversationTitle ? (
              <span className="text-xs text-foreground/70 flex-1 truncate">{conversationTitle}</span>
            ) : (
              <div className="h-7 w-7 rounded-full bg-gradient-to-br from-primary to-primary/60 flex items-center justify-center shrink-0">
                <Sparkle className="h-3.5 w-3.5 text-primary-foreground" />
              </div>
            )}
            {sessions.length > 1 && (
              <Popover open={sessionOpen} onOpenChange={setSessionOpen}>
                <PopoverTrigger asChild>
                  <button className="text-[11px] font-medium text-muted-foreground hover:text-foreground transition-colors shrink-0 rounded-full px-2.5 py-0.5 bg-muted/50 hover:bg-muted">
                    {sessions.length} {t('个对话')}
                  </button>
                </PopoverTrigger>
                <PopoverContent align="start" side="bottom" className="w-56 p-1 rounded-lg border-border/60 shadow-lg max-h-52 overflow-y-auto">
                  <div className="space-y-0.5">
                    {[...sessions].reverse().map(session => (
                      <div key={session.id}
                        className={cn("w-full flex items-start gap-1 px-2 py-1.5 rounded-md transition-colors group", session.id === activeSessionId ? "bg-muted/50" : "hover:bg-muted/50")}>
                        <button onClick={() => { wrappedLoadSession(session); }}
                          className="flex-1 flex flex-col gap-0.5 text-left min-w-0">
                          <span className="text-[11px] font-medium truncate">{session.label}</span>
                          <span className="text-[10px] text-muted-foreground/55">
                            {session.messages.length} {t('条消息')}
                            {session.lastTime && ` · ${new Date(session.lastTime).toLocaleDateString(getLocale(), { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' })}`}
                          </span>
                        </button>
                        {onDeleteSession && session.id !== activeSessionId && (
                          <button onClick={(e) => { e.stopPropagation(); onDeleteSession(session); }}
                            className="shrink-0 mt-0.5 p-0.5 rounded opacity-0 group-hover:opacity-100 text-muted-foreground/40 hover:text-destructive transition-all">
                            <Trash className="h-2.5 w-2.5" />
                          </button>
                        )}
                      </div>
                    ))}
                  </div>
                </PopoverContent>
              </Popover>
            )}
            <Button variant="ghost" size="sm" onClick={() => wrappedReset()}
              className="rounded text-muted-foreground/40 hover:text-foreground/60 gap-0.5 px-1.5 h-5 shrink-0">
              <ArrowCounterClockwise className="h-2.5 w-2.5" />
              <span className="text-[9px] font-medium">{t('新对话')}</span>
            </Button>
          </div>

          <div ref={bindScrollPane} className="um-agent-scroll flex-1 overflow-y-auto min-h-0">
            <div className="p-2.5 space-y-3">
              {messages.filter(m => m.role === 'user' || m.visible !== false).map((msg, i) => (
                msg.toolStep ? (
                  <ToolStepMessage key={msg._id || i} step={msg.toolStep} index={i} />
                ) : (
                  <ChatBubble generatedImages key={msg._id || i} msg={msg} isUser={msg.role === 'user'} index={i} compact streaming={msg.streaming} markdownComponents={markdownComponents} />
                )
              ))}
              {loading && (
                <ChatBubble msg={{ role: 'assistant', content: '' }} isUser={false} isThinking index={messages.length} compact />
              )}
            </div>
          </div>

          <div className="shrink-0 px-3 pb-3 pt-2">
            {queue}
            <div className="rounded-2xl border border-border bg-white shadow-[0_2px_12px_rgba(0,0,0,0.06),0_0_0_1px_rgba(0,0,0,0.02)] overflow-hidden focus-within:border-primary/40 focus-within:ring-1 focus-within:ring-primary/20 transition-all">
              <textarea
                value={input}
                onChange={e => setInput(e.target.value)}
                onCompositionStart={() => setIsComposition(true)}
                onCompositionEnd={() => setIsComposition(false)}
                onKeyDown={e => { if (shouldSend(e) && !isComposing && !e.nativeEvent.isComposing && input.trim()) { e.preventDefault(); doSend(input); } }}
                placeholder={chatPlaceholder}
                autoComplete="off"
                className="w-full bg-transparent border-none resize-none text-sm px-4 py-3 placeholder:text-muted-foreground/45 focus:outline-none min-h-[80px]"
                disabled={!bot}
              />
              <div className="flex items-center gap-1.5 px-3 py-2 border-t border-border/30">
                <Popover open={skillOpen} onOpenChange={setSkillOpen}>
                  <Tooltip>
                    <TooltipTrigger asChild>
                      <PopoverTrigger asChild>
                        <button className={cn("p-1.5 rounded-lg transition-colors", skillOpen ? "text-primary/60" : "text-muted-foreground/50 hover:text-foreground/70 hover:bg-muted")}>
                          <Lightbulb className="h-3.5 w-3.5" />
                        </button>
                      </PopoverTrigger>
                    </TooltipTrigger>
                    <TooltipContent side="top" className="text-[10px]">{skillTooltip}</TooltipContent>
                  </Tooltip>
                  <PopoverContent align="start" side="top" className="w-48 p-1 rounded-xl border-border/60 shadow-lg">
                    <div className="space-y-0.5">
                      {skills.map(skill => (
                        <button key={skill.label} onClick={() => handleSkillSelect(skill.prompt)}
                          className="w-full flex items-center gap-2 px-2.5 py-2 rounded-lg hover:bg-muted/60 transition-colors text-left">
                          <skill.icon className="h-3.5 w-3.5 shrink-0 text-muted-foreground/50" />
                          <span className="text-[12px] font-medium">{skill.label}</span>
                        </button>
                      ))}
                    </div>
                  </PopoverContent>
                </Popover>
                {toolbarAction && appearance !== 'native' && (
                  <Tooltip>
                    <TooltipTrigger asChild>
                      <button aria-label={toolbarAction.label} onClick={toolbarAction.onClick}
                        className="p-1.5 rounded-lg text-muted-foreground/50 hover:text-foreground/70 hover:bg-muted transition-colors">
                        <toolbarAction.icon className="h-3.5 w-3.5" />
                      </button>
                    </TooltipTrigger>
                    <TooltipContent side="top" className="text-[10px]">{toolbarAction.tooltip}</TooltipContent>
                  </Tooltip>
                )}
                <div className="flex-1" />
                <Button onClick={() => doSend(input)} disabled={!bot || !input.trim()} size="icon"
                  className="rounded-xl h-9 w-9 bg-foreground text-background shadow-none um-motion-control active:scale-[0.98] transition-[color,background-color,border-color,opacity,transform,scale] duration-150 shrink-0 hover:opacity-90">
                  {loading && !input.trim() ? <Spinner className="h-4 w-4 animate-spin" /> : <PaperPlaneTilt className="h-4 w-4" />}
                </Button>
              </div>
            </div>
          </div>
        </div>
      </div>
    </TooltipProvider>
  );
}
