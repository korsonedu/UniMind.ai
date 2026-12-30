import { getLocale, t, useLocale } from '@/i18n';
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { Outlet, useLocation, useNavigate } from 'react-router-dom';
import { toast } from 'sonner';
import api from '@/lib/api';
import { loadShare, shareText } from '@/lib/messageShare';
import { normalizeApiError } from '@/lib/apiError';
import { restoreVisualSteps } from '@/lib/visualHistory';
import { useAgentConversation, xiaoYuStartupId, type Bot, type Message } from '@/hooks/useAgentConversation';
import { useAuthStore } from '@/store/useAuthStore';
import { useChatUnreadStore } from '@/store/useChatUnreadStore';
import { readRecovery, recoveryScope } from '@/lib/conversationRecovery';
import { isNativePlatform } from '@/lib/serverConfig';
import { queryClient } from '@/lib/queryClient';
import { learningKey, type ProjectLearning } from '@/lib/projectLearning';
import { getKnowledgeBuildDetail } from '@/lib/knowledgeBuilderApi';
import { queryKeys } from '@/lib/queryKeys';
import { workbenchGraphBuildId, workbenchMotherTreesQuery } from '@/lib/workbenchMotherTree';
import { workbenchSourcesQuery } from '@/lib/workbenchApi';
import { activeWorkspace } from '@/lib/activeWorkspace';
import { companionProjectId } from '@/lib/companionVideo';
import { XiaoYuChatContext, type PageChatHooks } from './xiaoYuChatContext';

/**
 * 路由级常驻聊天。Provider 在 Router 根部挂载，路由切换只卸载页面 UI，
 * SSE 流、会话快照和输入草稿仍由 useAgentConversation 持有。
 */
