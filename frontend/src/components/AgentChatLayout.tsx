import { toast } from 'sonner';
import { flushSync } from 'react-dom';
import { Link, useSearchParams } from 'react-router-dom';
import { ChatBranch, ChatConcept, ExcerptActions, type Excerpt } from './ChatBranch';
import { useChatMaterials } from '@/hooks/useChatMaterials';
import type { Origin } from './ChatMaterials';
import { QueuedMessages } from '@/components/QueuedMessages';
import { focusComposerInput } from '@/lib/composerFocus';
import { getLocale, t, useLocale } from '@/i18n';
import { UniMindBrandMark } from '@/components/MobileNavPrimitives';
import { XiaoYuComposerMark } from '@/components/XiaoYuComposerMark';
import { recoveryScope, saveTabDraft, tabDraft } from '@/lib/conversationRecovery';
import { useAuthStore } from '@/store/useAuthStore';
import { activeWorkspace } from '@/lib/activeWorkspace';
import { useNoteMentions } from '@/pages/notes/useNoteMentions';
import React, { useState, useEffect, useLayoutEffect, useRef, useCallback, useMemo } from 'react';
import { useSystemStore } from '@/store/useSystemStore';
import { Button } from '@/components/ui/button';
import { Portal as TooltipPortal } from '@radix-ui/react-tooltip';
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from '@/components/ui/tooltip';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';
import { ArrowLeft, PaperPlaneTilt, Spinner, Stop, Queue, ArrowCounterClockwise, Lightbulb, ClockCounterClockwise, Trash, Sparkle, Plus, ArrowUp, ArrowDown, MagnifyingGlass, Folder, Check, CaretDown, PencilSimpleLine } from '@phosphor-icons/react';
import api from '@/lib/api';
import { MOTION_SPRING, prefersReducedMotion } from '@/lib/motion';
import { useIsMobile } from '@/lib/useIsMobile';
import { cn } from '@/lib/utils';
import { useTypewriter } from '@/hooks/useTypewriter';
import { highlightExcerpt, locateExcerpt, saveChatExcerpts } from '@/lib/chatExcerpts';
import ChatBubble from '@/components/ChatBubble';
import { ThinkingSphere } from '@/components/ThinkingSphere';
import { ToolStepGroup, ToolStepMessage } from '@/components/AgentStepCard';
import type { LearningWorkspace } from './LearningWorkspace';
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
import { useMessageSelection } from '@/components/useMessageSelection';
import { AgentReplyContext, taskCardLink } from '@/pages/xiaoyu/visuals/agentReplyContext';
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
  mobileLearning?: LearningWorkspace;
  mobileLearningAction?: React.ReactNode;
  landingShortcuts?: (loadSession: (session: ConversationSession) => void) => React.ReactNode;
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
    canSend: boolean;
    hasGraph?: boolean;
    onExcerptPointerDown?: React.PointerEventHandler<HTMLElement>;
    excerptCanvas?: React.ReactNode;
    sidebarChat?: boolean;
    graphContext?: string;
    canvas?: React.ReactNode | ((projectTitle: React.ReactNode, controls: ChatComposerControls) => React.ReactNode);
    renderComposer?: (controls: ChatComposerControls) => React.ReactNode;
    scope?: { excerpt?: { passage?: import('@/types/workbench').SourcePassage; image?: string }; sources: { id: string; title: string }[]; valid: boolean; remove: (id: string) => void; restore: () => void };
    onDraftSent?: () => void;
    mobileLesson?: { title: string; onBack: () => void };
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
    projectFiles: File[];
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
      return t('正在理解问题…');
    case 'tools':
      return t('正在处理…');
    case 'reasoning':
      return t('正在分析…');
    case 'responding':
      return t('正在整理回答…');
  }
}

function ThinkingStatus({ thinkingStage }: { thinkingStage: ThinkingStage | null }) {
  useLocale();
  const stage = thinkingStage ?? 'exploring';

  return (
    <div className="um-agent-thinking-status" role="status" aria-live="polite">
      <ThinkingSphere />
      <span>{thinkingStageLabel(stage)}</span>
    </div>
  );
}

// ── Component ──

