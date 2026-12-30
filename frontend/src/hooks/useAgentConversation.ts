import type { CardReply } from '@/pages/xiaoyu/visuals/agentReplyContext';
import type { LearningActivityReference } from '@/lib/projectLearning';
import { t, useLocale } from '@/i18n';
import type { VisualData } from '@/pages/xiaoyu/visuals';
import { useState, useRef, useEffect, useLayoutEffect, useCallback, useMemo } from 'react';
import api from '@/lib/api';
import { notifyDesktop } from '@/lib/desktop';
import { useAuthStore } from '@/store/useAuthStore';
import { prefersReducedMotion } from '@/lib/motion';
import { readIsMobile } from '@/lib/useIsMobile';
import { recentVisit, deleteRecovery, readRecovery, recoveryScope, saveRecovery, type PendingChatRequest } from '@/lib/conversationRecovery';
import { upsertChatMessage } from '@/lib/chatMessages';
import { readChatStream } from '@/lib/chatStream';
import { createRevealQueue, createStreamSmoother } from '@/lib/chatReveal';
import { restoreVisualSteps } from '@/lib/visualHistory';
// processMathContent removed — LLM outputs LaTeX directly
import { toast } from 'sonner';
import {
  completeToolRun,
  reduceToolRun,
  type AgentStep,
  type TaskListData,
} from '@/types/toolRun';

export const CHAT_FOLLOW_DISTANCE = 8;

// ── Shared interfaces ──

export type ThinkingStage = 'exploring' | 'tools' | 'reasoning' | 'responding';

const THINKING_STAGES: ReadonlySet<string> = new Set<ThinkingStage>([
  'exploring',
  'tools',
  'reasoning',
  'responding',
]);

function parseThinkingStage(value: unknown): ThinkingStage | null {
  return typeof value === 'string' && THINKING_STAGES.has(value) ? (value as ThinkingStage) : null;
}

export type TeachingMarker = {
  source?: { sourceId: string; chunkId: number; updated: string; locator: string; span?: [number, number] };
  unit: string; revision: number; block: number; title: string; module: string; transfer_title?: string;
};

export function xiaoYuStartupId(saved: ReturnType<typeof readRecovery>) {
  const id = saved.lastConversationId;
  const last = id ? saved.conversations[id] : undefined;
  return recentVisit(last?.updatedAt) ? id : undefined;
}

export function latestTeaching(messages: Message[]) {
  for (let i = messages.length - 1; i >= 0; i--) {
    if (messages[i].role === 'assistant' && messages[i].metadata?.ulp) return messages[i];
  }
}

export interface Message {
  role: 'user' | 'assistant';
  content: string;
  timestamp?: string;
  toolStep?: AgentStep;
  visible?: boolean;
  _id?: string;
  id?: number;            // DB 主键，用于反馈等操作
  feedback?: boolean | null;  // 用户反馈：true=赞 false=踩 null=未评价
  conversation_id?: string;
  conversation_title?: string;
  message_count?: number;
  has_teaching?: boolean;
  conversation_project?: number | null;
  conversation_subject?: string;
  project_archived?: boolean;
  reading_position?: { message: number; offset: number; at: string };
  conversation_pinned?: boolean;
  conversation_archived?: boolean;
  metadata?: Record<string, unknown> & { board_step?: number | null; lesson_step?: number | null; card_reply?: CardReply; visual?: VisualData; all_visuals?: VisualData[]; ulp?: TeachingMarker };
  streaming?: boolean;
  presenting?: boolean;
}

export interface ConversationSession {
  id: number;
  label: string;
  title?: string;
  messages: Message[];
  messageCount?: number;
  hasTeaching?: boolean;
  lastTime: string;
  conversationId?: string;
  projectId?: number | null;
  isPinned?: boolean;
  isArchived?: boolean;
  projectArchived?: boolean;
  reading?: Message['reading_position'];
  subject?: string;
  learningActivity?: LearningActivityReference;
}

export interface ConversationPatch { subject?: string; title?: string; is_archived?: boolean; is_pinned?: boolean; project_id?: number | null; }

type BlockActivity = LearningActivityReference & { block_id: number };

interface BlockConversationMetadata extends ConversationPatch {
  conversation_id: string;
  title: string;
  project_id: number;
  updated_at: string;
  message_count?: number;
  learning_activity: BlockActivity;
}

type PendingSend = PendingChatRequest;

interface StreamEntry {
  controller: AbortController;
  reveal: ReturnType<typeof createRevealQueue>;
  smoother: ReturnType<typeof createStreamSmoother> | null;
}

export interface Bot {
  id: number;
  name: string;
  avatar: string | null;
  bot_type: string;
  is_active?: boolean;
}

// ── Hook options ──

interface UseAgentConversationOptions {
  courseId?: number;
  enableProjects?: boolean;
  recoverDrafts?: boolean;
  /** Extra SSE payload fields (appended by doSend automatically) */
  getExtraPayload?: () => Record<string, unknown>;
  beforeSend?: () => Promise<void>;
  /** Called after SSE 'done' event (outside state updater) */
  onDone?: () => void;
  /** Called once when a run settles, whether or not the conversation is visible. */
  onRunSettled?: (conversationId: string, outcome: 'completed' | 'error') => void;
  /** Pure message transform on step done (runs inside setMessages updater, no side effects) */
  onStepDone?: (step: AgentStep, prev: Message[]) => Message[] | null;
  /** Side effect after step done (runs outside setMessages updater) */
  onStepDoneEffect?: (step: AgentStep) => void;
  /** Called when a step carries question data (quick_generate) */
  onStepQuestions?: (questions: NonNullable<AgentStep['questions']>) => void;
  /** Called after done event when all_visuals metadata is present */
  onAllVisuals?: (visuals: unknown[]) => void;
  /** Success message for handleReset */
  resetMessage?: string;
  /** External conversation ID — when provided, the hook uses this instead of generating one */
  initialConversationId?: string;
}

// ── Hook ──

