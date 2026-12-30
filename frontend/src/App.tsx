import { flushLearningReceipts } from './lib/learningReceipts';
import { activeWorkspace, navigateToWorkspace, spaceStorageKey } from '@/lib/activeWorkspace';
import { companionProjectId, companionReturnHref } from '@/lib/companionVideo';
import { recentVisit } from '@/lib/conversationRecovery';
import { useXiaoYuChat } from '@/pages/xiaoyu/xiaoYuChatContext';
import { getLocale, t, useLocale } from '@/i18n';
import { saveLanguagePreference } from '@/lib/languagePreference';
import { createBrowserRouter, redirectDocument, RouterProvider, Navigate, Outlet, useLocation, useParams, useSearchParams } from 'react-router-dom';
import { lazy, Suspense, useCallback, useEffect, useState, type ReactNode } from 'react';
import { registerSW } from 'virtual:pwa-register';
import axios from 'axios';
import { QueryClientProvider } from '@tanstack/react-query';
import { useQuery } from '@tanstack/react-query';
import { queryClient } from '@/lib/queryClient';
import { queryKeys } from '@/lib/queryKeys';
import { HOME_PATH, LEARNING_MEMORY_AUTHORIZE_PATH, getLoginPath, getReturnTo } from '@/lib/routing';
import { FEATURES } from './store/useInstitutionStore';
const MainLayout = lazy(() => import('./layouts/MainLayout').then(m => ({ default: m.MainLayout })));
import { useAuthStore } from './store/useAuthStore';
import { useInstitutionStore } from './store/useInstitutionStore';
import { FeatureGuard } from './components/FeatureGuard';
import { Loading } from '@/components/Loading';
import { PageLoader } from '@/components/PageLoader';
import api, { backgroundRequest } from '@/lib/api';
import { Toaster, toast } from 'sonner';
import { App as NativeApp } from '@capacitor/app';
import { Capacitor } from '@capacitor/core';
import { isNativeOffline, keepNativeSession } from '@/lib/offlineSession';
import { getServerOrigin, isNativePlatform } from '@/lib/serverConfig';
import { ErrorBoundary } from '@/components/ErrorBoundary';
import { XiaoYuChatHost } from './pages/xiaoyu/XiaoYuChatProvider';
import { useWorkspace, workspacePath } from '@/lib/workspace';

let serviceWorkerRegistered = false;

// Lazy-loaded pages — named exports need .then() wrapper
const Landing = lazy(() => import('./pages/Landing').then(module => ({ default: module.Landing })));
const CinematicWebsitePage = lazy(() => import('./pages/CinematicWebsitePage'));
const CourseCenter = lazy(() => import('./pages/CourseCenter').then(module => ({ default: module.CourseCenter })));
const VideoLesson = lazy(() => import('./pages/VideoLesson').then(module => ({ default: module.VideoLesson })));
const TestLadder = lazy(() => import('./pages/TestLadder').then(module => ({ default: module.TestLadder })));
const InstitutionManagement = lazy(() => import('./pages/InstitutionManagement'));
const Settings = lazy(() => import('./pages/Settings').then(module => ({ default: module.Settings })));
const Login = lazy(() => import('./pages/Login').then(module => ({ default: module.Login })));
const DesktopAuthorize = lazy(() => import('./pages/DesktopAuthorize').then(module => ({ default: module.DesktopAuthorize })));
const AccountCallback = lazy(() => import('./pages/AccountCallback').then(module => ({ default: module.AccountCallback })));
const Register = lazy(() => import('./pages/Register').then(module => ({ default: module.Register })));
const VerifyCode = lazy(() => import('./pages/VerifyCode').then(module => ({ default: module.VerifyCode })));
const TestSessionPage = lazy(() => import('./pages/TestSessionPage').then(module => ({ default: module.TestSessionPage })));
const ExamResultPage = lazy(() => import('./pages/ExamResultPage').then(module => ({ default: module.ExamResultPage })));
const ExamHistoryPage = lazy(() => import('./pages/ExamHistoryPage').then(module => ({ default: module.ExamHistoryPage })));