export default function AgentChatLayout(props: AgentChatLayoutProps) {
  useLocale();
  const isMobile = useIsMobile();
  const sendShortcut = useSystemStore(state => state.sendShortcut);
  const shouldSend = (event: React.KeyboardEvent<HTMLTextAreaElement>) => event.key === 'Enter' && !event.shiftKey
    && (sendShortcut === 'enter' || event.ctrlKey || event.metaKey);
  const {
    skills, typewriterWords, chatPlaceholder,
    landingTitle, landingDescription, landingShortcuts, mobileLearning, mobileLearningAction, skillTooltip = t('技能'),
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

  const mobileLayout = isMobile && appearance === 'native';
  const setPageHeader = useSystemStore(state => state.setPageHeader);
  const [visual, setVisual] = useState<VisualData | VisualData[] | null>(null);
  const pendingVisualsRef = useRef<VisualData[]>([]);
  const dashboardRef = useRef<HTMLDivElement>(null);
  const nativeInputRef = useRef<HTMLTextAreaElement>(null);
  const noteMentionsRef = useRef<ReturnType<typeof useNoteMentions> | null>(null);
  const { chat, activate, setPageHooks, unreadIds, openProject } = useXiaoYuChat();
  const removeUnread = useChatUnreadStore(state => state.remove);
  const [projectPickerOpen, setProjectPickerOpen] = useState<'header' | 'title' | null>(null);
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

  const {
    bot, messages, loading, waitingForReply, thinkingStage, queuedTexts, generatingIds, isComposing, initialized, skillOpen,
    sessions, activeSessionId, sessionOpen, chatWidth, dragging, hasConversation, conversationId, taskList,
    scrollRef, bindScrollPane, getLatestScrollTop, smoothTarget, setReadingBranch, followNextReply, scrollToLatest, projectId, setProjectId,
    setSkillOpen, setSessionOpen, setIsComposition, setSessions,
    handleDragStart, handleLoadSession, handleRefreshSessions, handleDeleteSession, handleUpdateSession, handleReset,
    handleSkillSelect, groupIntoSessions, doSend, recoverMissingConversation,
  } = chat;

  useEffect(() => { activate(); }, [activate]);

  const sidebarChat = !!workbench?.sidebarChat;
  const showWorkbenchCanvas = !!workbench?.canvas;
  const showWorkbenchEmpty = !!workbench && messages.length === 0;
  const [reviewing, setReviewing] = useState<number>();
  const verifyId = workbench?.hideBefore;
  const start = verifyId ? messages.findIndex(message => message.id === verifyId) : 0;
  const visibleMessages = messages.filter((message, i) => (reviewing === verifyId || i >= start) && (message.role === 'user' ? !message.metadata?.practice_followup : message.visible !== false));
  const { selection, bar: selectionBar, exitOnBlank } = useMessageSelection(conversationId,
    workbench ? visibleMessages.map(lessonMessageForDisplay) : visibleMessages, loading ? undefined : chat.deleteMessages,
    rows => saveChatExcerpts(conversationId, projectId, rows));
  const showWorkbenchLanding = appearance === 'native' && showWorkbenchEmpty && !hasConversation && !showWorkbenchCanvas;
  const showNativeLanding = appearance === 'native' && !hasConversation && (!workbench || showWorkbenchLanding);
  const showLandingXiaoyu = !isMobile && appearance === 'native' && !hasConversation
    && (showWorkbenchLanding || (!workbench && projectId === null && activeWorkspace() === 'personal'));
  const personalLanding = showLandingXiaoyu && !workbench && !contextPanel;
  const { input, setInput } = chat;
  const [params, setParams] = useSearchParams();
  const [branch, setBranch] = useState<{ excerpt: Excerpt; explain: boolean; scroll: number }>();
  const userId = useAuthStore(state => state.user?.id);
  const draftKey = userId && bot ? recoveryScope(userId, bot.id) + ':' + conversationId : '';
  const studyRequest = messages.length >= 2 && enableNoteMentions && !projectId && !loading && !branch && messages.at(-1)?.role === 'assistant'
    && messages.findIndex(row => row.role === 'user' && /(?:想|要|希望|打算|请|帮我).{0,16}(?:系统地?学|学习计划|学习路线|从零学)/.test(row.content)) === messages.length - 2;
  const editKey = draftKey && draftKey + ':edit';
  const [edit, updateEdit] = useState<Origin>();
  const setEdit = (value?: Origin) => { updateEdit(value); saveTabDraft(editKey, value); };
  const [jump, setJump] = useState<{ id: number; conversation: string; quote?: string }>();
  useLayoutEffect(() => {
    setReadingBranch(!!branch);
    return () => setReadingBranch(false);
  }, [branch, setReadingBranch]);
  useEffect(() => {
    const id = Number(params.get('message'));
    if (!id || params.has('conversation') || params.has('project') || !messages.some(row => row.id === id)) return;
    const frame = requestAnimationFrame(() => {
      setJump({ id, conversation: conversationId });
      const next = new URLSearchParams(params);
      next.delete('message');
      setParams(next, { replace: true });
    });
    return () => cancelAnimationFrame(frame);
  }, [params, setParams, conversationId, messages]);
  const [loadedEditKey, setLoadedEditKey] = useState('');
  if (loadedEditKey !== editKey) {
    setLoadedEditKey(editKey);
    updateEdit(tabDraft<Origin | undefined>(editKey, undefined));
    setBranch(undefined);
  }
  useLayoutEffect(() => {
    if (!jump || jump.conversation !== conversationId) return;
    const target = scrollRef.current?.querySelector<HTMLElement>('[data-message-key="' + jump.id + '"]');
    if (!target) return;
    queueMicrotask(() => setJump(current => current === jump ? undefined : current));
    if (jump.quote && locateExcerpt(target, jump.quote)) return;
    target.scrollIntoView({ block: 'center' });
    if (!prefersReducedMotion()) target.animate([{ backgroundColor: 'var(--um-color-selected)' }, { backgroundColor: 'transparent' }], 1500);
  }, [jump, messages, conversationId, scrollRef]);
  const closeBranch = () => {
    if (!branch) return;
    setBranch(undefined);
    const pane = scrollRef.current;
    const range = branch.excerpt.range;
    requestAnimationFrame(() => {
      if (pane) pane.scrollTop = branch.scroll;
      highlightExcerpt(range);
    });
    void chat.handleRefreshSessions();
  };

  const hasNativeTimeline = initialized && appearance === 'native' && layout === 'inline' && (!showWorkbenchCanvas || sidebarChat)
    && messages.length > 0 && (hasConversation || !!workbench);
  const timelineInSidebar = sidebarChat || !!workspace?.active;
  useEffect(() => {
    const pane = scrollRef.current;
    if (!hasNativeTimeline || !pane) return;
    const update = () => {
      if (!pane.clientHeight) return;
      const distance = getLatestScrollTop() - pane.scrollTop;
      setAwayFromLatestConversation(smoothTarget.current === undefined && distance >= CHAT_FOLLOW_DISTANCE ? conversationId : null);
    };
    const observer = new ResizeObserver(update);
    observer.observe(pane);
    if (pane.firstElementChild) observer.observe(pane.firstElementChild);
    pane.addEventListener('scroll', update, { passive: true });
    return () => {
      observer.disconnect();
      pane.removeEventListener('scroll', update);
    };
  }, [hasNativeTimeline, timelineInSidebar, conversationId, scrollRef, getLatestScrollTop, smoothTarget]);

  const jumpToLatestReply = () => {
    const pane = scrollRef.current;
    if (!pane) return;
    pane.focus({ preventScroll: true });
    scrollToLatest(prefersReducedMotion() || (loading && !mobileLayout) ? 'instant' : 'smooth');
  };

  useLayoutEffect(() => {
    setPageHooks({
      beforeSend: async () => { await beforeSend?.(); await noteMentionsRef.current?.beforeSend(); },
      getExtraPayload: () => ({ ...getExtraPayload?.(), ...(mobileLayout && { inline_learning: true }), ...(enableNoteMentions ? noteMentionsRef.current?.payload() : {}) }),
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
  }, [setPageHooks, beforeSend, getExtraPayload, mobileLayout, enableNoteMentions, onDone, handleRefreshSessions, extractVisualFromStep, onQuestionsGenerated]);

  const previousConversationRef = useRef<string | null>(null);
  useEffect(() => {
    if (previousConversationRef.current === conversationId) return;
    previousConversationRef.current = conversationId;
    const last = [...messages].reverse().find(message => message.metadata?.all_visuals?.length || message.metadata?.visual);
    const restored = last?.metadata?.all_visuals?.length ? last.metadata.all_visuals : last?.metadata?.visual;
    setVisual(restored ? restored as VisualData | VisualData[] : null);
  }, [conversationId, messages]);

  const noteMentions = useNoteMentions({
    draftKey, enabled: enableNoteMentions, disabled: false, botId: bot?.id, conversationId,
    input, setInput, textareaRef: nativeInputRef, onMissingConversation: recoverMissingConversation,
  });
  useLayoutEffect(() => { noteMentionsRef.current = noteMentions; }, [noteMentions]);
  const materials = useChatMaterials(draftKey, mobileLayout, () => {
    const value = input + (input && !/\s$/.test(input) ? ' @' : '@');
    setInput(value);
    noteMentions.updateQuery(value, value.length);
    nativeInputRef.current?.focus();
  });
  const projectControls = useConversationProjects(appearance === 'native', projectId, setProjectId, setSessions, openProject, workbench?.hasGraph);
  const selectedProjectName = projectControls.projects.find(project => project.id === projectId)?.name;
  const markdownComponents = useMemo(() => {
    const components = projectCourseLinks(projectId, conversationId);
    if (enableNoteMentions) {
      components.strong = ({ children }) => typeof children === 'string' && children.length <= 18 && !/[。？！，：]/.test(children)
        ? <ChatConcept term={children} /> : <strong>{children}</strong>;
    }
    if (mobileLayout) {
      components.table = input => {
        const tableProps = { ...input };
        delete tableProps.node;
        return <div className="um-agent-message-table" role="region" aria-label={t('表格')} tabIndex={0}><table {...tableProps} /></div>;
      };
    }
    return components;
  }, [projectId, conversationId, mobileLayout, enableNoteMentions]);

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
    void doSend(value, true);
  }, [doSend, followNextReply]);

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

  useLayoutEffect(() => {
    const textarea = nativeInputRef.current;
    if (appearance !== 'native' || !textarea) return;
    let growth: Animation | undefined;
    const resize = () => {
      const from = mobileLayout && textarea.style.height ? textarea.offsetHeight : 0;
      growth?.cancel();
      textarea.style.height = 'auto';
      textarea.style.height = `${Math.min(textarea.scrollHeight, 176)}px`;
      if (from && from !== textarea.offsetHeight && !prefersReducedMotion()) {
        growth = textarea.animate([{ height: `${from}px` }, { height: `${textarea.offsetHeight}px` }], { duration: 170, easing: MOTION_SPRING });
      }
    };
    resize();
    window.addEventListener('resize', resize);
    return () => {
      growth?.cancel();
      window.removeEventListener('resize', resize);
    };
  }, [input, appearance, mobileLayout, hasConversation, initialized, selectedProjectName, showWorkbenchCanvas]);

  const sendOrigin = useRef<DOMRect | null>(null);
  useLayoutEffect(() => {
    const origin = sendOrigin.current;
    if (!origin) return;
    sendOrigin.current = null;
    const pane = scrollRef.current;
    if (!pane || messages.at(-1)?.role !== 'user') return;
    const bubbles = pane.querySelectorAll<HTMLElement>('[data-native-message="user"]');
    const bubble = bubbles[bubbles.length - 1];
    if (!bubble) return;
    const viewport = pane.getBoundingClientRect();
    const shift = getLatestScrollTop(true) - pane.scrollTop;
    if (shift > 0 && shift < viewport.height) {
      pane.scrollTop += shift;
      for (const row of Array.from(pane.querySelectorAll<HTMLElement>('.um-native-chat-bubble')).reverse()) {
        if (row.contains(bubble)) continue;
        if (row.getBoundingClientRect().bottom + shift < viewport.top) break;
        row.animate([{ translate: `0 ${shift}px` }, { translate: '0 0' }], { duration: 260, easing: MOTION_SPRING });
      }
    }
    const target = bubble.getBoundingClientRect();
    const x = origin.left - target.left;
    const y = Math.min(origin.bottom, viewport.bottom) - target.bottom;
    bubble.animate([
      { transform: `translate(${x}px, ${y}px) scale(.94)`, opacity: .7, borderRadius: '24px',
        backgroundColor: 'color-mix(in srgb, var(--m-accent) 18%, var(--m-surface))',
        boxShadow: '0 8px 24px rgb(57 79 157 / 14%)', easing: 'cubic-bezier(.21,.68,.25,1)' },
      { transform: 'translate(0, -3px) scale(1.012)', opacity: 1, offset: .72, easing: 'ease-in-out' },
      { transform: 'none', opacity: 1 },
    ], { duration: y > 280 ? 490 : 380 });
  }, [messages, scrollRef, getLatestScrollTop]);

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

  const startMobileChat = (id: number | null) => {
    const reset = () => {
      if (id) onOpenProject?.(id);
      wrappedReset(false, id);
      setProjectPickerOpen(null);
      setProjectQuery('');
    };
    if (prefersReducedMotion() || !document.startViewTransition) return reset();
    const main = document.querySelector<HTMLElement>('[data-mobile-xiaoyu] .um-app-main');
    if (!main) return reset();
    main.style.viewTransitionName = 'um-chat-reset';
    const transition = document.startViewTransition(() => flushSync(reset));
    void transition.finished.finally(() => main.style.removeProperty('view-transition-name'));
  };

  const selectNewProject = (id: number | null) => {
    if (mobileLayout && !id) return startMobileChat(null);
    if (id) {
      if (onOpenProject) onOpenProject(id);
      else void openProject(id);
    }
    else wrappedReset(false, null);
    setProjectPickerOpen(null);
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
    projectFiles: materials.projectFiles,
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
  const canSend = !!bot && (workbench?.canSend ?? true);
  const sendDraft = (enqueue = false) => {
    if (!canSend || !input.trim() || materials.busy) return;
    if (workbench?.scope && !workbench.scope.valid) return toast.error(t('本次资料已更新或不可用，请重新选择。'));
    if (loading && !enqueue) chat.stopReply(true);
    followNextReply();
    const context = sidebarChat && workbench?.graphContext;
    const selectionVersion = chat.getSelectionVersion();
    const excerpt = workbench?.scope?.excerpt;
    const attached = { ...materials.payload.chat_materials, ...(excerpt && { passage: excerpt.passage }), ...(edit && { origin: edit }),
      ...(noteMentions.temporaryIds.length && { temporary_note_ids: noteMentions.temporaryIds }) };
    void doSend(context ? t('当前知识块「{block}」\n{question}', { block: context, question: input }) : input, false, {
      workbenchSourceIds: workbench?.scope?.sources.map(row => row.id) ??
        (edit?.action === 'reply' && edit.basis === 'original' && projectId ? [] : undefined),
      extras: { ...materials.payload,
        ...(excerpt?.image && { images: [...(materials.payload.images ?? []), { url: excerpt.image, alt: t('原页选区') }] }),
        ...(Object.keys(attached).length > 0 && { chat_materials: attached }) },
      onDraftFailed: () => {
        if (edit) {
          saveTabDraft(editKey, edit);
          if (chat.getSelectionVersion() === selectionVersion) updateEdit(edit);
        }
        if (chat.getSelectionVersion() === selectionVersion) workbench?.scope?.restore();
        materials.restore();
        noteMentions.restore();
      },
      onDraftSent: () => {
        setEdit(undefined);
        materials.clear();
        noteMentions.clear();
        if (mobileLayout && !loading && !prefersReducedMotion()) {
          sendOrigin.current = nativeInputRef.current?.getBoundingClientRect() ?? null;
        }
        workbench?.onDraftSent?.();
      },
    });
  };
  const compactSendButton = <>
    {loading && input.trim() && <button type="button" className="um-agent-icon-button" disabled={materials.busy}
      aria-label={t('排队发送')} title={t('排队发送')} onClick={() => sendDraft(true)}><Queue size={18} /></button>}
    {loading && <button type="button" className="um-agent-compact-send" onClick={() => chat.stopReply()} aria-label={t('停止回答')}>
      <span><Stop size={15} weight="fill" /></span>
    </button>}
    {(!loading || input.trim()) && <button type="button" className="um-agent-compact-send" disabled={!canSend || !input.trim() || materials.busy}
      onMouseDown={mobileLayout ? event => event.preventDefault() : undefined} onClick={() => sendDraft()} aria-label={t('发送消息')}>
      <span aria-hidden="true"><ArrowUp size={18} weight="bold" /></span>
    </button>}
  </>;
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
  const quotaIndicator = compactComposer && (quotaLow || quotaExhausted) && <Popover open={quotaOpen} onOpenChange={setQuotaOpen}>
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

  const nativeToolbarAction = mobileLayout && (hasConversation || projectId) ? (
    <button type="button" className="um-agent-icon-button" onClick={() => startMobileChat(projectId)}
      aria-label={t('新对话')} title={t('新对话')}>
      <PencilSimpleLine size={20} aria-hidden="true" />
    </button>
  ) : toolbarAction && (
    <button type="button" className="um-agent-icon-button" onClick={toolbarAction.onClick}
      aria-label={toolbarAction.label} title={toolbarAction.tooltip}>
      <toolbarAction.icon size={18} aria-hidden="true" />
    </button>
  );
  const exitProject = projectId !== null ? () => wrappedReset(false) : undefined;

  const composerControls: ChatComposerControls = {
    input: {
      id: composerId, ref: nativeInputRef, rows: 1, value: input, 'aria-label': t('和{0}对话', { 0: botDisplayName }),
      enterKeyHint: mobileLayout ? (sendShortcut === 'enter' ? 'send' : 'enter') : undefined,
      onPaste: event => {
        const file = event.clipboardData.files[0];
        if (file && enableNoteMentions) { event.preventDefault(); void materials.upload(file); }
      },
      onChange: event => { setInput(event.target.value); noteMentions.updateQuery(event.target.value, event.target.selectionStart); },
      onCompositionStart: () => setIsComposition(true), onCompositionEnd: () => setIsComposition(false),
      onKeyDown: event => {
        if (noteMentions.onKeyDown(event, isComposing)) return;
        if (shouldSend(event) && !isComposing && !event.nativeEvent.isComposing && canSend && input.trim()) {
          event.preventDefault();
          sendDraft();
        }
      },
      disabled: !bot || workbench?.canSend === false,
    },
    setDraft: chat.setInput,
    renderCompact: (field, pending) => (
      <div data-composer-focus onClick={focusComposerInput} data-tour={inputTourClass}
        className="um-agent-composer um-agent-compact-composer">
        {field ?? <textarea {...composerControls.input}
          placeholder={chatPlaceholder}
          autoComplete="off" className="scrollbar-none" />}
        <fieldset className="um-agent-composer-actions flex items-center" disabled={pending}>
          {composerControls.actions}
        </fieldset>
      </div>
    ),
    panel: <>{queue}{edit?.action === 'reply' ? <div className="flex w-full items-center gap-2 rounded-lg bg-muted p-2 text-xs">
      <span className="min-w-0 flex-1 truncate">{edit.excerpt}</span>
      <select aria-label={t('讨论依据')} value={edit.basis} className="bg-transparent"
        onChange={e => setEdit({ ...edit, basis: e.target.value as Origin['basis'] })}>
        <option value="latest">{t('结合后续讨论')}</option><option value="original">{t('只看原话')}</option>
      </select>
      <button aria-label={t('取消回复')} onClick={() => setEdit(undefined)}>×</button>
    </div> : edit && <button className="text-sm text-muted-foreground" onClick={() => setEdit(undefined)}>{t('取消编辑')} ×</button>}{workbench?.scope && <div className="note-mention-chips py-2">
      {t('本次项目资料仅限')}{workbench.scope.sources.map(row => <button key={row.id} type="button" className="note-mention-chip"
        aria-label={t('移出本次范围 {0}', { 0: row.title })} onClick={() => workbench.scope?.remove(row.id)}>
        <span className="max-w-36 truncate">{workbench.scope?.excerpt?.passage?.sourceId === row.id
          ? workbench.scope.excerpt.passage.quote || t('原页选区') : row.title}</span> ×</button>)}
    </div>}{materials.panel}{noteMentions.panel}{quotaContact}</>,
    actions: <>{enableNoteMentions && materials.button}{quotaIndicator}{compactSendButton}</>,
  };
  const renderComposer = showWorkbenchCanvas ? undefined : workbench?.renderComposer;
  const nativeComposer = <ComposerSlot controls={composerControls} render={renderComposer}>
    {composerControls.panel}
    <div data-composer-focus onClick={focusComposerInput} data-tour={inputTourClass} className={cn('um-agent-composer um-agent-compact-composer', showLandingXiaoyu && 'um-agent-roomy-composer relative')}>
      {showLandingXiaoyu && <XiaoYuComposerMark />}
      <textarea {...composerControls.input} className="scrollbar-none"
        placeholder={personalLanding ? t('直接提问，或输入 @ 引用笔记') : chatPlaceholder} />
      <footer>{composerControls.actions}</footer>
    </div>
  </ComposerSlot>;
  const mobileComposer = mobileLayout && <div className="um-agent-mobile-dock">
    {!selectionBar && (showNativeLanding || mobileLearning?.project?.pending_plan.plan) && mobileLearningAction}
    {showNativeLanding && landingShortcuts?.(wrappedLoadSession)}
    {selectionBar ?? nativeComposer}
  </div>;

  const mobileLesson = mobileLayout && workbench?.mobileLesson;
  const projects = projectControls.projects.filter(project => !project.is_archived &&
    (!projectQuery || project.name.toLowerCase().includes(projectQuery.trim().toLowerCase())));
  const projectLabel = selectedProjectName || t('自由对话');
  const picker = (position: 'header' | 'title') => <Popover open={projectPickerOpen === position} onOpenChange={open => {
    setProjectPickerOpen(open ? position : null);
    if (!open) setProjectQuery('');
  }}>
    <PopoverTrigger asChild>
      {position === 'header' ? (
        <button type="button" className="um-mobile-header-title um-m-header-switcher" aria-label={t('切换项目，当前为{0}', { 0: projectLabel })}>
          <span>{projectLabel}</span><CaretDown size={13} weight="bold" className="um-m-header-caret" />
        </button>
      ) : <button className="um-agent-project-picker-trigger" aria-label={t('切换项目，当前为{0}', { 0: selectedProjectName })}>{selectedProjectName}</button>}
    </PopoverTrigger>
    <PopoverContent side={mobileLayout ? 'bottom' : 'top'} align={mobileLayout ? 'center' : 'start'} sideOffset={8}
      collisionPadding={mobileLayout ? 12 : 0}
      className="um-native-agent um-native-menu um-agent-project-picker" aria-label={t('切换学习项目')}
      onOpenAutoFocus={event => { if (mobileLayout) event.preventDefault(); }}
      onCloseAutoFocus={event => { if (!mobileLayout) { event.preventDefault(); nativeInputRef.current?.focus(); } }}>
      {(!mobileLayout || projectControls.projects.length > 6) && <label className="um-agent-project-picker-search">
        <MagnifyingGlass size={16} /><input autoFocus={!mobileLayout} aria-label={t('搜索项目')} placeholder={t('搜索项目')} value={projectQuery} onChange={event => setProjectQuery(event.target.value)} />
      </label>}
      <div className="um-agent-project-picker-list" role="group" aria-label={t('切换学习项目')}>
        {projects.map(project => <button key={project.id} aria-pressed={project.id === projectId} onClick={() => selectNewProject(project.id)}>
          {!mobileLayout && <Folder size={16} />}<span>{project.name}</span>{project.id === projectId && <Check size={16} />}
        </button>)}
      </div>
      {!projects.length && projectQuery && <p className="um-agent-project-picker-empty">{t('没有匹配的项目')}</p>}
      {(!mobileLayout || projectId) && <button className="um-agent-project-picker-none" onClick={() => selectNewProject(null)}>{t('自由对话')}</button>}
      {mobileLayout && !projectControls.projects.length && <Link className="flex min-h-11 items-center gap-2 px-2" to="/xiaoyu?new=project" onClick={() => setProjectPickerOpen(null)}>
        <Plus size={16} />{t('新建项目')}
      </Link>}
    </PopoverContent>
  </Popover>;
  const mobileHeaderTitle = mobileLayout && <div className={cn('flex min-w-0 flex-1 justify-center', showNativeLanding && !projectId ? 'pr-11' : 'pl-[52px]')}>{picker('header')}</div>;
  const projectPicker = selectedProjectName ? picker('title') : null;
  const projectTitle = projectPicker && <>{t('我们要在')} {projectPicker} {t('中做什么？')}</>;
  const content = workbench?.canvas;
  const canvas = typeof content === 'function'
    ? <ComposerSlot controls={composerControls} render={controls => content(projectPicker, controls)} /> : content;
  const projectOverview = showWorkbenchEmpty
    && workbench?.renderEmpty(text => { void doSend(text, false, { preserveDraft: true }); }, canSend);
  const nativeLanding = showNativeLanding && (
    <div className="um-agent-landing">
      {mobileLayout ? <section className="um-mobile-welcome">
        <UniMindBrandMark size={56} />
        <h2 className="um-agent-start-title">{projectTitle ?? t('今天想学什么？')}</h2>
      </section> : <section className="um-agent-start" data-project={!!selectedProjectName} aria-label={t('开始对话')}>
        <h2 className="um-agent-start-title">{projectTitle ?? (contextPanel ? landingTitle : personalLanding ? t('今天想学什么？') : t('我们要做些什么？'))}</h2>
        <div className="w-full max-w-[720px]">{nativeComposer}{landingShortcuts?.(wrappedLoadSession)}</div>
      </section>}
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
                                {session.messageCount ?? session.messages.length} {t('条消息')}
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
    const useMobileDock = !!mobileComposer && !showWorkbenchCanvas;
    const taskCards = new Map<string, DshCard>();
    const choices = new Map<string, number>();
    for (const row of visibleMessages) {
      if (mobileLearning && row.role === 'assistant' && Array.isArray(row.metadata?.dsh_cards)) {
        for (const card of row.metadata.dsh_cards) {
          const link = taskCardLink(card);
          if (link) taskCards.set(link, card);
        }
      }
      const choice = row.role === 'assistant' && row.metadata?.card_reply;
      if (choice) choices.set(`${choice.message_id}:${choice.card}`, choice.option);
    }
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
    if (verifyId && start > 0) {
      const expanded = reviewing === verifyId;
      items.push(<button key="verify-review" type="button" className="um-agent-button mx-auto" aria-expanded={expanded}
        disabled={loading} onClick={async () => {
          if (!expanded && !await chat.updateMessage(verifyId, { revisited: true })) return;
          setReviewing(expanded ? undefined : verifyId);
          const previous = messages.slice(0, start).reverse().find(row => row.role === 'assistant' && row.content && row.id);
          setJump({ id: expanded ? verifyId : previous?.id || verifyId, conversation: conversationId });
        }}>{t(expanded ? '收起讲解，返回作答' : '回看讲解（将记录为有辅助）')}</button>);
    }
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
    let lastMessageTime: Date | undefined;
    let teachingRequest = false;
    for (const [i, msg] of visibleMessages.entries()) {
      if (msg.role === 'user') teachingRequest = !!msg.metadata?.learning_activity ||
        /为什么|为何|讲解|解释|讲法|开始讲|推导|没听懂|没明白|\b(why|explain|derive)\b/i.test(msg.content);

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
        tools.forEach((card, index) => {
          const link = mobileLearning && taskCardLink(card);
          if (link && taskCards.get(link) !== card && !card.payload.note) return;
          const messageId = msg.id;
          const cardKey = `${key}-card-${index}-${link || ''}`;
          if (card.type === 'storyboard') {
            cards.push(<AgentReplyContext.Provider key={cardKey} value={{ boardText: msg.content, presenting: msg.presenting,
              boardStep: msg.metadata?.board_step ?? undefined,
              chooseBoardStep: messageId && enableNoteMentions ? step => void chat.updateMessage(messageId, { field: 'board_step', step }) : undefined }}>
              <DshToolCard messageId={msg.id} card={card} />
            </AgentReplyContext.Provider>);
            return;
          }
          if (card.type !== 'action_cards' || !messageId || msg.metadata?.engine !== 'ulr') {
            cards.push(<DshToolCard messageId={msg.id} key={cardKey} card={card} />);
            return;
          }
          const singleChoice = {
            selected: choices.get(`${messageId}:${index}`),
            send: (text: string, option: number) => {
              followNextReply();
              return doSend(text, true, { preserveDraft: true, cardReply: { message_id: messageId, card: index, option } });
            },
          };
          cards.push(<AgentReplyContext.Provider key={cardKey} value={{ onReply: onActionReply, singleChoice, projectId, conversationId }}>
            <DshToolCard messageId={msg.id} card={card} />
          </AgentReplyContext.Provider>);
        });
      }
      if (!msg.content && cards.length) continue;
      const sentAt = msg.timestamp ? new Date(msg.timestamp) : null;
      if (sentAt && Number.isFinite(sentAt.getTime())) {
        if (!lastMessageTime || sentAt.toDateString() !== lastMessageTime.toDateString()
            || sentAt.getTime() - lastMessageTime.getTime() >= 30 * 60 * 1000) {
          const today = new Date();
          const yesterday = new Date(today);
          yesterday.setDate(today.getDate() - 1);
          const day = sentAt.toDateString() === today.toDateString() ? t('今天')
            : sentAt.toDateString() === yesterday.toDateString() ? t('昨天') : sentAt.toLocaleDateString(getLocale());
          items.push(<time key={`time-${key}`} dateTime={msg.timestamp} className="block text-center text-sm text-[var(--um-color-text-muted)] tabular-nums opacity-80">
            {day} {sentAt.toTimeString().slice(0, 5)}
          </time>);
        }
        lastMessageTime = sentAt;
      }
      items.push(<ChatBubble teachingRequest={teachingRequest} generatedImages onFeedbackSaved={chat.syncFeedback} graphDrag={sidebarChat} native={appearance === 'native'} key={key} msg={workbench ? lessonMessageForDisplay(msg) : msg}
        isUser={msg.role === 'user'} index={i} streaming={msg.streaming} markdownComponents={markdownComponents}>
        {!msg.streaming && cards.length > 0 && cards}
      </ChatBubble>);
      cards = [];
    }
    flushSteps();
    if (!loading) items.push(...cards);
    const inlineMessages = (
      <div data-mobile-lesson={!!mobileLesson || undefined} className={cn('max-w-[740px] mx-auto px-6 py-5', appearance === 'native' ? 'um-agent-message-list' : 'space-y-4')}>
        {projectOverview}
        {items}
        {studyRequest && <Link to={'/xiaoyu?new=project&from=' + conversationId}
          className="inline-flex items-center gap-1 rounded-lg px-2 py-1 text-sm text-muted-foreground hover:bg-muted">
          <Plus size={14} />{t('新建项目，接着系统学')}
        </Link>}
        {appearance === 'native' && waitingForReply && (
          <ThinkingStatus key={conversationId} thinkingStage={thinkingStage ?? (taskList?.items.length ? 'tools' : null)} />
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
                            {session.messageCount ?? session.messages.length} {t('条消息')}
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
          <AgentReplyContext.Provider value={{ onReply: onActionReply, projectId, conversationId, mobileLearning,
            quoteMessage: !canSend ? undefined : (quote, message) => {
              if (message && enableNoteMentions) setEdit({ message, action: 'reply', basis: 'latest', excerpt: quote.replace(/^> /gm, '').trim() });
              else setInput(quote + input);
              nativeInputRef.current?.focus({ preventScroll: true });
            },
            selection,
            explainStep: !canSend ? undefined : (message, excerpt, prerequisite) => {
              if (loading) chat.stopReply(true);
              followNextReply();
              const origin = { message, action: 'explain', excerpt };
              void doSend(prerequisite ? t('先补充这一步用到的基础知识，再回到这一步。') : t('请用一个更简单的例子解释这一步。'),
                false, { preserveDraft: true, extras: { chat_materials: { origin } } });
            },
            markImportant: enableNoteMentions ? (id, important) => void chat.updateMessage(id, { important }) : undefined,
            chooseLessonStep: enableNoteMentions ? (id, step) => void chat.updateMessage(id, { field: 'lesson_step', step }) : undefined,
            locate: (id, conversation = conversationId, quote) => {
              const session = sessions.find(row => row.conversationId === conversation);
              if (conversation !== conversationId && session) wrappedLoadSession(session);
              setJump({ id, conversation, quote });
            },
            revise: !canSend ? undefined : (message, action, text) => {
              const origin = { message, action };
              if (action === 'edit') {
                if (input.trim()) return toast.info(t('请先保存或发送输入框中的内容。'));
                setEdit(origin);
                setInput(text);
                if (!mobileLayout) nativeInputRef.current?.focus();
                return;
              }
              if (loading) chat.stopReply(true);
              followNextReply();
              void doSend(action === 'explain' ? t('请换一种讲法，重新解释这段内容。') : t('请根据原问题重新生成回答。'),
                false, { preserveDraft: true, extras: { chat_materials: { origin }, note_ids: undefined } });
            },
          }}>
            <div className="relative flex min-h-0 flex-1 flex-col">
            {mobileLesson && <h2 className="um-mobile-lesson-title">
              <button type="button" aria-label={t('返回章节列表')} data-native-back-close onClick={mobileLesson.onBack}><ArrowLeft size={18} /></button>
              <span>{mobileLesson.title}</span>
            </h2>}
            <div key={showWorkbenchEmpty ? conversationId : 'timeline'} ref={showWorkbenchEmpty ? undefined : bindScrollPane}
              tabIndex={-1} onClick={exitOnBlank} className="um-agent-scroll flex-1 overflow-y-auto min-h-0">
              {inlineMessages}
            </div>
            {hasNativeTimeline && awayFromLatestConversation === conversationId && (
              <button type="button" className="um-agent-latest-reply" data-generating={loading}
                aria-label={loading ? t('正在生成，跳到最新回复') : t('跳到最新回复')} onClick={jumpToLatestReply}>
                <ArrowDown size={14} weight="bold" className="um-agent-latest-arrow" aria-hidden="true" />
              </button>
            )}
            </div>
          </AgentReplyContext.Provider>

          {/* Input */}
          {!useMobileDock && selectionBar && <div className="p-3">{selectionBar}</div>}
          {!selectionBar && !useMobileDock && <div className={cn("shrink-0 px-6 pb-4 pt-2", appearance === 'native' && 'um-agent-chat-input')}>
            <div className="mx-auto max-w-[720px]">
              <ComposerSlot controls={composerControls} render={renderComposer}>
              {compactComposer ? <>{composerControls.panel}{composerControls.renderCompact()}</> : <>
              <div data-composer-focus onClick={focusComposerInput} data-tour={inputTourClass} className={'rounded-2xl border border-border bg-white shadow-[0_2px_12px_rgba(0,0,0,0.06),0_0_0_1px_rgba(0,0,0,0.02)] overflow-hidden focus-within:border-primary/40 focus-within:ring-1 focus-within:ring-primary/20 transition-all'}>
                {queue}
                {noteMentions.panel}
                <textarea {...composerControls.input}
                  placeholder={chatPlaceholder}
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
                  <Button aria-label={t('发送消息')} onClick={() => sendDraft()} disabled={!canSend || !input.trim()} size="icon"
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
        <NativeAgentShell mobileProjectId={mobileLayout ? projectId : undefined} mobileHeaderTitle={mobileHeaderTitle} composer={useMobileDock ? mobileComposer : undefined} workspace={sidebarChat
            ? { active: true, activity: canvas, header: null, preserveSidebar: true } : workspace} native={appearance === 'native'} sidebar={sessionDirectory}
          directoryInitiallyCollapsed={!!workbench}
          onExitProject={exitProject}
          label={botDisplayName} action={nativeToolbarAction}
          title={(workbench || showNativeLanding ? selectedProjectName : undefined) || conversationTitle || t(workbench ? '项目' : '新对话')}>
          {workbench ? (sidebarChat ? null : canvas) ?? <section className="um-wb-chat relative"
            onDragStart={event => {
              const selection = window.getSelection();
              if (selection && !selection.isCollapsed && event.currentTarget.contains(selection.anchorNode)) {
                event.dataTransfer.setData('application/x-unimind-excerpt', selection.toString());
              }
            }}
            onPointerDown={workbench.onExcerptPointerDown}
            aria-label={t('项目对话')}>{!mobileLesson && (!sidebarChat || workbench.graphContext) && workbench.chatHeader}{showWorkbenchLanding ? nativeLanding : inlineChat}
            {workbench.excerptCanvas}
          </section>
            : showNativeLanding ? <>{contextPanel?.({ bot, conversationId })}{nativeLanding}</> : inlineChat}
        </NativeAgentShell>
        {hasNativeTimeline && !branch && !selectionBar && <ExcerptActions paneRef={scrollRef}
          save={excerpt => {
            const row = messages.find(item => item.id === excerpt.message);
            if (row) void saveChatExcerpts(conversationId, projectId, [{ ...row, content: excerpt.range.toString() }]);
          }}
          open={(excerpt, explain) => {
            setBranch({ excerpt, explain, scroll: scrollRef.current?.scrollTop ?? 0 });
            window.getSelection()?.removeAllRanges();
          }} />}
        {branch && bot && <ChatBranch {...branch} bot={bot} projectId={projectId} close={closeBranch}
          sessions={sessions} revisit={(id, message) => {
            const target = sessions.find(row => row.conversationId === id);
            setBranch(undefined);
            if (target && id !== conversationId) wrappedLoadSession(target);
            setJump({ id: message, conversation: id });
          }}
          onUseReply={text => { setInput(value => '> ' + text.slice(0, 1000).replaceAll('\n', '\n> ') + '\n\n' + value); closeBranch(); }} />}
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
                            {session.messageCount ?? session.messages.length} {t('条消息')}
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
                  <ChatBubble generatedImages onFeedbackSaved={chat.syncFeedback} key={msg._id || i} msg={msg} isUser={msg.role === 'user'} index={i} compact streaming={msg.streaming} markdownComponents={markdownComponents} />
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