export function useAgentConversation(options: UseAgentConversationOptions) {
  useLocale();
  const { resetMessage = t('已开始新对话') } = options;

  // Stabilize callback refs to avoid dependency churn in doSend
  const onDoneRef = useRef(options.onDone);
  const onRunSettledRef = useRef(options.onRunSettled);
  const onStepDoneRef = useRef(options.onStepDone);
  const onStepDoneEffectRef = useRef(options.onStepDoneEffect);
  const onStepQuestionsRef = useRef(options.onStepQuestions);
  const onAllVisualsRef = useRef(options.onAllVisuals);
  const getExtraPayloadRef = useRef(options.getExtraPayload);
  const beforeSendRef = useRef(options.beforeSend);

  const [bot, setBot] = useState<Bot | null>(null);
  const [messages, setMessages] = useState<Message[]>([]);
  const userId = useAuthStore(state => state.user?.id);
  const [input, updateInput] = useState('');
  const [coursePosition, updateCoursePosition] = useState<number | null>(null);
  const inputValueRef = useRef('');
  const inputRevisionRef = useRef(0);
  const scopeRef = useRef<string | null>(null);
  const identityRef = useRef('');
  const recoveryEpochRef = useRef(0);
  const [generatingRuns, setGeneratingRuns] = useState(() => new Map<string, string>());
  const [isComposing, setIsComposition] = useState(false);
  const [initialized, setInitialized] = useState(false);
  const [skillOpen, setSkillOpen] = useState(false);
  const [sessions, setSessions] = useState<ConversationSession[]>([]);
  const [activeSessionId, setActiveSessionId] = useState<number | null>(null);
  const [projectId, updateProjectId] = useState<number | null>(null);
  const projectIdRef = useRef(projectId);
  const [sessionOpen, setSessionOpen] = useState(false);
  const [taskList, setTaskList] = useState<TaskListData | null>(null);
  const [thinkingStage, setThinkingStage] = useState<ThinkingStage | null>(null);
  const [chatWidth, setChatWidth] = useState(() => Math.min(Math.round(window.innerWidth * 0.36), 420));
  const [dragging, setDragging] = useState(false);
  const [conversationId, updateConversationId] = useState<string>(
    () => options.initialConversationId || crypto.randomUUID(),
  );

  const scrollRef = useRef<HTMLDivElement>(null);
  const scrollEndRef = useRef<() => HTMLElement | null>(undefined);
  const followScrollRef = useRef(true);
  const readingBranch = useRef(false);
  const setReadingBranch = useCallback((active: boolean) => { readingBranch.current = active; }, []);
  const stoppedRequests = useRef(new Set<string>());
  const smoothTarget = useRef<number | undefined>(undefined);
  const resumeReading = useRef<Message['reading_position']>(undefined);
  const readingPositions = useRef(new Map<string, number>());
  const lastScrollTop = useRef(0);
  const inputRef = useRef<HTMLInputElement>(null);
  const isDragging = useRef(false);
  const dragStartX = useRef(0);
  const dragStartWidth = useRef(0);
  const messagesRef = useRef<Message[]>([]);
  const messageBuffersRef = useRef(new Map<string, Message[]>());
  const streamsRef = useRef(new Map<string, StreamEntry>());
  const taskListsRef = useRef(new Map<string, TaskListData | null>());
  const thinkingStagesRef = useRef(new Map<string, ThinkingStage | null>());
  const pendingSendsRef = useRef(new Map<string, PendingSend>());
  const [queued, setQueued] = useState<{ conversationId: string; text: string; start: (run: boolean) => void }[]>([]);
  const queueRef = useRef(queued);
  const sendCountsRef = useRef(new Map<string, number>());
  const generatingRef = useRef(generatingRuns);
  const conversationIdRef = useRef(conversationId);
  const sessionIdsRef = useRef(new Map<string, number>());
  const sessionsRevisionRef = useRef(0);
  const sessionSyncKeyRef = useRef('');
  const sessionMetadataRef = useRef(new Map<string, ConversationPatch & { learning_activity?: BlockActivity }>());
  const selectionVersionRef = useRef(0);
  const blockOpenSequenceRef = useRef(0);

  const setProjectId = useCallback((value: React.SetStateAction<number | null>) => {
    const next = typeof value === 'function' ? value(projectIdRef.current) : value;
    projectIdRef.current = next;
    updateProjectId(next);
    saveRecovery(scopeRef.current, conversationIdRef.current, { projectId: next });
  }, []);

  const generatingIds = useMemo(() => [...generatingRuns.keys()], [generatingRuns]);
  const activeRun = generatingRuns.get(conversationId);
  const loading = activeRun !== undefined;
  const waitingForReply = activeRun !== undefined && !messages.some(message =>
    message._id?.startsWith(`${activeRun}_`) && message.role === 'assistant'
    && message.visible !== false && !message.toolStep && message.content.trim(),
  );
  const identity = `${userId ?? ''}:${bot?.id ?? ''}`;
  useLayoutEffect(() => { identityRef.current = identity; }, [identity]);
  const previousIdentityRef = useRef({ userId, botId: bot?.id });

  const setInput = useCallback((value: React.SetStateAction<string>) => {
    const next = typeof value === 'function' ? value(inputValueRef.current) : value;
    inputValueRef.current = next;
    ++inputRevisionRef.current;
    updateInput(next);
    saveRecovery(scopeRef.current, conversationIdRef.current, { draft: next, draftRevision: crypto.randomUUID() },
      options.enableProjects && readIsMobile());
  }, [options.enableProjects]);

  const setCoursePosition = useCallback((position: number | null) => {
    updateCoursePosition(position);
    saveRecovery(scopeRef.current, conversationIdRef.current, { coursePosition: position });
  }, []);

  const setConversationId = useCallback((id: string) => {
    ++selectionVersionRef.current;
    conversationIdRef.current = id;
    updateConversationId(id);
    setThinkingStage(thinkingStagesRef.current.get(id) ?? null);
    if (scopeRef.current) {
      const saved = readRecovery(scopeRef.current).conversations[id];
      if (saved?.scrollTop !== undefined) readingPositions.current.set(id, saved.scrollTop);
      const draft = saved?.draft ?? '';
      updateCoursePosition(saved?.coursePosition ?? null);
      inputValueRef.current = draft;
      ++inputRevisionRef.current;
      updateInput(draft);
      saveRecovery(scopeRef.current, id, {}, true);
    }
  }, []);

  const getSelectionVersion = useCallback(() => selectionVersionRef.current, []);
  const getInputRevision = useCallback(() => inputRevisionRef.current, []);

  const markGenerating = useCallback((id: string, prefix: string | null, advance = true) => {
    if ((prefix !== null) === generatingRef.current.has(id)) return;
    const runs = new Map(generatingRef.current);
    if (prefix !== null) runs.set(id, prefix); else runs.delete(id);
    generatingRef.current = runs;
    setGeneratingRuns(runs);
    if (prefix === null && advance) {
      const next = queueRef.current.find(item => item.conversationId === id);
      if (next) {
        queueRef.current = queueRef.current.filter(item => item !== next);
        setQueued(queueRef.current);
        next.start(true);
      }
    }
  }, []);

  const setConversationThinkingStage = useCallback((id: string, stage: ThinkingStage | null) => {
    if (stage === null) thinkingStagesRef.current.delete(id);
    else thinkingStagesRef.current.set(id, stage);
    if (id === conversationIdRef.current) setThinkingStage(stage);
  }, []);

  // ── Session grouping ──

  const groupIntoSessions = useCallback((allMessages: Message[]): ConversationSession[] => {
    if (allMessages.length === 0) return [];
    const GAP_MS = 30 * 60 * 1000;
    const groups = new Map<string, Message[]>();
    let legacyKey = '';
    let previousLegacy: Message | undefined;
    for (const msg of allMessages) {
      if (!msg.conversation_id) {
        const timeGap = msg.timestamp && previousLegacy?.timestamp
          ? Date.parse(msg.timestamp) - Date.parse(previousLegacy.timestamp) : 0;
        if (!legacyKey || timeGap > GAP_MS) {
          legacyKey = `legacy:${msg.id ?? msg._id ?? msg.timestamp ?? groups.size}`;
        }
        previousLegacy = msg;
      } else {
        legacyKey = '';
        previousLegacy = undefined;
      }
      const key = msg.conversation_id || legacyKey;
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key)!.push(msg);
    }
    return Array.from(groups, ([key, msgs]) => {
      if (!sessionIdsRef.current.has(key)) sessionIdsRef.current.set(key, sessionIdsRef.current.size);
      const metadata = sessionMetadataRef.current.get(key);
      const title = metadata?.title ?? msgs.find(m => m.conversation_title)?.conversation_title ?? '';
      const firstUser = msgs.find(m => m.role === 'user');
      const label = title || (firstUser ? firstUser.content.slice(0, 30) + (firstUser.content.length > 30 ? '...' : '') : t('对话'));
      const lastMsg = msgs[msgs.length - 1];
      return { id: sessionIdsRef.current.get(key)!, label, title,
        ...(lastMsg.project_archived !== undefined && { projectArchived: lastMsg.project_archived }),
        ...(lastMsg.reading_position && { reading: lastMsg.reading_position }),
        subject: metadata?.subject ?? lastMsg.conversation_subject, messages: lastMsg.message_count ? [] : msgs, messageCount: lastMsg.message_count, hasTeaching: lastMsg.has_teaching, lastTime: lastMsg.timestamp || '', conversationId: lastMsg.conversation_id, projectId: metadata?.project_id !== undefined ? metadata.project_id : lastMsg.conversation_project ?? null, isArchived: metadata?.is_archived ?? msgs.some(message => message.conversation_archived), isPinned: metadata?.is_pinned ?? msgs.some(message => message.conversation_pinned), learningActivity: metadata?.learning_activity };
    }).sort((a, b) => (Date.parse(a.lastTime) || 0) - (Date.parse(b.lastTime) || 0));
  }, []);

  const registerBlockConversation = useCallback((row: BlockConversationMetadata, session?: ConversationSession): ConversationSession => {
    const id = row.conversation_id;
    if (!sessionIdsRef.current.has(id)) sessionIdsRef.current.set(id, sessionIdsRef.current.size);
    sessionMetadataRef.current.set(id, row);
    return {
      id: sessionIdsRef.current.get(id)!,
      conversationId: id,
      projectId: row.project_id,
      label: row.title || session?.label || t('对话'),
      title: row.title,
      isPinned: row.is_pinned,
      projectArchived: session?.projectArchived,
      reading: session?.reading,
      messages: session?.messages ?? [],
      messageCount: session?.messageCount,
      hasTeaching: session?.hasTeaching,
      lastTime: session?.lastTime || row.updated_at,
      learningActivity: row.learning_activity,
    };
  }, []);

  const fetchHistorySessions = useCallback(async (botId: number, config?: { timeout?: number }) => {
    const [history, blockConversations] = await Promise.all([
      api.get<Message[]>('/ai/history/', { ...config, params: { bot_id: botId, course_id: options.courseId, summary: 1 } }),
      options.enableProjects
        ? api.get<BlockConversationMetadata[]>('/ai/conversations/', { ...config, params: { bot_id: botId, block_bound: 1 } })
        : null,
    ]);
    if (userId && options.recoverDrafts !== false) {
      const saved = readRecovery(recoveryScope(userId, botId) + (options.courseId ? `:course:${options.courseId}` : ''));
      const id = options.enableProjects ? xiaoYuStartupId(saved) : saved.lastConversationId;
      const index = history.data.findIndex(row => row.message_count && row.conversation_id === id && !row.conversation_project);
      if (id && index >= 0) {
        const { data } = await api.get<Message[]>('/ai/history/', { ...config, params: { bot_id: botId, course_id: options.courseId, conversation_id: id } });
        if (data.length) data[data.length - 1].reading_position = history.data[index].reading_position;
        history.data = history.data.filter((_, i) => i !== index).concat(data);
      }
    }
    const messages = restoreVisualSteps(history.data.filter(message => message.content !== '[Thinking...]')
      .map(message => ({ ...message, visible: true })));
    return { messages, blockConversations: blockConversations?.data ?? [] };
  }, [options.courseId, options.enableProjects, options.recoverDrafts, userId]);

  const groupHistorySessions = useCallback(({ messages, blockConversations }: Awaited<ReturnType<typeof fetchHistorySessions>>) => {
    const grouped = groupIntoSessions(messages);
    const rows = new Map(blockConversations.map(row => [row.conversation_id, row]));
    const sessions = grouped.map(session => {
      const row = session.conversationId ? rows.get(session.conversationId) : undefined;
      if (!row) return session;
      rows.delete(row.conversation_id);
      return registerBlockConversation(row, session);
    });
    return [...sessions, ...Array.from(rows.values(), row => registerBlockConversation(row))]
      .sort((a, b) => (Date.parse(a.lastTime) || 0) - (Date.parse(b.lastTime) || 0));
  }, [groupIntoSessions, registerBlockConversation]);

  const syncSession = useCallback((id: string, nextMessages: Message[], nextProjectId?: number | null) => {
    if (!nextMessages.length) return;
    const current = groupIntoSessions(nextMessages.map(message => ({ ...message, conversation_id: id })))[0];
    if (!current) return;
    current.messages = nextMessages;
    setSessions(previous => {
      const existing = previous.find(session => session.conversationId === id);
      const currentProjectId = nextProjectId !== undefined ? nextProjectId : current.projectId ?? existing?.projectId ?? null;
      const updated = existing ? { ...existing, ...current, projectId: currentProjectId } : { ...current, projectId: currentProjectId };
      return [...previous.filter(session => session.conversationId !== id), updated]
        .sort((a, b) => (Date.parse(a.lastTime) || 0) - (Date.parse(b.lastTime) || 0));
    });
    if (id === conversationIdRef.current) setActiveSessionId(current.id);
  }, [groupIntoSessions]);

  const updateConversationMessages = useCallback((id: string, updater: (previous: Message[]) => Message[]) => {
    if (id === conversationIdRef.current) {
      const next = updater(messagesRef.current);
      messagesRef.current = next;
      messageBuffersRef.current.set(id, next);
      // Update sidebar snapshots at message boundaries, before history can refresh.
      const key = `${id}:${projectIdRef.current ?? ''}:${next.length}:${next[next.length - 1]?._id ?? ''}`;
      if (sessionSyncKeyRef.current !== key) {
        sessionSyncKeyRef.current = key;
        ++sessionsRevisionRef.current;
        syncSession(id, next, projectIdRef.current);
      }
      setMessages(next);
      return next;
    }
    const next = updater(messageBuffersRef.current.get(id) ?? []);
    messageBuffersRef.current.set(id, next);
    return next;
  }, [syncSession]);

  const presentLesson = useCallback(async (id: string, message: Message, active: () => boolean) => {
    const parts = message.content.split(/\n\n+(?!\s*\|)/);
    const show = (content: string, presenting: boolean) => updateConversationMessages(id, rows =>
      upsertChatMessage(rows, { ...message, _id: message._id!, content, presenting }));
    for (let index = 1; index < parts.length && !prefersReducedMotion(); index++) {
      if (!active()) return;
      if (conversationIdRef.current !== id) break;
      const content = parts.slice(0, index).join('\n\n');
      if ((content.match(/\$\$|\x60\x60\x60/g)?.length ?? 0) % 2) continue;
      show(content, true);
      let remaining = Math.min(5000, 900 + parts[index - 1].length * 38);
      while (remaining > 0 && active() && conversationIdRef.current === id) {
        await new Promise(resolve => setTimeout(resolve, 150));
        const pane = scrollRef.current;
        const answering = /[?？]$/.test(content.trimEnd()) && inputValueRef.current.trim();
        if (!answering && !readingBranch.current && followScrollRef.current && !document.hidden &&
            !pane?.querySelector('[data-board-review]') && (window.getSelection()?.isCollapsed !== false || !pane?.contains(window.getSelection()!.anchorNode))) {
          remaining -= 150;
        }
      }
    }
    if (active()) show(message.content, false);
  }, [updateConversationMessages]);

  // Another device may still be running the last turn. Read its receipt without submitting it again.
  const last = messages[messages.length - 1];
  const [receiptRevision, checkReceipts] = useState(0);
  const historyRequest = last?.role === 'user' && last.id && last.conversation_id === conversationId
    ? last.metadata?.runtime_request_id : undefined;
  useEffect(() => {
    const localRequest = pendingSendsRef.current.get(conversationId);
    const remoteRequest = localRequest?.id ?? historyRequest;
    if (loading || !userId || typeof remoteRequest !== 'string' || stoppedRequests.current.has(remoteRequest) || !/^[a-f0-9-]{36}$/i.test(remoteRequest)) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    const recover = async () => {
      const { data } = await api.get(`/ai/chat-requests/${remoteRequest}/`, { signal: controller.signal });
      if (controller.signal.aborted || userId !== useAuthStore.getState().user?.id
          || conversationIdRef.current !== conversationId || generatingRef.current.has(conversationId)) return;
      if (data.status === 'pending') {
        timer = setTimeout(() => void recover().catch(() => {}), 3000);
        return;
      }
      const reply = data.response;
      if (data.status === 'failed' && localRequest && !localRequest.resume && !localRequest.serverMessageId && !options.enableProjects) {
        pendingSendsRef.current.delete(conversationId);
        saveRecovery(scopeRef.current, conversationId, { pending: undefined });
      }
      if (data.status !== 'completed' || reply?.conversation_id !== conversationId || !reply.message_id) return;
      if (pendingSendsRef.current.get(conversationId)?.id === remoteRequest) {
        pendingSendsRef.current.delete(conversationId);
        const saved = readRecovery(scopeRef.current).conversations[conversationId];
        const restore = saved?.draft === localRequest?.text && inputValueRef.current === localRequest?.text;
        saveRecovery(scopeRef.current, conversationId, { pending: undefined });
        if (restore) setInput('');
      }
      updateConversationMessages(conversationId, rows => {
        if (rows.some(row => row.id === reply.message_id)) return rows;
        rows = rows.filter(row => row.metadata?.partialRequest !== remoteRequest);
        const userMessageId = reply.user_message?.message_id ?? localRequest?.serverMessageId;
        const needsQuestion = localRequest && !rows.some(row =>
          (userMessageId && row.id === userMessageId) || row.metadata?.runtime_request_id === remoteRequest);
        return [...rows, ...(needsQuestion ? [{ id: userMessageId, role: 'user' as const,
          content: localRequest.text, conversation_id: conversationId, visible: true }] : []), { id: reply.message_id, role: 'assistant', conversation_id: conversationId, visible: true,
          content: reply.full_content, metadata: reply.metadata, conversation_title: reply.conversation_title,
          timestamp: new Date().toISOString() },
        ];
      });
    };
    const resume = () => { clearTimeout(timer); void recover().catch(() => {}); };
    resume();
    window.addEventListener('online', resume);
    return () => { controller.abort(); clearTimeout(timer); window.removeEventListener('online', resume); };
  }, [conversationId, loading, historyRequest, receiptRevision, setInput, updateConversationMessages, userId]);

  const stopReply = useCallback((priority = false) => {
    const id = conversationIdRef.current;
    if (!generatingRef.current.has(id)) return;
    const entry = streamsRef.current.get(id);
    entry?.controller.abort();
    entry?.reveal.dispose();
    entry?.smoother?.dispose();
    streamsRef.current.delete(id);
    sendCountsRef.current.set(id, (sendCountsRef.current.get(id) ?? 0) + 1);
    const request = pendingSendsRef.current.get(id);
    if (request) stoppedRequests.current.add(request.id);
    pendingSendsRef.current.delete(id);
    saveRecovery(scopeRef.current, id, { pending: undefined });
    updateConversationMessages(id, rows => rows.map(row => row.streaming || row.presenting
      ? { ...row, streaming: false, presenting: false } : row));
    setConversationThinkingStage(id, null);
    setTaskList(null);
    markGenerating(id, null, !priority);
  }, [markGenerating, setConversationThinkingStage, updateConversationMessages]);

  const abortStream = useCallback((id: string) => {
    queueRef.current.filter(item => item.conversationId === id).forEach(item => item.start(false));
    queueRef.current = queueRef.current.filter(item => item.conversationId !== id);
    setQueued(queueRef.current);
    const entry = streamsRef.current.get(id);
    if (entry) {
      streamsRef.current.delete(id);
      entry.controller.abort();
      entry.reveal.dispose();
      entry.smoother?.dispose();
    }
    // 让仍在 beforeSend 里的请求在恢复后看到自己已失效。
    sendCountsRef.current.set(id, (sendCountsRef.current.get(id) ?? 0) + 1);
    updateConversationMessages(id, previous => previous.filter(message => !message.streaming));
    setConversationThinkingStage(id, null);
    markGenerating(id, null);
  }, [markGenerating, setConversationThinkingStage, updateConversationMessages]);

  // A delayed render can lag behind the stream. Keep all writes on the current conversation buffer.
  const setCurrentMessages = useCallback<typeof setMessages>(value => {
    updateConversationMessages(conversationIdRef.current, previous => typeof value === 'function' ? value(previous) : value);
  }, [updateConversationMessages]);

  useEffect(() => {
    onDoneRef.current = options.onDone;
    onRunSettledRef.current = options.onRunSettled;
    onStepDoneRef.current = options.onStepDone;
    onStepDoneEffectRef.current = options.onStepDoneEffect;
    onStepQuestionsRef.current = options.onStepQuestions;
    onAllVisualsRef.current = options.onAllVisuals;
    getExtraPayloadRef.current = options.getExtraPayload;
    beforeSendRef.current = options.beforeSend;
    projectIdRef.current = projectId;
    conversationIdRef.current = conversationId;
  }, [options.onDone, options.onRunSettled, options.onStepDone, options.onStepDoneEffect, options.onStepQuestions, options.onAllVisuals, options.getExtraPayload, options.beforeSend, projectId, conversationId]);

  const hasConversation = activeSessionId !== null || messages.some(m => m.role === 'user');

  // ── Drag resize ──

  const handleDragStart = useCallback((e: React.MouseEvent) => {
    isDragging.current = true;
    setDragging(true);
    dragStartX.current = e.clientX;
    dragStartWidth.current = chatWidth;
    document.body.style.cursor = 'col-resize';

    const handleMouseMove = (e: MouseEvent) => {
      if (!isDragging.current) return;
      const delta = dragStartX.current - e.clientX;
      const newWidth = Math.min(Math.max(dragStartWidth.current + delta, 280), Math.round(window.innerWidth * 0.5));
      setChatWidth(newWidth);
    };

    const handleMouseUp = () => {
      isDragging.current = false;
      setDragging(false);
      document.body.style.cursor = '';
      document.removeEventListener('mousemove', handleMouseMove);
      document.removeEventListener('mouseup', handleMouseUp);
    };

    document.addEventListener('mousemove', handleMouseMove);
    document.addEventListener('mouseup', handleMouseUp);
  }, [chatWidth]);

  // ── Session management ──

  const handleLoadSession = useCallback(async (session: ConversationSession, initial = false, preferRemote = false, openedAfter?: number) => {
    const version = ++selectionVersionRef.current;
    if (session.conversationId && session.messageCount && !session.messages.length && !messageBuffersRef.current.get(session.conversationId)?.length) {
      const epoch = recoveryEpochRef.current;
      try {
        const { data } = await api.get<Message[]>('/ai/history/', { params: { bot_id: bot?.id, course_id: options.courseId, conversation_id: session.conversationId } });
        if (epoch !== recoveryEpochRef.current || version !== selectionVersionRef.current || userId !== useAuthStore.getState().user?.id) return;
        session = { ...session, messages: restoreVisualSteps(data.filter(row => row.content !== '[Thinking...]')), messageCount: undefined };
        setSessions(rows => rows.map(row => row.id === session.id ? session : row));
        preferRemote = true;
      } catch {
        if (version === selectionVersionRef.current) toast.error(t('对话加载失败，请重试。'));
        return;
      }
    }
    if (!initial) messageBuffersRef.current.set(conversationIdRef.current, messagesRef.current);
    const id = session.conversationId || session.messages.find(message => message.conversation_id)?.conversation_id || crypto.randomUUID();
    resumeReading.current = !initial && openedAfter === undefined ? session.reading : undefined;
    setConversationId(id);
    const next = (preferRemote && !streamsRef.current.has(id) ? session.messages : messageBuffersRef.current.get(id) ?? session.messages)
      .map(message => ({ ...message, conversation_id: id, visible: true }));
    const opened = next.at(-1);
    const startLesson = openedAfter !== undefined && opened?.metadata?.ulp && opened.metadata.ulp.revision > openedAfter &&
      !generatingRef.current.has(id) && opened.content.includes('\n\n');
    if (startLesson) opened._id = crypto.randomUUID();
    messagesRef.current = next;
    messageBuffersRef.current.set(id, next);
    setMessages(next);
    if (!scopeRef.current && !initial) setInput('');
    setTaskList(taskListsRef.current.get(id) ?? null);
    setActiveSessionId(session.id);
    setProjectId(session.projectId ?? null);
    setSessionOpen(false);
    if (startLesson) {
      const run = crypto.randomUUID();
      const active = () => generatingRef.current.get(id) === run;
      markGenerating(id, run);
      void presentLesson(id, opened, active).finally(() => { if (active()) markGenerating(id, null); });
    }
  }, [setConversationId, setProjectId, bot?.id, userId, options.courseId, markGenerating, presentLesson]);

  const handleRefreshSessions = useCallback(async () => {
    if (!bot) return;
    const revision = ++sessionsRevisionRef.current;
    try {
      const history = await fetchHistorySessions(bot.id);
      if (revision !== sessionsRevisionRef.current) return;
      const serverSessions = groupHistorySessions(history);
      setSessions(previous => {
        const merged = new Map<string, ConversationSession>();
        for (const session of serverSessions) {
          const key = session.conversationId || `session:${session.id}`;
          const buffered = session.conversationId ? messageBuffersRef.current.get(session.conversationId) : undefined;
          merged.set(key, buffered?.length
            ? { ...session, messages: buffered, lastTime: buffered[buffered.length - 1]?.timestamp || session.lastTime }
            : session);
        }
        for (const session of previous) {
          if (!session.conversationId) continue;
          if (streamsRef.current.has(session.conversationId) || messageBuffersRef.current.has(session.conversationId)
              || session.conversationId === conversationIdRef.current) {
            const key = session.conversationId;
            if (!merged.has(key)) merged.set(key, session);
          }
        }
        return [...merged.values()].sort((a, b) => (Date.parse(a.lastTime) || 0) - (Date.parse(b.lastTime) || 0));
      });
    } catch (e) { console.error('[useAgentConversation] history fetch failed:', e); }
  }, [bot, fetchHistorySessions, groupHistorySessions]);

  const handleOpenBlockSession = useCallback(async (targetProjectId: number, title: string, activity: BlockActivity,
    existingSession?: ConversationSession) => {
    if (!bot || !options.enableProjects) return false;
    const sequence = ++blockOpenSequenceRef.current;
    const selection = getSelectionVersion();
    const epoch = recoveryEpochRef.current;
    const isCurrent = () => sequence === blockOpenSequenceRef.current && getSelectionVersion() === selection
      && recoveryEpochRef.current === epoch && useAuthStore.getState().user?.id === userId;
    const bound = sessions.find(session => session.projectId === targetProjectId && session.learningActivity?.block_id === activity.block_id);
    if (bound && bound.learningActivity?.stage_id === activity.stage_id && bound.learningActivity?.version_id === activity.version_id) {
      handleLoadSession(bound);
      return true;
    }
    const legacy = existingSession ?? sessions.find(session => session.projectId === targetProjectId
      && !session.learningActivity?.block_id && (session.title || session.label) === title);
    try {
      const { data } = await api.post<BlockConversationMetadata>(`/ai/projects/${targetProjectId}/block-conversations/`, {
        bot_id: bot.id, title, learning_activity: activity, conversation_id: legacy?.conversationId,
      });
      if (recoveryEpochRef.current !== epoch || useAuthStore.getState().user?.id !== userId) return false;
      const existing = sessions.find(session => session.conversationId === data.conversation_id);
      let session = registerBlockConversation(data, existing);
      const needsHistory = !!data.message_count && !session.messages.length && !messageBuffersRef.current.get(data.conversation_id)?.length;
      if (needsHistory) {
        const { data: history } = await api.get<Message[]>('/ai/history/', { params: { bot_id: bot.id, conversation_id: data.conversation_id } });
        if (recoveryEpochRef.current !== epoch || useAuthStore.getState().user?.id !== userId) return false;
        session = registerBlockConversation(data, groupIntoSessions(restoreVisualSteps(history.filter(message => message.content !== '[Thinking...]')))[0]);
      }
      ++sessionsRevisionRef.current;
      setSessions(previous => [...previous.filter(item => item.conversationId !== session.conversationId), session]);
      if (!isCurrent()) return false;
      handleLoadSession(session, false, needsHistory);
      return true;
    } catch {
      if (isCurrent()) toast.error(t('知识块对话暂时无法打开，请重试。'));
      return false;
    }
  }, [bot, getSelectionVersion, groupIntoSessions, handleLoadSession, options.enableProjects, registerBlockConversation, sessions, userId]);

  const syncFeedback = useCallback((messageId: number, feedback: boolean | null) => {
    if (!messageBuffersRef.current.has(conversationId)) return;
    const next = updateConversationMessages(conversationId, rows =>
      rows.map(row => row.id === messageId ? { ...row, feedback } : row));
    setSessions(previous => previous.map(session =>
      session.conversationId === conversationId ? { ...session, messages: next } : session));
  }, [conversationId, updateConversationMessages]);

  const deleteMessages = useCallback(async (messageIds: number[]) => {
    const id = conversationIdRef.current;
    const epoch = recoveryEpochRef.current;
    try {
      await api.post('/ai/messages/delete/', { message_ids: messageIds });
      if (epoch !== recoveryEpochRef.current) return false;
      const removed = new Set(messageIds);
      const next = updateConversationMessages(id, rows => rows.filter(row => !row.id || !removed.has(row.id)));
      if (!next.length) {
        setSessions(previous => previous.flatMap(session => session.conversationId !== id
          ? [session] : session.learningActivity ? [{ ...session, messages: [] }] : []));
        if (id === conversationIdRef.current && !sessionMetadataRef.current.get(id)?.learning_activity) setActiveSessionId(null);
      } else if (id !== conversationIdRef.current) syncSession(id, next);
      return true;
    } catch {
      toast.error(t('删除失败，请重试'));
      return false;
    }
  }, [syncSession, updateConversationMessages]);

  const handleDeleteSession = useCallback(async (session: ConversationSession) => {
    if (!session.conversationId) return;
    const id = session.conversationId;
    const scope = scopeRef.current;
    const epoch = recoveryEpochRef.current;
    try {
      await api.post('/ai/delete-conversation/', { conversation_id: id });
      deleteRecovery(scope, id);
      if (epoch !== recoveryEpochRef.current) return;
      ++sessionsRevisionRef.current;
      abortStream(id);
      messageBuffersRef.current.delete(id);
      readingPositions.current.delete(id);
      sessionMetadataRef.current.delete(id);
      taskListsRef.current.delete(id);
      thinkingStagesRef.current.delete(id);
      pendingSendsRef.current.delete(id);
      sendCountsRef.current.delete(id);
      setSessions(prev => prev.filter(s => s.conversationId !== id));
      if (conversationIdRef.current === id) {
        messagesRef.current = [];
        setMessages([]);
        if (!scopeRef.current) setInput('');
        setTaskList(null);
        setActiveSessionId(null);
        setConversationId(crypto.randomUUID());
        setProjectId(session.projectId ?? null);
      }
      toast.success(t('对话已删除'));
    } catch {
      toast.error(t('删除失败，请重试'));
    }
  }, [abortStream, setConversationId, setProjectId]);

  const updateMessage = useCallback(async (messageId: number, change: { important: boolean } | { revisited: true } | { field: 'board_step' | 'lesson_step'; step: number | null }) => {
    const id = conversationIdRef.current;
    const epoch = recoveryEpochRef.current;
    try {
      const { data } = await api.patch('/ai/messages/' + messageId + '/', change);
      if (epoch !== recoveryEpochRef.current) return;
      const next = updateConversationMessages(id, rows => rows.map(row => row.id !== messageId ? row :
        { ...row, metadata: { ...row.metadata, ...data } }));
      syncSession(id, next);
      return true;
    } catch { toast.error(t('标记保存失败，请重试。')); }
  }, [updateConversationMessages, syncSession]);

  const handleUpdateSession = useCallback(async (session: ConversationSession, patch: ConversationPatch) => {
    if (!session.conversationId) return false;
    ++sessionsRevisionRef.current;
    const epoch = recoveryEpochRef.current;
    try {
      const { data } = await api.patch<ConversationPatch>(`/ai/conversations/${session.conversationId}/`, patch);
      if (epoch !== recoveryEpochRef.current) return false;
      ++sessionsRevisionRef.current;
      sessionMetadataRef.current.set(session.conversationId, { ...sessionMetadataRef.current.get(session.conversationId), ...patch, subject: data.subject, is_pinned: data.is_pinned, is_archived: data.is_archived, project_id: data.project_id });
      const updateMessage = (message: Message) => ({ ...message, conversation_title: data.title || message.conversation_title, conversation_subject: data.subject, conversation_project: data.project_id, conversation_archived: data.is_archived, conversation_pinned: data.is_pinned });
      const buffered = messageBuffersRef.current.get(session.conversationId);
      const patched = (buffered ?? messagesRef.current).map(updateMessage);
      if (buffered) messageBuffersRef.current.set(session.conversationId, patched);
      setSessions(previous => previous.map(item => item.conversationId === session.conversationId
        ? { ...item, subject: data.subject, title: data.title || item.title, label: data.title || item.label, projectId: data.project_id, isArchived: data.is_archived, isPinned: data.is_pinned, messages: item.messages.map(updateMessage) } : item));
      if (conversationIdRef.current === session.conversationId) {
        if (data.project_id !== undefined) setProjectId(data.project_id);
        messagesRef.current = patched;
        messageBuffersRef.current.set(session.conversationId, patched);
        setMessages(patched);
      }
      return true;
    } catch { toast.error(t('对话保存失败，请重试')); return false; }
  }, [setProjectId]);

  // Identity changes invalidate async recovery and every stream before restoring local state.
  useEffect(() => {
    const previous = previousIdentityRef.current;
    previousIdentityRef.current = { userId, botId: bot?.id };
    ++recoveryEpochRef.current;
    scopeRef.current = null;
    if (previous.userId === userId && (!previous.botId || previous.botId === bot?.id)) return;
    streamsRef.current.forEach(entry => { entry.controller.abort(); entry.reveal.dispose(); entry.smoother?.dispose(); });
    streamsRef.current.clear();
    sendCountsRef.current.clear();
    generatingRef.current = new Map();
    messageBuffersRef.current.clear();
    readingPositions.current.clear();
    taskListsRef.current.clear();
    thinkingStagesRef.current.clear();
    pendingSendsRef.current.clear();
    stoppedRequests.current.clear();
    queueRef.current.forEach(item => item.start(false));
    queueRef.current = [];
    setQueued(queueRef.current);
    sessionMetadataRef.current.clear();
    sessionIdsRef.current.clear();
    sessionSyncKeyRef.current = '';
    ++sessionsRevisionRef.current;
    setGeneratingRuns(generatingRef.current);
    messagesRef.current = [];
    setMessages([]);
    setSessions([]);
    setActiveSessionId(null);
    setTaskList(null);
    setThinkingStage(null);
    setProjectId(null);
    inputValueRef.current = '';
    inputRevisionRef.current = 0;
    updateInput('');
    updateCoursePosition(null);
    setConversationId(options.initialConversationId || crypto.randomUUID());
  }, [identity, options.initialConversationId, setConversationId]);

  useEffect(() => {
    if (options.recoverDrafts === false || !initialized || !bot || !userId) return;
    const scope = recoveryScope(userId, bot.id) + (options.courseId ? `:course:${options.courseId}` : '');
    if (scopeRef.current === scope) return;
    const saved = readRecovery(scope);
    scopeRef.current = scope;
    for (const [id, record] of Object.entries(saved.conversations)) {
      if (!record.pending) continue;
      pendingSendsRef.current.set(id, record.pending);
      // Keep the original request ID across reloads without resubmitting the draft.
      if (!generatingRef.current.has(id)) {
        saveRecovery(scope, id, { pending: record.pending,
          draft: record.draft || record.pending.text });
      }
    }
    if (pendingSendsRef.current.size) checkReceipts(n => n + 1);
    // Initialization may have fetched history, but it must not overwrite a newly typed draft.
    const lastId = options.enableProjects ? xiaoYuStartupId(saved) : saved.lastConversationId;
    if (!lastId && saved.lastConversationId && !inputRevisionRef.current) return;
    const lastSession = lastId ? sessions.find(row => row.conversationId === lastId) : undefined;
    const lastProject = lastSession ? lastSession.projectId : lastId && saved.conversations[lastId]?.projectId;
    if (inputRevisionRef.current === 0 && lastId && !(options.enableProjects && lastProject)
        && (!options.initialConversationId || (!saved.conversations[options.initialConversationId]
          && !sessions.some(row => row.conversationId === options.initialConversationId)))) {
      const id = lastId;
      resumeReading.current = lastSession?.reading;
      setConversationId(id);
      const session = lastSession;
      const next = session?.messages ?? [];
      messagesRef.current = next;
      messageBuffersRef.current.set(id, next);
      setMessages(next);
      setActiveSessionId(session?.id ?? null);
      setProjectId(session?.projectId ?? saved.conversations[id]?.projectId ?? null);
    } else if (inputRevisionRef.current === 0) {
      setConversationId(conversationIdRef.current);
    } else {
      saveRecovery(scope, conversationIdRef.current, { draft: inputValueRef.current }, true);
    }
  }, [initialized, identity, bot, userId, options.recoverDrafts, options.courseId, options.initialConversationId, options.enableProjects, sessions, setConversationId, setProjectId]);

  // ── Auto-scroll ──

  const getLatestScrollTop = useCallback((autoFollow = false) => {
    const pane = scrollRef.current;
    if (!pane) return 0;
    // Study history can continue below the conversation inside the same pane.
    const end = scrollEndRef.current?.();
    const contentBottom = end
      ? pane.scrollTop + end.getBoundingClientRect().bottom - pane.getBoundingClientRect().top - pane.clientTop
      : pane.scrollHeight;
    const bottom = Math.max(0, contentBottom - pane.clientHeight);
    // 图表展开后保留正文，手动跳到最新回复仍可直达底部。
    const reply = autoFollow && !end && pane.querySelector('[data-reply-cards]:last-child');
    if (!reply) return bottom;
    const replyTop = pane.scrollTop + reply.getBoundingClientRect().top - pane.getBoundingClientRect().top - 16;
    return Math.min(bottom, Math.max(pane.scrollTop, replyTop));
  }, []);

  const bindScrollPane = useCallback((pane: HTMLDivElement | null, getScrollEnd?: () => HTMLElement | null) => {
    if (!pane) return;
    scrollRef.current = pane;
    scrollEndRef.current = getScrollEnd;
    if (followScrollRef.current) pane.scrollTop = getLatestScrollTop(true);
    lastScrollTop.current = pane.scrollTop;
    let timer: number | undefined;
    let manual: string | undefined;
    const markReading = () => { manual = conversationIdRef.current; };
    const remember = () => {
      if (!manual || manual !== conversationIdRef.current || !pane.clientHeight || readingBranch.current) return;
      manual = undefined;
      const id = conversationIdRef.current;
      const top = pane.getBoundingClientRect().top;
      const bubbles = pane.querySelectorAll<HTMLElement>('[data-message-key]');
      const bubble = followScrollRef.current ? bubbles[bubbles.length - 1]
        : Array.from(bubbles).find(node => node.getBoundingClientRect().bottom > top);
      const message = Number(bubble?.dataset.messageKey);
      if (!bubble || !message || !messagesRef.current.some(row => row.id === message)) return;
      const rect = bubble.getBoundingClientRect();
      const offset = followScrollRef.current ? 1 : Math.max(0, Math.min(1, (top - rect.top) / rect.height));
      void api.patch('/ai/conversations/' + id + '/', { reading_position: { message, offset } }).catch(() => {});
    };
    const inputs = ['wheel', 'touchmove', 'pointerdown', 'keydown'];
    if (!getScrollEnd && options.enableProjects) {
      inputs.forEach(type => pane.addEventListener(type, markReading, { passive: true }));
      window.addEventListener('pagehide', remember);
    }
    const onScroll = () => {
      if (!pane.clientHeight) return;
      const target = smoothTarget.current;
      const previous = lastScrollTop.current;
      lastScrollTop.current = pane.scrollTop;
      if (target !== undefined && pane.scrollTop >= previous && pane.scrollTop < target - 1) return;
      smoothTarget.current = undefined;
      const distance = getLatestScrollTop() - pane.scrollTop;
      followScrollRef.current = (getScrollEnd ? Math.abs(distance) : distance) < CHAT_FOLLOW_DISTANCE;
      if (!getScrollEnd && options.enableProjects) {
        const id = conversationIdRef.current;
        if (followScrollRef.current) readingPositions.current.delete(id);
        else readingPositions.current.set(id, pane.scrollTop);
        if (manual) {
          window.clearTimeout(timer);
          timer = window.setTimeout(remember, 600);
        }
      }
    };
    pane.addEventListener('scroll', onScroll, { passive: true });
    // Keep the latest message above the mobile keyboard as the composer grows.
    const resize = !getScrollEnd && options.enableProjects && readIsMobile() ? new ResizeObserver(() => {
      if (followScrollRef.current && pane.clientHeight) pane.scrollTop = getLatestScrollTop(true);
    }) : null;
    resize?.observe(pane);
    return () => {
      smoothTarget.current = undefined;
      window.clearTimeout(timer);
      inputs.forEach(type => pane.removeEventListener(type, markReading));
      window.removeEventListener('pagehide', remember);
      resize?.disconnect();
      pane.removeEventListener('scroll', onScroll);
      if (scrollRef.current === pane) {
        scrollRef.current = null;
        scrollEndRef.current = undefined;
      }
    };
  }, [getLatestScrollTop, options.enableProjects]);

  useEffect(() => {
    if (!options.enableProjects || !initialized) return;
    const remember = () => {
      const id = conversationIdRef.current;
      if (messagesRef.current.length || inputValueRef.current) {
        saveRecovery(scopeRef.current, id, { scrollTop: readingPositions.current.get(id) }, !readingBranch.current);
      }
    };
    window.addEventListener('pagehide', remember);
    return () => window.removeEventListener('pagehide', remember);
  }, [initialized, options.enableProjects]);

  const scrollToStart = useCallback(() => {
    const pane = scrollRef.current;
    if (!pane) return;
    pane.scrollTop = 0;
    followScrollRef.current = false;
    lastScrollTop.current = 0;
  }, []);

  const followNextReply = useCallback(() => {
    const pane = scrollRef.current;
    if (!pane) return;
    followScrollRef.current = true;
    lastScrollTop.current = pane.scrollTop;
  }, []);

  const scrollToLatest = useCallback((behavior: ScrollBehavior) => {
    const pane = scrollRef.current;
    if (!pane) return;
    pane.scrollTo({ top: scrollEndRef.current ? getLatestScrollTop() : pane.scrollHeight, behavior });
    if (behavior === 'instant') followNextReply();
  }, [followNextReply, getLatestScrollTop]);

  useLayoutEffect(() => {
    smoothTarget.current = undefined;
    followScrollRef.current = !scrollEndRef.current;
    lastScrollTop.current = 0;
    const pane = scrollRef.current;
    const reading = resumeReading.current;
    resumeReading.current = undefined;
    let position = readingPositions.current.get(conversationId);
    if (pane && reading && position === undefined && reading.offset < 1) {
      const node = pane.querySelector<HTMLElement>('[data-message-key="' + reading.message + '"]');
      if (node) {
        const rect = node.getBoundingClientRect();
        position = pane.scrollTop + rect.top - pane.getBoundingClientRect().top + rect.height * reading.offset;
      }
    }
    if (position !== undefined && pane && !scrollEndRef.current) {
      followScrollRef.current = false;
      pane.scrollTop = position;
      lastScrollTop.current = pane.scrollTop;
    }
  }, [conversationId]);

  useLayoutEffect(() => {
    const pane = scrollRef.current;
    if (!pane?.clientHeight || !followScrollRef.current || readingBranch.current) return;
    const bottom = getLatestScrollTop(true);
    // A new stream chunk can arrive before the browser dispatches the user's scroll event.
    if (Math.min(lastScrollTop.current, bottom) - pane.scrollTop >= CHAT_FOLLOW_DISTANCE) {
      followScrollRef.current = false;
      return;
    }
    // Retarget only when a new line grows the reply, not on every streamed token.
    const delta = bottom - pane.scrollTop;
    if (delta > 0 && delta < 100 && loading && messages.at(-1)?.streaming && !scrollEndRef.current
        && options.enableProjects && readIsMobile() && !prefersReducedMotion()) {
      if (smoothTarget.current !== bottom) {
        smoothTarget.current = bottom;
        pane.scrollTo({ top: bottom, behavior: 'smooth' });
      }
      return;
    }
    smoothTarget.current = undefined;
    pane.scrollTop = bottom;
    lastScrollTop.current = pane.scrollTop;
  }, [conversationId, messages, loading, getLatestScrollTop, options.enableProjects]);

  // ── SSE streaming ──

  const doSend = useCallback(async (text: string, silent = false, { preserveDraft = false, onDraftSent, onDraftFailed, extras, onExternalDraftDelivered, learningActivity, workbenchSourceIds, cardReply, practiceFollowup }: {
    cardReply?: CardReply;
    practiceFollowup?: number;
    workbenchSourceIds?: string[];
    preserveDraft?: boolean;
    onDraftSent?: () => void;
    onDraftFailed?: () => void;
    extras?: Record<string, unknown>;
    // A study activity can own its own draft while sharing the conversation and composer.
    onExternalDraftDelivered?: () => void;
    learningActivity?: LearningActivityReference;
  } = {}) => {
    if (!bot) return;

    const requestConversationId = conversationIdRef.current;
    const requestProjectId = projectIdRef.current;
    const blockActivity = sessionMetadataRef.current.get(requestConversationId)?.learning_activity;
    const initialExtras = getExtraPayloadRef.current?.() ?? {};
    const activity = learningActivity ?? (initialExtras.learning_activity as LearningActivityReference | undefined);
    const requestIdentity = identityRef.current;
    const requestEpoch = recoveryEpochRef.current;
    const requestUserId = userId;
    const requestScope = scopeRef.current;
    const sentInputRevision = inputRevisionRef.current;
    const queuedSend = generatingRef.current.has(requestConversationId);
    const existingPending = queuedSend ? undefined : pendingSendsRef.current.get(requestConversationId);
    if (queuedSend) {
      const turn = new Promise<boolean>(start => {
        queueRef.current = [...queueRef.current, { conversationId: requestConversationId, text, start }];
        setQueued(queueRef.current);
      });
      if (!preserveDraft && !onExternalDraftDelivered) {
        onDraftSent?.();
        setInput('');
      }
      if (!await turn || requestEpoch !== recoveryEpochRef.current || requestIdentity !== identityRef.current
          || useAuthStore.getState().user?.id !== requestUserId) return;
    }

    const controller = new AbortController();
    const currentSend = (sendCountsRef.current.get(requestConversationId) ?? 0) + 1;
    sendCountsRef.current.set(requestConversationId, currentSend);
    const isRequestActive = () => !controller.signal.aborted
      && sendCountsRef.current.get(requestConversationId) === currentSend
      && recoveryEpochRef.current === requestEpoch
      && identityRef.current === requestIdentity && useAuthStore.getState().user?.id === requestUserId;
    const isVisible = () => requestConversationId === conversationIdRef.current;

    const streamPrefix = crypto.randomUUID();
    markGenerating(requestConversationId, streamPrefix);
    setConversationThinkingStage(requestConversationId, null);
    taskListsRef.current.set(requestConversationId, null);
    if (isVisible()) setTaskList(null);

    try {
      if (isVisible()) await beforeSendRef.current?.();
      if (!isRequestActive()) return;
    } catch (error) {
      if (isRequestActive()) {
        setConversationThinkingStage(requestConversationId, null);
        markGenerating(requestConversationId, null);
        if (queuedSend) onDraftFailed?.();
        if (queuedSend && !preserveDraft && !onExternalDraftDelivered && !inputValueRef.current && isVisible()) setInput(text);
        toast.error(error instanceof Error ? error.message : t('笔记尚未保存，问题已保留，请重试。'));
      }
      return;
    }

    let msgId = 0;
    const nextId = () => `${streamPrefix}_${++msgId}`;
    let streamingId: string | null = null;
    let streamingContent = '';
    let completed = false;
    let streamError: string | null = null;
    let previousMessages = isVisible() ? messagesRef.current : messageBuffersRef.current.get(requestConversationId) ?? [];
    let settled = false;
    const settle = (outcome: 'completed' | 'error') => {
      if (settled) return;
      settled = true;
      onRunSettledRef.current?.(requestConversationId, outcome);
    };

    const lesson = requestProjectId && latestTeaching(previousMessages)?.metadata?.ulp;
    const body: Record<string, unknown> = {
      ...(cardReply ? { card_reply: cardReply } : lesson && { ulp: { revision: lesson.revision } }),
      message: text, bot_id: bot.id, conversation_id: requestConversationId,
      ...(options.enableProjects ? { project_id: requestProjectId } : {}),
      ...(!queuedSend && isVisible() ? getExtraPayloadRef.current?.() ?? {} : initialExtras),
      ...extras,
      ...(practiceFollowup && { practice_followup: practiceFollowup, note_ids: undefined, note_selection: undefined }),
      ...(workbenchSourceIds && { workbench_source_ids: workbenchSourceIds }),
      ...((activity || blockActivity) && {
        learning_activity: activity && blockActivity ? { ...activity, block_id: blockActivity.block_id } : activity ?? blockActivity,
      }),
    };
    let key = JSON.stringify(body);
    if (body.images || body.chat_materials) {
      const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(key));
      if (!isRequestActive()) return;
      key = Array.from(new Uint8Array(digest), byte => byte.toString(16).padStart(2, '0')).join('');
    }
    const pending: PendingSend = existingPending?.key === key ? existingPending : { key, id: crypto.randomUUID(), text, resume: !!body.project_folder_id };
    pendingSendsRef.current.set(requestConversationId, pending);
    if (existingPending && existingPending === pending) {
      previousMessages = previousMessages.filter(row => row.metadata?.partialRequest !== pending.id);
      updateConversationMessages(requestConversationId, () => previousMessages);
    }
    const userMessageId = pending.userMessageId || nextId();
    pending.userMessageId = userMessageId;
    saveRecovery(requestScope, requestConversationId, { pending }, isVisible());
    if (!silent) {
      const userMsg: Message = { _id: userMessageId, role: 'user', content: text, timestamp: new Date().toISOString(), conversation_id: requestConversationId,
        metadata: { course_context: body.course_context, learning_activity: body.learning_activity, chat_images: body.images, chat_materials: body.chat_materials, runtime_request_id: pending.id } };
      updateConversationMessages(requestConversationId, previous => previous.some(row => row._id === userMessageId || (pending.serverMessageId && row.id === pending.serverMessageId)) ? previous : [...previous, userMsg]);
      syncSession(requestConversationId, messageBuffersRef.current.get(requestConversationId) ?? [], requestProjectId);
    }
    if (!preserveDraft && !onExternalDraftDelivered && isVisible() && inputRevisionRef.current === sentInputRevision) {
      onDraftSent?.();
      setInput('');
    }

    const draftRevision = readRecovery(requestScope).conversations[requestConversationId]?.draftRevision;
    const reveal = createRevealQueue({
      isActive: isRequestActive,
      onReveal: (id) => {
        updateConversationMessages(requestConversationId, previous => previous.map(message => message._id === id ? { ...message, visible: true } : message));
      },
    });

    // 流式文字平滑器只服务本次请求，工具轮次继续追加到当前回复。
    let smoother: ReturnType<typeof createStreamSmoother> | null = null;
    const entry: StreamEntry = { controller, reveal, smoother: null };
    streamsRef.current.set(requestConversationId, entry);
    const ensureSmoother = () => {
      if (!smoother) {
        smoother = createStreamSmoother({
          isActive: isRequestActive,
          onUpdate: (content) => {
            if (!streamingId || !isRequestActive()) return;
            const id = streamingId;
            updateConversationMessages(requestConversationId, previous => upsertChatMessage(previous, {
              _id: id, role: 'assistant', content, metadata: { partialRequest: pending.id },
              visible: true, streaming: true, timestamp: new Date().toISOString(),
              conversation_id: requestConversationId,
            }));
          },
        });
        entry.smoother = smoother;
      }
      return smoother;
    };
    const stopSmoother = (content?: string, discard = false) => {
      const current = smoother;
      if (!current) return;
      smoother = null;
      if (entry.smoother === current) entry.smoother = null;
      if (!discard) current.flush(content);
      current.dispose();
    };
    const updateTaskList = (updater: (previous: TaskListData | null) => TaskListData | null) => {
      const next = updater(taskListsRef.current.get(requestConversationId) ?? null);
      taskListsRef.current.set(requestConversationId, next);
      if (isVisible()) setTaskList(next);
    };

    try {
      for await (const payload of readChatStream({
        body: { ...body, request_id: pending.id },
        signal: controller.signal,
        isCurrent: isRequestActive,
      })) {
        if (!isRequestActive()) return;
        try {
          if (payload.type === 'previous_reply') {
            const reply = payload.reply;
            if (stoppedRequests.current.has(reply.request_id)) continue;
            const last = previousMessages.at(-1);
            if (last?.role === 'user' && last.id && last.id === reply.user_message?.message_id && reply.message_id) {
              const answer: Message = { id: reply.message_id, role: 'assistant', content: reply.full_content,
                conversation_id: requestConversationId, visible: true, metadata: reply.metadata };
              const insertAt = previousMessages.length;
              previousMessages = [...previousMessages, answer];
              updateConversationMessages(requestConversationId, rows => [...previousMessages, ...rows.slice(insertAt)]);
            }
          } else if (payload.type === 'project_file_request') {
            const bridge = window.unimindDesktop?.projectFiles;
            const folderId = body.project_folder_id;
            if (bridge && requestProjectId && typeof folderId === 'string' && payload.folder_id === folderId
                && typeof payload.operation_id === 'string') {
              const projectId = requestProjectId;
              void bridge({ projectId, action: 'execute', folderId, operationId: payload.operation_id }).then(result => {
                if (!result) return;
                window.dispatchEvent(new CustomEvent('unimind:project-file-written', { detail: { projectId, path: result.path } }));
                if (isRequestActive()) toast.success(t('已保存 {0}', { 0: result.path }), {
                  action: { label: t('打开文件'), onClick: () => {
                    void bridge({ projectId, action: 'open', folderId, path: result.path }).catch(() => toast.error(t('无法打开本地文件。')));
                  } },
                  cancel: { label: t('在资料树中定位'), onClick: () => {
                    window.dispatchEvent(new CustomEvent('unimind:locate-project-file', { detail: { projectId, path: result.path } }));
                  } },
                });
              }).catch(() => { if (isRequestActive()) toast.error(t('本地文件操作未完成。')); });
            }
          } else if (payload.type === 'user_message') {
            pending.serverMessageId = payload.message_id;
            saveRecovery(requestScope, requestConversationId, { pending });
            updateConversationMessages(requestConversationId, previous => previous.map(message => message._id === userMessageId ? { ...message, id: payload.message_id, metadata: payload.metadata } : message));
          } else if (payload.type === 'thinking_stage') {
            const stage = parseThinkingStage(payload.stage);
            if (stage) setConversationThinkingStage(requestConversationId, stage);
          } else if (payload.type === 'message' && payload.content) {
            setConversationThinkingStage(requestConversationId, null);
            if (streamingId) {
              const id = streamingId;
              // 轮次边界先收尾文字，避免残留帧把内容回写并与后续工具卡片交错。
              stopSmoother(payload.content);
              updateConversationMessages(requestConversationId, previous => upsertChatMessage(previous, {
                _id: id, role: 'assistant', content: payload.content,
                visible: true, streaming: false, timestamp: new Date().toISOString(),
                conversation_id: requestConversationId,
              }));
              streamingId = null;
              streamingContent = '';
              continue;
            }
            const id = nextId();
            updateConversationMessages(requestConversationId, previous => [...previous, {
              _id: id,
              role: 'assistant' as const,
              content: payload.content,
              visible: false,
              timestamp: new Date().toISOString(),
              conversation_id: requestConversationId,
            }]);
            // scheduleShow 在 updater 外调用，用 rAF 确保 DOM 更新
            requestAnimationFrame(() => {
              if (!isRequestActive()) return;
              updateConversationMessages(requestConversationId, previous => {
                const pos = previous.findIndex(message => message._id === id);
                if (pos >= 0) reveal.schedule(id, pos);
                return previous;
              });
            });
          } else if (payload.type === 'step') {
            const step = payload as AgentStep;
            updateTaskList(previous => reduceToolRun(previous, step));

            // render_visual 的 visual 数据由下方 step.status 块统一处理：
            //   running   → 创建带 toolStep 的消息，scheduleShow 淡入
            //   terminal  → 更新 toolStep，成功时再处理 visual 和 questions
            if (step.status === 'running') {
              updateConversationMessages(requestConversationId, previous => {
                // 同一 call_id 已存在则更新（进度事件），否则新建
                const existingIdx = previous.findIndex(message => message.toolStep?.call_id === step.call_id);
                if (existingIdx >= 0) {
                  const updated = [...previous];
                  updated[existingIdx] = { ...updated[existingIdx], toolStep: step };
                  return updated;
                }
                return [...previous, {
                  _id: nextId(),
                  role: 'assistant' as const,
                  content: '',
                  toolStep: step,
                  visible: false,
                  timestamp: new Date().toISOString(),
                  conversation_id: requestConversationId,
                }];
              });
              requestAnimationFrame(() => {
                if (!isRequestActive()) return;
                updateConversationMessages(requestConversationId, previous => {
                  const pos = previous.findIndex(message => message.toolStep?.call_id === step.call_id);
                  const targetId = pos >= 0 ? previous[pos]._id : undefined;
                  if (targetId) reveal.schedule(targetId, pos);
                  return previous;
                });
              });
            } else if (step.status === 'succeeded' || step.status === 'failed') {
              if (step.status === 'succeeded' && onStepDoneRef.current) {
                updateConversationMessages(requestConversationId, previous => onStepDoneRef.current!(step, previous) || previous);
              } else {
                updateConversationMessages(requestConversationId, previous => previous.map(message =>
                  message.toolStep?.call_id === step.call_id ? { ...message, toolStep: step } : message
                ));
              }
              if (step.status === 'succeeded') {
                if (isVisible()) onStepDoneEffectRef.current?.(step);
              }
              if (step.status === 'succeeded' && step.questions?.length && isVisible()) {
                onStepQuestionsRef.current?.(step.questions);
              }
            }
          } else if (payload.type === 'text_reset') {
            setConversationThinkingStage(requestConversationId, null);
            streamingContent = typeof payload.content === 'string' ? payload.content : '';
            if (streamingContent) {
              streamingId ??= nextId();
              ensureSmoother().flush(streamingContent);
            } else {
              stopSmoother(undefined, true);
              if (streamingId) {
                const id = streamingId;
                updateConversationMessages(requestConversationId, previous => previous.filter(message => message._id !== id));
              }
              streamingId = null;
            }
          } else if (payload.type === 'text_delta') {
            if (!payload.delta) continue;
            setConversationThinkingStage(requestConversationId, 'responding');
            streamingId ??= nextId();
            streamingContent += payload.delta;
            ensureSmoother().push(streamingContent);
          } else if (payload.done) {
            if (payload.is_error) {
              streamError = typeof payload.full_content === 'string' && payload.full_content.trim()
                ? t(payload.full_content) : t('请求失败，请稍后重试。');
              break;
            }
            completed = true;
            notifyDesktop({ kind: 'chat', title: t('小宇已完成回复'), body: t('打开 UniMind 查看回复。'), route: options.courseId ? `/course/${options.courseId}?conversation=${requestConversationId}` : '/xiaoyu' });
            pendingSendsRef.current.delete(requestConversationId);
            saveRecovery(requestScope, requestConversationId, { pending: undefined });
            updateTaskList(previous => completeToolRun(previous, payload.run_id));
            const finalContent = payload.full_content || '';
            const board = payload.metadata?.dsh_cards?.some((card: VisualData) => card.type === 'storyboard');
            if ((payload.metadata?.ulp || board) && finalContent && !streamingId && isVisible() && !prefersReducedMotion()) {
              streamingId = nextId();
              await presentLesson(requestConversationId, {
                _id: streamingId, role: 'assistant', content: finalContent, visible: true, streaming: false,
                id: payload.message_id, metadata: payload.metadata, conversation_id: requestConversationId,
              }, isRequestActive);
              if (!isRequestActive()) return;
            }
            if (finalContent && streamingId) {
              const id = streamingId;
              // 先补全逐字泵，再写 metadata，避免残留帧覆盖最终内容。
              stopSmoother(finalContent);
              updateConversationMessages(requestConversationId, previous => upsertChatMessage(previous, {
                _id: id, id: payload.message_id, role: 'assistant',
                content: finalContent, visible: true, streaming: false, presenting: false,
                conversation_title: sessionMetadataRef.current.get(requestConversationId)?.title ?? payload.conversation_title ?? undefined,
                metadata: payload.metadata || undefined,
              }));
              streamingId = null;
              streamingContent = '';
            } else if (finalContent) {
              // 最终消息也通过 scheduleShow 排队，确保出现在中间消息和 tool steps 之后
              const id = nextId();
              updateConversationMessages(requestConversationId, previous => [...previous, {
                _id: id,
                id: payload.message_id,
                role: 'assistant' as const,
                content: finalContent,
                conversation_title: sessionMetadataRef.current.get(requestConversationId)?.title ?? payload.conversation_title ?? undefined,
                metadata: payload.metadata || undefined,
                visible: false,
                timestamp: new Date().toISOString(),
                conversation_id: requestConversationId,
              }]);
              requestAnimationFrame(() => {
                if (!isRequestActive()) return;
                updateConversationMessages(requestConversationId, previous => {
                  const pos = previous.findIndex(message => message._id === id);
                  if (pos >= 0) reveal.schedule(id, pos);
                  return previous;
                });
              });
            } else if (payload.has_intermediate) {
              // 中间消息已展示全部内容，不需空最终气泡
            }
            // Notify parent about visuals from done event metadata
            const doneVisuals = payload.metadata?.all_visuals || (payload.metadata?.visual ? [payload.metadata.visual] : []);
            if (doneVisuals.length && isVisible()) {
              onAllVisualsRef.current?.(doneVisuals);
            }
            if (isVisible()) onDoneRef.current?.();
            settle('completed');
            break;
          }
        } catch { /* skip malformed SSE events */ }
      }
    } catch (error) {
      if (!(error instanceof Error && error.name === 'AbortError')) {
        streamError = error instanceof Error && error.message.trim()
          ? t(error.message) : t('请求失败，请稍后重试。');
      }
    } finally {
      reveal.dispose();
      stopSmoother(completed ? streamingContent : undefined, !completed);
      if (streamsRef.current.get(requestConversationId) === entry) streamsRef.current.delete(requestConversationId);
      if (isRequestActive()) {
        setConversationThinkingStage(requestConversationId, null);
        markGenerating(requestConversationId, null);
        if (!completed) {
          updateTaskList(() => null);
          onDraftFailed?.();
          updateConversationMessages(requestConversationId, rows => rows.map(row =>
            row.streaming ? { ...row, streaming: false } : row));
          const saved = readRecovery(requestScope).conversations[requestConversationId];
          const restoreDraft = !preserveDraft && !onExternalDraftDelivered && saved?.draftRevision === draftRevision && !saved?.draft;
          saveRecovery(requestScope, requestConversationId, {
            pending, ...(restoreDraft ? { draft: text } : {}),
          });
          if (isVisible() && !inputValueRef.current && (restoreDraft || (!requestScope && !preserveDraft))) setInput(text);
          checkReceipts(n => n + 1);
          if (isVisible()) toast.error(streamError || t('回复流已中断。'));
          settle('error');
        } else {
          onExternalDraftDelivered?.();
          updateConversationMessages(requestConversationId, previous => previous.map(message =>
            message.visible === false || message.streaming ? { ...message, visible: true, streaming: false } : message
          ));
        }
        syncSession(requestConversationId, messageBuffersRef.current.get(requestConversationId) ?? []);
      }
    }
  }, [bot, userId, markGenerating, presentLesson, setConversationThinkingStage, options.enableProjects, options.courseId, syncSession, updateConversationMessages, setInput]);

  // ── Handlers ──

  const recoverMissingConversation = useCallback((id: string) => {
    const scope = scopeRef.current;
    if (!scope || useAuthStore.getState().user?.id !== userId
        || id !== conversationIdRef.current || messagesRef.current.length || sessionMetadataRef.current.get(id)?.learning_activity) return false;
    const draft = inputValueRef.current;
    const nextId = crypto.randomUUID();
    deleteRecovery(scope, id);
    pendingSendsRef.current.delete(id);
    setConversationId(nextId);
    saveRecovery(scope, nextId, { projectId: projectIdRef.current });
    setInput(draft);
    return true;
  }, [userId, setConversationId, setInput]);

  const handleReset = useCallback((notify = true) => {
    if (!bot) return;
    // 保留原会话的后台流；只清空当前视图并新建会话。
    messageBuffersRef.current.set(conversationIdRef.current, messagesRef.current);
    messagesRef.current = [];
    setMessages([]);
    if (!scopeRef.current) setInput('');
    setTaskList(null);
    setActiveSessionId(null);
    setConversationId(crypto.randomUUID());
    setProjectId(null);
    if (notify) toast.success(resetMessage);
  }, [bot, resetMessage, setConversationId, setProjectId]);

  const handleSkillSelect = useCallback((prompt: string) => {
    setInput(prompt);
    setSkillOpen(false);
    setTimeout(() => inputRef.current?.focus(), 0);
  }, []);

  // ── Cleanup on unmount ──

  useEffect(() => {
    return () => {
      ++recoveryEpochRef.current;
      queueRef.current.forEach(item => item.start(false));
      queueRef.current = [];
      streamsRef.current.forEach(entry => {
        entry.controller.abort();
        entry.reveal.dispose();
        entry.smoother?.dispose();
      });
      streamsRef.current.clear();
      sendCountsRef.current.forEach((count, id) => sendCountsRef.current.set(id, count + 1));
    };
  }, []);

  return {
    projectId, setProjectId, getSelectionVersion, getInputRevision,
    learningActivity: sessions.find(session => session.conversationId === conversationId)?.learningActivity,
    // State
    bot,
    messages,
    input,
    coursePosition, setCoursePosition,
    loading,
    waitingForReply,
    queuedTexts: queued.filter(item => item.conversationId === conversationId).map(item => item.text),
    thinkingStage,
    generatingIds,
    isComposing,
    initialized,
    skillOpen,
    sessions,
    activeSessionId,
    sessionOpen,
    chatWidth,
    dragging,
    hasConversation,
    conversationId,
    taskList,
    // Refs
    scrollRef, readingBranch, setReadingBranch,
    bindScrollPane,
    getLatestScrollTop,
    smoothTarget,
    scrollToStart,
    followNextReply,
    scrollToLatest,
    inputRef,

    // Setters
    setMessages: setCurrentMessages,
    setInput,
    setBot,
    setInitialized,
    setSkillOpen,
    setSessionOpen,
    setIsComposition,
    setActiveSessionId,
    setSessions,
    setChatWidth,
    setConversationId,

    // Handlers
    handleDragStart,
    handleLoadSession,
    handleOpenBlockSession,
    handleRefreshSessions,
    handleDeleteSession,
    deleteMessages,
    syncFeedback, updateMessage,
    handleUpdateSession,
    handleReset,
    recoverMissingConversation,
    handleSkillSelect,
    doSend, stopReply,
    groupIntoSessions,
    fetchHistorySessions,
    groupHistorySessions,

    // Convenience
  };
}