const WrongQuestionReviewPage = lazy(() => import('./pages/WrongQuestionReviewPage').then(module => ({ default: module.WrongQuestionReviewPage })));

const BillingPage = lazy(() => import('./pages/Billing').then(module => ({ default: module.BillingPage })));
const PaymentResult = lazy(() => import('./pages/PaymentResult').then(module => ({ default: module.PaymentResult })));
const DiagnosticTest = lazy(() => import('./pages/DiagnosticTest').then(module => ({ default: module.DiagnosticTest })));
const KnowledgeBuilder = lazy(() => import('./pages/KnowledgeBuilder'));
const CitedArticle = lazy(() => import('./pages/CitedArticle'));
const NotesPage = lazy(() => import('./pages/notes/NotesPage'));
const PracticeSession = lazy(() => import('./pages/xiaoyu/PracticeSession'));
const ProjectKnowledge = lazy(() => import('./pages/ProjectKnowledge'));
const XiaoYu = lazy(() => import('./pages/XiaoYu').then(module => ({ default: module.XiaoYu })));

// Default exports — plain lazy() works
const NotFound = lazy(() => import('./pages/NotFound'));

const Legal = lazy(() => import('./pages/Legal'));

// Auth Guard — RootRedirect already handles auth validation; here we just gate.
const RequireAuth = ({ children }: { children: ReactNode }) => {
  const userId = useAuthStore(s => s.user?.id);
  const location = useLocation();
  useEffect(() => {
    if (!userId) return;
    flushLearningReceipts();
    window.addEventListener('online', flushLearningReceipts);
    return () => window.removeEventListener('online', flushLearningReceipts);
  }, [userId]);
  useEffect(() => {
    // PWA push subscription — deferred to avoid blocking render
    if (userId !== undefined && !isNativePlatform()) {
      if (!serviceWorkerRegistered) {
        serviceWorkerRegistered = true;
        registerSW({ immediate: true });
      }
      const controller = new AbortController();
      const timer = setTimeout(() => {
        import('@/lib/pushSubscription').then(m => m.subscribeToPush(controller.signal)).catch(() => {});
      }, 3000);
      return () => {
        clearTimeout(timer);
        controller.abort();
      };
    }
  }, [userId]);

  if (userId === undefined) return <Navigate to={getLoginPath(location.pathname + location.search + location.hash)} replace />;
  return children;
};