export function XiaoYuChatProvider({ children }: { children: ReactNode }) {
  useLocale();
  const location = useLocation();
  const navigate = useNavigate();
  const floating = !!window.unimindDesktop?.isFloatingWindow;
  const [openingProject, setOpeningProject] = useState(false);
  const openSequence = useRef(0);
  const restored = useRef<string>('');
  const recoveryProject = useRef<{ userId: number; projectId: number; conversationId: string } | null>(null);
  const [activated, setActivated] = useState(false);
  const [initError, setInitError] = useState(false);
  const [initAttempt, setInitAttempt] = useState(0);
  const pageHooksRef = useRef<PageChatHooks>({});
  const viewedRef = useRef<string | null>(null);
  const loadedUserIdRef = useRef<number | null>(null);
  const initializingUserIdRef = useRef<number | null>(null);
  const unread = useChatUnreadStore(state => state.unread);
  const unreadIds = useMemo(() => new Set(Object.keys(unread)), [unread]);
  const markUnread = useChatUnreadStore(state => state.markSettled);
  const viewUnread = useChatUnreadStore(state => state.view);
  const leaveUnread = useChatUnreadStore(state => state.leave);
  const resetUnread = useChatUnreadStore(state => state.reset);

  const chat = useAgentConversation({
    enableProjects: !floating,
    recoverDrafts: !floating,
    beforeSend: async () => { await pageHooksRef.current.beforeSend?.(); },
    getExtraPayload: () => pageHooksRef.current.getExtraPayload?.() ?? {},
    onDone: () => pageHooksRef.current.onDone?.(),
    onRunSettled: (id, outcome) => {
      if (id === viewedRef.current) return;
      markUnread(id, outcome);
    },
    onStepDoneEffect: step => pageHooksRef.current.onStepDoneEffect?.(step),
    onAllVisuals: visuals => pageHooksRef.current.onAllVisuals?.(visuals),
    onStepQuestions: questions => pageHooksRef.current.onStepQuestions?.(questions),
    resetMessage: t('已开始新对话'),
  });
  const { conversationId, setBot, setInitialized, setSessions, fetchHistorySessions, groupHistorySessions } = chat;
  const userId = useAuthStore(state => state.user?.id);
  const personal = activeWorkspace() === 'personal';
  const companion = personal && location.pathname.startsWith('/course/') && !!companionProjectId(new URLSearchParams(location.search));
  const blockedCourse = personal && (location.pathname === '/courses' || (location.pathname.startsWith('/course/') && !companion));
  const shouldActivate = activated || (!blockedCourse && new URLSearchParams(location.search).has('project'));

  useEffect(() => {
    if (!userId) {
      loadedUserIdRef.current = null;
      setInitialized(false);
      return;
    }
    if (!shouldActivate || !userId || loadedUserIdRef.current === userId || initializingUserIdRef.current === userId) return;
    initializingUserIdRef.current = userId;
    let cancelled = false;
    const init = async () => {
      setInitError(false);
      const native = isNativePlatform();
      const config = native ? { timeout: 10000 } : {};
      try {
        const { data: [found] } = await api.get<Bot[]>('/ai/bots/', config);
        if (cancelled) return;
        if (!found) {
          if (native || floating) setInitError(true);
          else toast.error(t('未找到小宇 bot'));
          return;
        }
        setBot(found);
        if (floating) return;
        const saved = readRecovery(recoveryScope(userId, found.id));
        const lastId = xiaoYuStartupId(saved);
        const lastProject = lastId && saved.conversations[lastId]?.projectId;
        recoveryProject.current = lastId && lastProject ? { userId, projectId: lastProject, conversationId: lastId } : null;
        const history = await fetchHistorySessions(found.id, config);
        if (cancelled) return;
        setSessions(groupHistorySessions(history));
      } catch {
        if (!cancelled) {
          if (native || floating) setInitError(true);
          else toast.error(t('小宇加载失败'));
        }
      } finally {
        if (initializingUserIdRef.current === userId) initializingUserIdRef.current = null;
        if (!cancelled) {
          loadedUserIdRef.current = userId;
          setInitialized(true);
        }
      }
    };
    void init();
    return () => {
      cancelled = true;
      if (initializingUserIdRef.current === userId) initializingUserIdRef.current = null;
    };
  }, [shouldActivate, userId, floating, initAttempt, setBot, setInitialized, setSessions, fetchHistorySessions, groupHistorySessions]);


  const viewed = location.pathname === '/xiaoyu' ? conversationId : null;
  useLayoutEffect(() => {
    viewedRef.current = viewed;
    if (viewed) viewUnread(viewed);
    else leaveUnread(conversationId);
  }, [viewed, conversationId, viewUnread, leaveUnread]);

  useEffect(() => () => resetUnread(), [resetUnread]);

  const activate = useCallback(() => setActivated(true), []);
  const retryInitialization = useCallback(() => {
    loadedUserIdRef.current = null;
    setInitialized(false);
    setInitError(false);
    setInitAttempt(value => value + 1);
  }, [setInitialized]);
  const setPageHooks = useCallback((hooks: PageChatHooks | null) => {
    pageHooksRef.current = hooks ?? {};
  }, []);

  const chatRef = useRef(chat);
  useLayoutEffect(() => { chatRef.current = chat; }, [chat]);
  const openProject = useCallback(async (id: number, explicitConversation?: string, draft?: string,
    { prepareGraph, recoveryInputRevision }: { prepareGraph?: boolean; recoveryInputRevision?: number } = {}) => {
    if (!userId || !Number.isSafeInteger(id) || id < 1) return;
    const language = getLocale();
    const sequence = ++openSequence.current;
    const selectionVersion = chatRef.current.getSelectionVersion();
    setOpeningProject(true);
    try {
      const { data } = await api.get<ProjectLearning>(`/ai/projects/${id}/learning/`, { headers: { 'Accept-Language': language }, params: explicitConversation ? { conversation_id: explicitConversation } : undefined });
      const current = chatRef.current;
      if (!current.bot || sequence !== openSequence.current || chatRef.current.getSelectionVersion() !== selectionVersion || useAuthStore.getState().user?.id !== userId) return;
      const prior = current.sessions.filter(session => session.projectId === id && session.conversationId && !session.isArchived);
      const latestRead = prior.filter(session => session.reading).sort((a, b) => Date.parse(b.reading!.at) - Date.parse(a.reading!.at))[0];
      const selectedId = explicitConversation || (latestRead && Date.parse(latestRead.reading!.at) > Date.parse(prior.at(-1)!.lastTime)
        ? latestRead.conversationId : data.conversation_id || prior.at(-1)?.conversationId);
      const graphReady = prepareGraph && (async () => {
        const trees = await queryClient.ensureQueryData(workbenchMotherTreesQuery(id)).catch(() => undefined);
        const buildId = workbenchGraphBuildId(data, trees);
        if (buildId) await queryClient.prefetchQuery({
          queryKey: queryKeys.knowledgeBuilder.detail(buildId),
          queryFn: ({ signal }) => getKnowledgeBuildDetail(buildId, signal),
        });
        else await queryClient.prefetchQuery(workbenchSourcesQuery(id));
      })();
      const [response] = await Promise.all([
        selectedId ? api.get<Message[]>('/ai/history/', { params: { bot_id: current.bot.id, conversation_id: selectedId } })
          : { data: [] as Message[] },
        graphReady,
      ]);
      if (sequence !== openSequence.current || chatRef.current.getSelectionVersion() !== selectionVersion || useAuthStore.getState().user?.id !== userId) return;
      if (recoveryInputRevision !== undefined && chatRef.current.getInputRevision() !== recoveryInputRevision) return;
      const messages = restoreVisualSteps(response.data.filter(m => m.content !== '[Thinking...]').map(m => ({ ...m, visible: true })));
      const sessions = current.groupIntoSessions(messages);
      const candidates = sessions.filter(session => session.projectId === id);
      const target = selectedId ? candidates.find(session => session.conversationId === selectedId)
        ?? chatRef.current.sessions.find(session => session.conversationId === selectedId && session.projectId === id && session.learningActivity?.block_id)
        : candidates.at(-1);
      if (explicitConversation && !target && messages.length) throw new Error(t('这段对话不属于当前项目，或已删除。'));
      if (target) {
        const previousSession = prior.find(row => row.conversationId === target.conversationId);
        target.reading = previousSession?.reading;
        target.projectArchived = previousSession?.projectArchived;
        current.setSessions(previous => [...previous.filter(item => item.conversationId !== target.conversationId), target]);
        current.handleLoadSession(target, false, true);
      } else {
        current.handleReset(false);
        if (explicitConversation && !messages.length) current.setConversationId(explicitConversation);
        current.setProjectId(id);
        if (draft) current.setInput(draft);
      }
      queryClient.setQueryData(learningKey(userId, id, language), data);
    } catch (error) {
      if (sequence === openSequence.current && chatRef.current.getSelectionVersion() === selectionVersion && useAuthStore.getState().user?.id === userId) {
        const status = (error as { response?: { status?: number } })?.response?.status;
        if (status === 404) {
          if (chatRef.current.projectId === id) chatRef.current.handleReset(false);
        }
        toast.error(status === 404 ? t('这个项目或对话已删除，无法恢复旧安排。') : normalizeApiError(error, '项目暂时无法打开，请重试。').message);
      }
    } finally {
      if (sequence === openSequence.current) setOpeningProject(false);
    }
  }, [userId]);

  useEffect(() => {
    const target = recoveryProject.current;
    if (!chat.initialized || location.pathname !== '/xiaoyu' || !target || target.userId !== userId) return;
    recoveryProject.current = null;
    const params = new URLSearchParams(location.search);
    if (params.has('project') || params.has('conversation') || params.has('new') || params.has('share') || chat.projectId || chat.input.trim()) return;
    void openProject(target.projectId, target.conversationId, undefined, { recoveryInputRevision: chatRef.current.getInputRevision() });
  }, [chat.initialized, chat.projectId, chat.input, userId, location.pathname, location.search, openProject]);

  useEffect(() => {
    if (floating || !userId || !chat.initialized || blockedCourse) return;
    const params = new URLSearchParams(location.search);
    const explicit = params.get('project');
    if (!explicit || !/^\d+$/.test(explicit)) return;
    const key = `${userId}:${location.key}`;
    if (restored.current === key) return;
    let cancelled = false;
    queueMicrotask(() => {
      if (cancelled) return;
      restored.current = key;
      const current = chatRef.current;
      const targetConversation = params.get('conversation');
      const sameConversation = current.projectId === Number(explicit) && (
        targetConversation ? targetConversation === current.conversationId
          : companion || (location.pathname === '/xiaoyu' && (params.has('learning_task') || params.has('learning_view')))
      );
      const restore = sameConversation ? Promise.resolve() : openProject(Number(explicit), targetConversation || undefined);
      void restore.then(() => {
        if (cancelled) return;
        params.delete('project');
        params.delete('conversation');
        // Keep deep-link selections until the target project has received them.
        if (location.pathname === '/xiaoyu') navigate({ pathname: location.pathname, search: params.toString() }, { replace: true });
      });
    });
    return () => { cancelled = true; };
  }, [floating, userId, chat.initialized, blockedCourse, companion, location.key, location.pathname, location.search, navigate, openProject]);
  useEffect(() => {
    if (floating || !userId || !chat.initialized || location.pathname !== '/xiaoyu') return;
    const params = new URLSearchParams(location.search);
    const id = params.get('conversation');
    const bot = chatRef.current.bot;
    if (params.has('project') || !bot || !id || !/^[\da-f]{8}(?:-[\da-f]{4}){3}-[\da-f]{12}$/i.test(id)) return;
    const controller = new AbortController();
    const selection = chatRef.current.getSelectionVersion();
    void api.get<Message[]>('/ai/history/', {
      params: { bot_id: bot.id, conversation_id: id }, signal: controller.signal,
    }).then(({ data }) => {
      const current = chatRef.current;
      if (controller.signal.aborted || current.getSelectionVersion() !== selection || useAuthStore.getState().user?.id !== userId) return;
      const messages = restoreVisualSteps(data.filter(message => message.content !== '[Thinking...]'));
      const session = current.groupIntoSessions(messages).find(row => row.conversationId === id && !row.projectId);
      if (session) {
        current.setSessions(previous => [...previous.filter(row => row.conversationId !== id), session]);
        current.handleLoadSession(session, false, true);
      } else {
        toast.error(t('对话加载失败'));
      }
      params.delete('conversation');
      navigate({ pathname: '/xiaoyu', search: params.toString() }, { replace: true });
    }).catch(() => { if (!controller.signal.aborted) toast.error(t('对话加载失败')); });
    return () => controller.abort();
  }, [floating, userId, chat.initialized, location.key, location.pathname, location.search, navigate]);
  useEffect(() => {
    const token = new URLSearchParams(location.search).get('share');
    if (!token || floating || !userId || !chat.initialized || !chat.bot || location.pathname !== '/xiaoyu') return;
    const controller = new AbortController();
    const selection = chatRef.current.getSelectionVersion();
    const revision = chatRef.current.getInputRevision();
    void loadShare(token, controller.signal).then(messages => {
      const current = chatRef.current;
      if (controller.signal.aborted || useAuthStore.getState().user?.id !== userId ||
          selection !== current.getSelectionVersion() || revision !== current.getInputRevision()) return;
      current.handleReset(false);
      current.setInput(shareText(messages).split('\n').map(line => '> ' + line).join('\n') + '\n\n');
      navigate('/xiaoyu', { replace: true });
    }).catch(() => {
      if (!controller.signal.aborted) toast.error(t('暂时无法查看分享'));
    });
    return () => controller.abort();
  }, [floating, userId, chat.initialized, chat.bot, location.pathname, location.search, navigate]);

  useEffect(() => {
    if (!chat.loading && chat.projectId && userId) {
      void queryClient.invalidateQueries({ queryKey: learningKey(userId, chat.projectId) });
      void queryClient.invalidateQueries({ queryKey: ['learning-tasks', userId, chat.projectId] });
    }
  }, [chat.loading, chat.messages.at(-1)?.id, chat.projectId, userId]);
  useEffect(() => () => { ++openSequence.current; }, [userId]);

  const value = useMemo(
    () => ({ chat, unreadIds, activate, initError, retryInitialization, setPageHooks, openProject, openingProject }),
    [chat, unreadIds, activate, initError, retryInitialization, setPageHooks, openProject, openingProject],
  );
  return <XiaoYuChatContext.Provider value={value}>{children}</XiaoYuChatContext.Provider>;
}

/** 始终挂载，用户变化只在 Provider 内重置，不重挂路由子树。 */
export function XiaoYuChatHost() {
  useLocale();
  return <XiaoYuChatProvider><Outlet /></XiaoYuChatProvider>;
}