const resumablePath = /^\/(?:xiaoyu(?:\/practice\/[\da-f-]+)?|courses|course\/\d+|notes(?:\/\d+)?)\/?$/i;
const resumeKey = (userId: number) => spaceStorageKey(`mobile-resume:${getServerOrigin()}:${userId}`);
const HomeRedirect = () => {
  const userId = useAuthStore(state => state.user?.id);
  let target = HOME_PATH;
  if (isNativePlatform() && userId) {
    const saved = getReturnTo(localStorage.getItem(resumeKey(userId)));
    if (recentVisit(Number(localStorage.getItem(resumeKey(userId) + ':time'))) && resumablePath.test(saved.split(/[?#]/, 1)[0])) target = saved;
  }
  return <Navigate to={target} replace />;
};

const LegacyRedirect = ({ to }: { to: string }) => {
  const { search, hash } = useLocation();
  return <Navigate to={{ pathname: to, search, hash }} replace />;
};

const KnowledgeBuilderRedirect = () => {
  const { pathname, search, hash } = useLocation();
  return <Navigate to={{ pathname: `/xiaoyu${pathname}`, search, hash }} replace />;
};

const legacyRoutes = [
  ['workbench/*', HOME_PATH],
  ['assets/*', HOME_PATH],
  ['community/*', HOME_PATH],
  ['study/*', HOME_PATH],
  ['qa/*', HOME_PATH],
  ['achievements', HOME_PATH],
  ['report-card', HOME_PATH],
  ['knowledge-map/*', '/knowledge-tree'],
  ['learning-products/*', HOME_PATH],
  ['articles/*', HOME_PATH],
  ['article/*', HOME_PATH],
  ['management/*', HOME_PATH],
  ['institution/*', HOME_PATH],
  ['api-platform/*', HOME_PATH],
  ['invite-codes/*', HOME_PATH],
  ['prompt-templates/*', HOME_PATH],
  ['platform/*', HOME_PATH],
  ['platform-analytics/*', HOME_PATH],
  ['questions/*', '/tests'],
  ['courses/manage/*', '/courses'],
  ['marketplace/*', '/courses'],
  ['system-settings/*', '/settings'],
];

const RootRedirect = () => {
  useLocale();

  const storeUser = useAuthStore(s => s.user);
  const setAuth = useAuthStore(s => s.setAuth);
  const logout = useAuthStore(s => s.logout);
  const tokenHydrated = useAuthStore(s => s.tokenHydrated);
  const nativeToken = useAuthStore(s => s.token);
  const hasHydrated = useAuthStore.persist.hasHydrated() && tokenHydrated;
  const location = useLocation();
  const [offlineAccess, setOfflineAccess] = useState<{ userId: number; error: unknown } | null>(null);

  const { data: userData, isLoading, isFetched, isError, error, refetch } = useQuery({
    queryKey: queryKeys.user.me,
    queryFn: ({ signal }) => {
      const config = { signal, rootIdentity: !isNativePlatform() && !window.unimindDesktop };
      return api.get('/users/me/', config).then(r => r.data);
    },
    enabled: hasHydrated && (!isNativePlatform() || !!nativeToken),
    networkMode: 'always',
    retry: false,
  });
  const status = axios.isAxiosError(error) ? error.response?.status : undefined;

  const temporaryWebError = isError && !isNativePlatform() && !window.unimindDesktop
    && (!status || status === 429 || status >= 500);

  // Sync auth store with query result
  useEffect(() => {
    if (userData && !isError) {
      setAuth(userData);
      if (userData.preferred_language === '') {
        const language = getLocale();
        void saveLanguagePreference(language, userData.id).catch(() => {});
      }
    }
  }, [userData, isError, setAuth]);

  // A network failure may keep the desktop offline session; only a 401 logs out.
  useEffect(() => {
    if (!isError || temporaryWebError) return;
    if (keepNativeSession(isNativePlatform(), !!storeUser, !!nativeToken, status)) return;
    const desktop = window.unimindDesktop;
    if (status === 401 && !isNativePlatform() && !desktop) {
      window.dispatchEvent(new Event('auth:logout'));
      return;
    }
    if (status === 401 || !desktop || !storeUser) {
      logout({ preserveDesktop: true });
      return;
    }
    let active = true;
    void desktop.getState().then(state => {
      if (!active) return;
      const session = state.offlineSession;
      if (session && session.userId === storeUser.id && session.expiresAt > Date.now()) setOfflineAccess({ userId: storeUser.id, error });
      else logout({ preserveDesktop: true });
    }).catch(() => { if (active) logout({ preserveDesktop: true }); });
    return () => { active = false; };
  }, [isError, temporaryWebError, error, status, logout, storeUser, nativeToken]);

  // Anonymous visitors see the landing immediately; /users/me/ keeps validating in the background.
  const anonymousLanding = hasHydrated && !storeUser && location.pathname === '/' && !window.unimindDesktop && !isNativePlatform();

  if (hasHydrated && isFetched && (isError || !userData) && keepNativeSession(isNativePlatform(), !!storeUser, !!nativeToken, status)) return <Outlet />;
  if (hasHydrated && isNativePlatform() && !nativeToken) return <Navigate to={getLoginPath(location.pathname + location.search + location.hash)} replace />;

  if (!hasHydrated || (isLoading && !anonymousLanding)) return <Loading message={t('正在验证登录状态…')} fullScreen size="lg" />;

  if (temporaryWebError && !anonymousLanding) {
    if (userData && userData.id === storeUser?.id) return <Outlet />;
    return <div className="grid min-h-dvh place-content-center gap-3 text-center">
      <p>{t('暂时无法验证登录状态')}</p>
      <button type="button" className="text-primary" onClick={() => void refetch()}>{t('重试')}</button>
    </div>;
  }

  if (userData && !isError) {
    if (storeUser?.id !== userData.id) return <Loading message={t('正在验证登录状态…')} fullScreen size="lg" />;
    return <Outlet />;
  }

  if (isError && window.unimindDesktop && storeUser && status !== 401) {
    if (offlineAccess?.userId === storeUser.id && offlineAccess.error === error) return <Outlet />;
    return <Loading message={t('正在确认离线访问权限…')} fullScreen size="lg" />;
  }

  if (location.pathname !== '/') return <Navigate to={getLoginPath(location.pathname + location.search + location.hash)} replace />;
  if (window.unimindDesktop || isNativePlatform()) return <Navigate to="/login" replace />;

  return <Suspense fallback={<div className="min-h-dvh bg-[#080b0f]" aria-hidden="true" />}><Landing /></Suspense>;
};

const WorkspaceEntry = () => {
  const { pathname, search } = useLocation();
  const native = isNativePlatform();
  const userId = useAuthStore(state => state.user?.id);
  const { chat, activate } = useXiaoYuChat();
  const { loading, hasFeature, fetchFeatures } = useInstitutionStore();
  const [entered, setEntered] = useState(false);
  const needsChat = pathname === '/xiaoyu' && hasFeature('ai.assistant');
  const floating = pathname === '/xiaoyu' && window.unimindDesktop?.isFloatingWindow;
  const waiting = loading || (needsChat && !chat.initialized);

  useEffect(() => {
    if (!native || !userId || !resumablePath.test(pathname)) return;
    const params = new URLSearchParams(search);
    params.delete('new');
    if (pathname.startsWith('/course/')) params.delete('t');
    const query = params.toString();
    const remember = () => localStorage.setItem(resumeKey(userId) + ':time', String(Date.now()));
    remember();
    window.addEventListener('pagehide', remember);
    localStorage.setItem(resumeKey(userId), query ? `${pathname}?${query}` : pathname);
    return () => window.removeEventListener('pagehide', remember);
  }, [native, pathname, search, userId]);
  useEffect(() => {
    if (useInstitutionStore.getState().loading) void fetchFeatures();
  }, [fetchFeatures]);
  useEffect(() => {
    if (!loading && needsChat) activate();
  }, [loading, needsChat, activate]);
  const reveal = useCallback((node: HTMLDivElement | null) => {
    if (node) setEntered(true);
  }, []);

  return <RequireAuth>
    {!entered && <PageLoader />}
    <Suspense fallback={entered ? <PageLoader /> : null}>
      {(native || entered || !waiting) && <div className="contents" ref={reveal}>{floating ? <Outlet /> : <MainLayout />}</div>}
    </Suspense>
  </RequireAuth>;
};

const workspacePage = (Component: React.ComponentType) => <ErrorBoundary><Component /></ErrorBoundary>;
const PersonalCourseRedirect = () => {
  const { data, isPending } = useWorkspace();
  const { pathname, key, search } = useLocation();
  const params = new URLSearchParams(search);
  const projectId = pathname.startsWith('/course/') ? companionProjectId(params) : null;
  const back = projectId ? companionReturnHref(projectId, params.get('conversation') || undefined) : '/xiaoyu';
  const hasCourseSpace = data?.workspaces?.some(space => space.service_active);
  useEffect(() => {
    if (isPending) return;
    const message = projectId ? '这段伴学视频暂时无法打开，已返回项目工作台。' : hasCourseSpace
      ? pathname === '/courses'
        ? '请从左上角切换到课程空间，打开课程中心。'
        : '课程视频位于课程空间，请从左上角切换到对应课程空间查看。'
      : '请先加入可用的课程空间。';
    toast.info(t(message), { id: `course-space-${key}` });
  }, [hasCourseSpace, isPending, key, pathname, projectId]);
  return isPending ? <PageLoader /> : <Navigate to={back} replace />;
};
function InstitutionCourses() {
  const { id } = useParams();
  const [params] = useSearchParams();
  const project = companionProjectId(params);
  if (activeWorkspace() !== 'personal') {
    return <FeatureGuard feature={FEATURES.COURSE_VIDEO}>{workspacePage(CourseCenter)}</FeatureGuard>;
  }
  if (id) {
    return <ErrorBoundary><div className="um-course-detail-player um-personal-course-detail">
      <VideoLesson key={`${id}:${project ?? ''}`} workbenchVideo={project !== null} missingCourse={<PersonalCourseRedirect />} />
    </div></ErrorBoundary>;
  }
  return <PersonalCourseRedirect />;
}

function PracticeEntry({ project = false }: { project?: boolean }) {
  const { pathname, search } = useLocation();
  const target = new URLSearchParams(search).get('space');
  const [failed, setFailed] = useState(false);
  const switching = !!target && target !== activeWorkspace();
  const id = target === 'personal' ? null : Number(target);
  const invalid = id !== null && (!Number.isSafeInteger(id) || id < 1);
  useEffect(() => {
    if (!switching || invalid) return;
    const controller = new AbortController();
    void api.post(workspacePath + 'select/', { workspace_id: id }, { ...backgroundRequest, signal: controller.signal })
      .then(() => { if (!controller.signal.aborted) navigateToWorkspace(id, pathname + (project ? search : ''), true); })
      .catch(() => { if (!controller.signal.aborted) setFailed(true); });
    return () => controller.abort();
  }, [id, invalid, pathname, project, search, switching]);
  if (switching) return failed || invalid ? <p role="alert">{t('无法进入原练习所在空间。')}</p> : <PageLoader />;
  return <FeatureGuard feature="ai.assistant">{workspacePage(project ? XiaoYu : PracticeSession)}</FeatureGuard>;
}

function InstitutionPractice() {
  const { pathname, search } = useLocation();
  const session = new URLSearchParams(search).get('session_id');
  if (pathname === '/tests/session' && session) {
    return <Navigate to={'/xiaoyu/practice/' + (/^[a-f0-9]{32}$/i.test(session) ? session : 'invalid')} replace />;
  }
  return activeWorkspace() === 'personal' ? <Navigate to={HOME_PATH} replace /> : <Outlet />;
}

function AndroidBundleReady() {
  useEffect(() => {
    if (Capacitor.getPlatform() === 'android' && Capacitor.isPluginAvailable('CapacitorUpdater')) {
      void import('@/lib/androidLiveUpdate').then(({ startAndroidLiveUpdate }) => startAndroidLiveUpdate());
    }
  }, []);
  return null;
}

function WorkspaceReminder() {
  const { workspaceId } = useParams();
  const id = Number(workspaceId);
  const validId = Number.isSafeInteger(id) && id > 0;
  const [failedId, setFailedId] = useState<number | null>(null);
  useEffect(() => {
    if (!validId) return;
    const controller = new AbortController();
    void api.post(`${workspacePath}select/`, { workspace_id: id }, { ...backgroundRequest, signal: controller.signal })
      .then(() => {
        if (controller.signal.aborted) return;
        navigateToWorkspace(id, HOME_PATH, true);
      })
      .catch(() => {
        if (!controller.signal.aborted) {
          toast.info(t('请先加入可用的课程空间。'));
          setFailedId(id);
        }
      });
    return () => controller.abort();
  }, [id, validId]);
  return !validId || failedId === id ? <Navigate to={HOME_PATH} replace /> : <PageLoader />;
}

const lazyPage = (Component: React.ComponentType) => (
  <ErrorBoundary>
    <Suspense fallback={<PageLoader />}><Component /><AndroidBundleReady /></Suspense>
  </ErrorBoundary>
);

const router = createBrowserRouter([
  { path: '/share/:token', element: lazyPage(lazy(() => import('./pages/SharedConversation'))) },
  {
    element: <XiaoYuChatHost />,
    children: [
  ...(import.meta.env.DEV ? [{ path: '/dev/dsh', element: lazyPage(lazy(() => import('./pages/DshM0'))) }] : []),
  { path: "/knowledge-builder/*", element: <KnowledgeBuilderRedirect /> },
  ...legacyRoutes.map(([path, to]) => ({ path, element: <LegacyRedirect to={to} /> })),
  {
    path: "/",
    element: <RootRedirect />,
    children: [
      { index: true, element: <HomeRedirect /> },
      { path: "workspace/reminder/:workspaceId", element: <WorkspaceReminder /> },
      {
        element: <WorkspaceEntry />,
        children: [
          { path: "courses", element: <InstitutionCourses /> },
          { element: <InstitutionPractice />, children: [
            { path: "tests", element: <FeatureGuard feature={FEATURES.QUIZ_EXAM}>{workspacePage(TestLadder)}</FeatureGuard> },
            { path: "tests/session", element: <FeatureGuard feature={FEATURES.QUIZ_EXAM}>{workspacePage(TestSessionPage)}</FeatureGuard> },
            { path: "tests/history", element: <FeatureGuard feature={FEATURES.QUIZ_EXAM}>{workspacePage(ExamHistoryPage)}</FeatureGuard> },
            { path: "tests/review", element: <FeatureGuard feature={FEATURES.WRONG_REVIEW}>{workspacePage(WrongQuestionReviewPage)}</FeatureGuard> },
          ] },
          { path: "tests/results/:examId", element: <FeatureGuard feature={FEATURES.QUIZ_EXAM}>{workspacePage(ExamResultPage)}</FeatureGuard> },
          { path: "notes", element: workspacePage(NotesPage) },
          { path: "notes/:id", element: workspacePage(NotesPage) },
          { path: "article/:id", element: workspacePage(CitedArticle) },
          { path: "knowledge-tree", element: <FeatureGuard feature="ai.assistant">{workspacePage(ProjectKnowledge)}</FeatureGuard> },
          { path: "xiaoyu/knowledge-builder", element: <FeatureGuard feature="ai.assistant">{workspacePage(KnowledgeBuilder)}</FeatureGuard> },
          { path: "xiaoyu/knowledge-builder/:buildId", element: <FeatureGuard feature="ai.assistant">{workspacePage(KnowledgeBuilder)}</FeatureGuard> },
          { path: "xiaoyu", element: <PracticeEntry project /> },
          { path: "xiaoyu/practice/:sessionId", element: <PracticeEntry /> },
          { path: "settings", element: workspacePage(Settings) },
          { path: "settings/institution", element: workspacePage(InstitutionManagement) },
          { path: "billing", element: workspacePage(BillingPage) },
          { path: "course/:id", element: <InstitutionCourses /> },
          { path: "*", element: workspacePage(NotFound) },
        ],
      },
    ],
  },
  { path: "/intro/:slug", element: <Navigate to="/" replace /> },
  { path: "/intro", element: <Navigate to="/" replace /> },
  { path: "/pricing", element: <Navigate to="/" replace /> },
  { path: "/promo/plus", element: <Navigate to="/" replace /> },
  { path: "/memorix", element: <Navigate to="/" replace /> },
  { path: "/desktop-auth", element: lazyPage(DesktopAuthorize) },
  { path: LEARNING_MEMORY_AUTHORIZE_PATH, loader: ({ request }) => redirectDocument(request.url) },
  { path: "/login", element: lazyPage(Login) },
  { path: "/account-callback", element: lazyPage(AccountCallback) },
  { path: "/register", element: lazyPage(Register) },
  { path: "/verify-code", element: lazyPage(VerifyCode) },
  { path: "/product", element: lazyPage(Landing) },
  ...['/enterprise', '/blog', '/resources', '/resources/getting-started', '/resources/manual', '/resources/help', '/resources/docs']
    .map(path => ({ path, element: lazyPage(CinematicWebsitePage) })),
  { path: "/privacy", element: lazyPage(Legal) },
  { path: "/terms", element: lazyPage(Legal) },
  { path: "/diagnostic", element: <RequireAuth>{lazyPage(DiagnosticTest)}</RequireAuth> },
  { path: "/checkout", element: <Navigate to="/billing" replace /> },
  { path: "/payments/result", element: <RequireAuth>{lazyPage(PaymentResult)}</RequireAuth> },
  { path: "*", element: lazyPage(NotFound) },
    ],
  },
]);

function App() {
  const hydrated = useAuthStore(state => state.tokenHydrated);
  useLocale();
  useEffect(() => {
    if (!isNativePlatform()) return;
    const refreshSession = async () => {
      const token = useAuthStore.getState().token;
      if (!token) return;
      const wasOffline = isNativeOffline();
      await queryClient.invalidateQueries({ queryKey: queryKeys.user.me }, { cancelRefetch: false });
      if (wasOffline && !isNativeOffline() && useAuthStore.getState().token === token) {
        void useInstitutionStore.getState().fetchFeatures();
      }
    };
    const exitWindow = 2000;
    let pendingExit: { until: number; toastId: string | number } | undefined;
    const cancelExit = () => {
      if (!pendingExit) return;
      toast.dismiss(pendingExit.toastId);
      pendingExit = undefined;
    };
    const unsubscribe = router.subscribe(cancelExit);
    document.addEventListener('click', cancelExit, true);
    const resumeListener = NativeApp.addListener('appStateChange', ({ isActive }) => {
      if (isActive) void refreshSession();
      else cancelExit();
    });
    window.addEventListener('online', refreshSession);
    const backListener = NativeApp.addListener('backButton', () => {
      const confirmed = pendingExit && performance.now() < pendingExit.until;
      cancelExit();
      if (document.fullscreenElement) { void document.exitFullscreen(); return; }
      const active = document.activeElement;
      const keyboardOpen = document.querySelector('.um-app-shell[data-keyboard-open="true"]')
        || (window.visualViewport && window.innerHeight - window.visualViewport.height > 140);
      if (keyboardOpen && active instanceof HTMLElement && active.matches('input, textarea, [contenteditable="true"]')) { active.blur(); return; }
      const overlay = [...document.querySelectorAll<HTMLElement>('[data-state="open"]:is([role="dialog"], [role="alertdialog"], [role="menu"], [role="listbox"])')].at(-1);
      if (overlay) {
        overlay.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
        return;
      }
      // Nested panels follow their parent controls in the DOM. Ignore inactive tabs and the covered page.
      const close = [...document.querySelectorAll<HTMLButtonElement>('[data-native-back-close]')]
        .reverse().find(button => !button.closest('[inert]') && button.getClientRects().length);
      if (close) { close.click(); return; }
      const { pathname } = router.state.location;
      if (pathname !== '/' && pathname !== '/login') {
        if (window.history.state?.idx > 0) { void router.navigate(-1); return; }
        if (pathname !== HOME_PATH) {
          void router.navigate(useAuthStore.getState().token ? HOME_PATH : '/login', { replace: true });
          return;
        }
      }
      if (confirmed) { void NativeApp.exitApp(); return; }
      pendingExit = {
        until: performance.now() + exitWindow,
        toastId: toast(t('再返回一次即可退出应用'), { duration: exitWindow }),
      };
    });
    return () => {
      cancelExit();
      unsubscribe();
      document.removeEventListener('click', cancelExit, true);
      window.removeEventListener('online', refreshSession);
      void resumeListener.then(handle => handle.remove());
      void backListener.then(handle => handle.remove());
    };
  }, []);
  if (!hydrated) return <Loading message={t('正在恢复登录状态…')} fullScreen />;
  return (
    <QueryClientProvider client={queryClient}>
      <ErrorBoundary>
        <Toaster position="top-center" richColors />
        <RouterProvider router={router} />
      </ErrorBoundary>
    </QueryClientProvider>
  );
}

export default App;
