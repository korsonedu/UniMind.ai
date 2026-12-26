import { isInterestLearning } from '@/lib/learningPolicy';
import { t, useLocale } from '@/i18n';
import { useCallback, useContext, useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode, type RefObject } from 'react';
import { createPortal, flushSync } from 'react-dom';
import { prefersReducedMotion } from '@/lib/motion';
import { Link, useSearchParams } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { toast } from 'sonner';
import api from '@/lib/api';
import { activeWorkspace, spaceStorageKey } from '@/lib/activeWorkspace';
import { learningKey, learningUrl, type ProjectLearning } from '@/lib/projectLearning';
import type { ListReflowCarry } from '@/hooks/useListReflow';
import { useIsMobile } from '@/lib/useIsMobile';
import { useInstitutionStore } from '@/store/useInstitutionStore';
import type { CourseProgress } from './course-center/types';
import { UlpTeaching } from '@/components/UlpTeaching';
import { UlpUnit } from '@/components/UlpUnit';
import { LearningPathCanvas } from '@/components/LearningPathCanvas';
import { learningComposerId, useLearningWorkspace } from '@/components/LearningWorkspace';
import { ArrowLeft, ArrowRight, Spinner, NotePencil, Target, CalendarCheck, CheckCircle, ChartBar, BookOpen, Lightbulb, ChatCircleText, Brain, Stethoscope, WarningCircle, PlayCircle, ClockCounterClockwise, X, Graph } from '@phosphor-icons/react';
import AgentChatLayout, { type AgentChatLayoutProps, type ChatComposerControls } from '@/components/AgentChatLayout';
import NativeSessionSidebar, { type ProjectSidebarNavigation } from '@/components/NativeSessionSidebar';
import { NotesSidebarContext, ProjectChatSidebarContext, useNotesSidebarAvailability, WorkbenchSidebarContext, WorkspaceFocusContext } from '@/components/WorkspaceContext';
import { useAuthStore } from '@/store/useAuthStore';
import { useXiaoYuChat } from './xiaoyu/xiaoYuChatContext';
import { XiaoYuFloating } from './xiaoyu/XiaoYuFloating';
import { Button } from '@/components/ui/button';
import '@/components/workbench/workbench.css';
import { WorkbenchOverviewBanner } from '@/components/workbench/WorkbenchOverviewBanner';
import { WorkbenchSourcesPane } from '@/components/workbench/WorkbenchSourcesPane';
import { WorkbenchStudioPane } from '@/components/workbench/WorkbenchStudioPane';
import { useGraphMentions, WorkbenchCitationContext, type GraphPassage } from '@/components/workbench/workbenchCitations';
import { queryKeys } from '@/lib/queryKeys';
import { selectedReadySources, useWorkbenchSources } from '@/lib/workbenchApi';
import { useProjectFolder } from '@/lib/useProjectFolder';
import { isPersonalWorkspace, personalWorkbenchProjectId } from '@/lib/workbenchMode';
import type { ProjectSourceList, SourceAnchor } from '@/types/workbench';
import type { ProjectMotherTreeSummary } from '@/types/motherTree';
import { Dialog, DialogContent, DialogTitle } from '@/components/ui/dialog';
import { GraphBlockLinks } from '@/components/GraphBlockLinks';
import { graphMessageNotes, saveGraphExcerpt, startGraphDrag, type GraphExcerpt } from '@/components/useGraphLinks';
import { ProjectKnowledgeGraph } from '@/components/ProjectKnowledgeGraph';
import type { GraphNavigation, KnowledgeGraphReturn } from '@/components/KnowledgeBuilderGraph';
import { getProjectGraphState, useProjectKnowledgeBuild } from '@/lib/projectKnowledgeGraph';
import { ProjectBlockChatHeader, ProjectBlockGrowthStatus } from '@/components/ProjectBlockChatHeader';
import { ProjectBlockOnboarding } from '@/components/ProjectBlockOnboarding';
import { useBlockExplanation } from '@/components/useBlockExplanation';
import { ProjectBlockLesson } from '@/components/ProjectBlockLesson';
import { ZenBlockAssessment } from '@/components/ZenBlockAssessment';
import { useProjectBlockStages } from '@/components/stages/useProjectBlockStages';
import { useLearnerLevel } from '@/components/stages/useLearnerLevel';
import { useAtomMicroLessonGeneration, useAtomMicroLessonQuery } from '@/hooks/useAtomMicroLesson';
import { useZenBlockAssessment } from '@/hooks/useZenBlockAssessment';
import { getBlockStudySteps, nextIncompleteStudyStep, preferredStudyEntry } from '@/lib/blockStudySteps';
import { atomMicroLessonQueryKey, getAtomMicroLesson, hasAtomMicroLessonScaffold, listTreeSources, zenMicroLessonStyle } from '@/lib/knowledgeBuilderApi';
import type { LearnerLevel } from '@/types/knowledgeBuilder';
import { ProjectKnowledgeIntake, type IntakeChoices } from '@/components/ProjectKnowledgeIntake';
import { workbenchGraphBuildId, useWorkbenchMotherTrees } from '@/lib/workbenchMotherTree';
import { adaptKnowledgeTree, computeColumnLayout, deriveBlockStates, graphChapters, type AdaptedBlock } from '@/lib/knowledgeBuilderLayout';
import { formatApiErrorToast } from '@/lib/apiError';
import { restoreVisualSteps } from '@/lib/visualHistory';
import { latestTeaching, type ConversationSession, type Message } from '@/hooks/useAgentConversation';

const SKILLS = [
  { icon: Target, label: '制定学习路径', prompt: '我想系统学一个目标，能帮我制定学习路径吗？' },
  { icon: Target, label: '分析薄弱点', prompt: '帮我分析薄弱知识点，给出提升建议' },
  { icon: CalendarCheck, label: '制定复习安排', prompt: '根据我的薄弱点和到期复习情况，帮我安排今天的复习' },
  { icon: CheckCircle, label: '查看复习任务', prompt: '帮我看看今天有哪些需要复习的内容' },
  { icon: ChartBar, label: '学习数据总览', prompt: '帮我分析学习数据，看看整体情况' },
  { icon: BookOpen, label: '推荐课程', prompt: '根据我的薄弱点推荐适合的课程' },
  { icon: Lightbulb, label: '解释一个概念', prompt: '请帮我讲解一个知识点' },
  { icon: ChatCircleText, label: '分析一道题', prompt: '帮我分析这道题的解题思路' },
  { icon: Brain, label: '总结知识点', prompt: '帮我总结某个知识点的核心内容' },
  { icon: Stethoscope, label: '做诊断测试', prompt: '帮我做一次诊断测试，了解我的学习水平' },
  { icon: WarningCircle, label: '查看错题', prompt: '帮我分析错题，找出薄弱环节' },
  { icon: PlayCircle, label: '开始刷题', prompt: '帮我出几道题练习一下' },
];

type WorkbenchView = 'graph' | 'chat' | 'project' | 'ulp';
type SelectWorkbenchView = (projectId: number, mode: WorkbenchView) => void;

async function transitionLesson(entry: number | 'resume', direction: 'enter' | 'return', change: () => void) {
  if (!document.startViewTransition || prefersReducedMotion()) return change();
  const root = document.documentElement;
  const card = `.um-chapter-list [data-chapter-entry="${entry}"] strong`;
  const title = '.um-mobile-lesson-title span';
  const [from, to] = direction === 'enter' ? [card, title] : [title, card];
  const origin = document.querySelector<HTMLElement>(from);
  if (!origin) return change();
  root.dataset.chapterLesson = direction;
  origin.style.viewTransitionName = 'um-chapter-title';
  let target: HTMLElement | null = null;
  const transition = document.startViewTransition(() => {
    flushSync(change);
    target = document.querySelector<HTMLElement>(to);
    if (target && target.getBoundingClientRect().bottom > 0 && target.getBoundingClientRect().top < window.innerHeight) {
      target.style.viewTransitionName = 'um-chapter-title';
    }
  });
  void transition.finished.finally(() => {
    origin.style.removeProperty('view-transition-name');
    target?.style.removeProperty('view-transition-name');
    delete root.dataset.chapterLesson;
  });
  await transition.updateCallbackDone;
}

export const XiaoYu = () => {
  useLocale();
  const { chat, initError, openProject, retryInitialization } = useXiaoYuChat();
  const userId = useAuthStore(state => state.user?.id);
  const projectId = personalWorkbenchProjectId(chat.projectId);
  const deleteReflow = useRef<ListReflowCarry>(undefined);
  const [views, setViews] = useState<Record<number, WorkbenchView>>({});
  const [params] = useSearchParams();
  const selectView: SelectWorkbenchView = useCallback((projectId, mode) => setViews(previous => ({ ...previous, [projectId]: mode })), []);
  const linkedConversation = params.get('conversation');
  const linkedProjectId = Number(params.get('project'));
  const linkKey = linkedConversation && linkedProjectId > 0 ? `${linkedProjectId}:${linkedConversation}` : null;
  const [handledLink, setHandledLink] = useState<string | null>(null);
  if (linkKey !== handledLink) {
    setHandledLink(linkKey);
    if (linkKey) selectView(linkedProjectId, 'chat');
  }
  const openProjectGraph = useCallback((id: number, mode: 'project' | 'graph' = 'project') => {
    selectView(id, mode);
    if (id !== projectId) void openProject(id, undefined, undefined, { prepareGraph: true });
  }, [openProject, projectId, selectView]);
  if (initError) return <div className="flex h-full flex-col items-center justify-center gap-3 p-4">
    <p role="status" className="text-sm text-muted-foreground">{t('小宇加载失败')}</p>
    <Button variant="outline" onClick={retryInitialization}>{t('重试')}</Button>
  </div>;
  if (window.unimindDesktop?.isFloatingWindow) return <XiaoYuFloating key={userId} />;
  return <XiaoYuWorkspace key={userId} workbenchProjectId={projectId}
    preferredView={chat.projectId ? views[chat.projectId] : undefined}
    selectView={selectView} openProjectGraph={openProjectGraph} deleteReflow={deleteReflow} />;
};

type ProjectNavigationActions = {
  selectView: SelectWorkbenchView;
  deleteReflow: RefObject<ListReflowCarry | undefined>;
  openProjectGraph: (projectId: number, mode?: 'project' | 'graph') => void;
};

type ProjectKnowledgeView = { kind: 'intake' } | { kind: 'graph'; buildId: string };

function ProjectLearningKnowledgeCanvas({ project, view, onBack, onProposal, onLocateStage }: {
  project: ProjectLearning;
  view: ProjectKnowledgeView;
  onBack: () => void;
  onProposal: () => void;
  onLocateStage: (stageId: string) => void;
}) {
  const motherTrees = useWorkbenchMotherTrees(project.project_id);
  const [rebuild, setRebuild] = useState<ProjectMotherTreeSummary>();
  const [active, setActive] = useState(view.kind === 'graph' ? view.buildId : undefined);
  const rebuildTree = (build: ProjectMotherTreeSummary) => {
    setActive(undefined);
    setRebuild(build);
  };
  return <section className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto p-4">
    <div className="shrink-0">
      <Button variant="ghost" size="sm" onClick={onBack}><ArrowLeft size={16} />{t('返回项目对话')}</Button>
    </div>
    {active
      ? <ProjectKnowledgeGraph key={active} buildId={active} project={project} onProposal={onProposal}
        onLocateStage={onLocateStage} onRebuild={rebuildTree} onRebuilt={setActive} />
      : <ProjectKnowledgeIntake key={rebuild?.id} initialBuild={rebuild} project={project} motherTrees={motherTrees}
        onStartBuild={setActive} onRebuild={rebuildTree} />}
  </section>;
}

function useXiaoYuLanding(workspace: ReturnType<typeof useLearningWorkspace>, enabled: boolean) {
  const { chat } = useXiaoYuChat();
  const [knowledgeView, setKnowledgeView] = useState<ProjectKnowledgeView>();
  const [scope, setScope] = useState(chat.projectId);
  if (scope !== chat.projectId) {
    setScope(chat.projectId);
    setKnowledgeView(undefined);
  }
  const isMobile = useIsMobile();
  const openKnowledge = (view: ProjectKnowledgeView) => {
    if (isMobile) workspace.sidebar.close();
    setKnowledgeView(view);
  };
  const knowledgeCanvas = enabled && workspace.project && knowledgeView
    ? <ProjectLearningKnowledgeCanvas key={knowledgeView.kind === 'graph' ? knowledgeView.buildId : 'intake'}
      project={workspace.project} view={knowledgeView}
      onBack={() => setKnowledgeView(undefined)}
      onProposal={() => { workspace.show('proposal'); workspace.openLearning(); }}
      onLocateStage={workspace.locateStage} /> : undefined;
  const courseSpace = activeWorkspace();
  const { hasFeature, hasCourseCatalog } = useInstitutionStore();
  const { data: progress } = useQuery({
    queryKey: ['mobile-course-progress', courseSpace],
    enabled: enabled && isMobile && !chat.hasConversation && courseSpace !== 'personal' && hasCourseCatalog && hasFeature('course.video'),
    queryFn: async ({ signal }) => (await api.get<CourseProgress[]>('/courses/learning-progress/', { signal })).data,
    staleTime: 0,
    retry: false,
  });
  const showTopics = enabled && isMobile && !chat.projectId && !chat.hasConversation && !chat.input.trim();
  const recent = showTopics ? chat.sessions.filter(session => session.messages.length).reverse() : [];
  const lesson = recent.find(session => session.projectId && latestTeaching(session.messages));
  const resumeCourse = !lesson && progress?.find(course => !course.is_finished && course.last_position > 0);
  const slots = resumeCourse ? 2 : 3;
  const topics = lesson ? [lesson, ...recent.filter(session => session !== lesson).slice(0, 2)] : recent.slice(0, slots);
  const starters = [SKILLS[6], SKILLS[7], SKILLS[11]].slice(0, slots - topics.length);
  const props: Pick<AgentChatLayoutProps, 'workbench' | 'toolbarAction' | 'landingShortcuts'> = {
    workbench: knowledgeCanvas ? { canvas: knowledgeCanvas, canSend: true, renderEmpty: () => null } : undefined,
    toolbarAction: !isMobile ? { icon: BookOpen, label: t('学习路径'), tooltip: t('在右侧查看学习路径'), onClick: workspace.openLearning } : undefined,
    landingShortcuts: showTopics ? (loadSession, fillPrompt) => (
      <div className="um-mobile-topics scrollbar-none" role="group" aria-label={t('学习快捷入口')}>
        {resumeCourse && <Link to={learningUrl(`/course/${resumeCourse.course}?view=video`, chat.projectId)}>
          <PlayCircle size={16} />{t('继续观看')}
        </Link>}
        {topics.map(session => {
          const title = latestTeaching(session.messages)?.metadata?.ulp?.title || session.label;
          return <button key={session.id} type="button" aria-label={`${t('继续学习')} ${title}`} onClick={event => {
            if (!latestTeaching(session.messages) || prefersReducedMotion() || !document.startViewTransition) return loadSession(session);
            const origin = event.currentTarget.querySelector('span')!;
            origin.style.viewTransitionName = 'um-lesson';
            let target: HTMLElement | null;
            const transition = document.startViewTransition(() => {
              flushSync(() => loadSession(session));
              origin.style.viewTransitionName = '';
              target = document.querySelector<HTMLElement>('.um-mobile-lesson-title span');
              if (target?.textContent === title && target.getBoundingClientRect().top >= 0) target.style.viewTransitionName = 'um-lesson';
            });
            void transition.finished.finally(() => {
              target?.style.removeProperty('view-transition-name');
            });
          }}>
            <ClockCounterClockwise size={16} /><span>{title}</span>
          </button>;
        })}
        {starters.map(({ label, prompt }) => (
          <button key={label} type="button" onClick={event => {
            fillPrompt(t(prompt));
            event.currentTarget.closest('.um-agent-mobile-dock')?.querySelector('textarea')?.focus({ preventScroll: true });
          }}>
            {t(label)}
          </button>
        ))}
      </div>
    ) : undefined,
  };
  return { props, clearKnowledge: () => setKnowledgeView(undefined),
    onOpenKnowledgeGraph: (buildId: string) => openKnowledge({ kind: 'graph', buildId }),
    onOpenKnowledgeIntake: () => openKnowledge({ kind: 'intake' }),
  };
}

function blockTitle(block: AdaptedBlock) {
  return `${block.code} · ${block.shortTitle}`;
}

function matchBlockSessions(
  blocks: readonly AdaptedBlock[],
  sessions: readonly ConversationSession[],
  stageByBlock?: ReadonlyMap<number, string>,
) {
  const normalize = (value: string) => value.trim().toLowerCase();
  const ids = new Set(blocks.map(block => block.id));
  const labels = new Map<string, number[]>();
  const stages = new Map<string, number[]>();
  for (const block of blocks) {
    for (const label of new Set([blockTitle(block), block.code, block.shortTitle].map(normalize))) {
      labels.set(label, [...(labels.get(label) ?? []), block.id]);
    }
    const stage = stageByBlock?.get(block.id);
    if (stage) stages.set(stage, [...(stages.get(stage) ?? []), block.id]);
  }
  const byBlock = new Map<number, ConversationSession>();
  const bySession = new Map<number, number>();
  for (const session of [...sessions].reverse()) {
    const explicit = session.learningActivity?.block_id;
    if (explicit === undefined || !ids.has(explicit)) continue;
    if (!byBlock.has(explicit)) byBlock.set(explicit, session);
    bySession.set(session.id, explicit);
  }
  for (const session of [...sessions].reverse()) {
    if (session.learningActivity?.block_id !== undefined || latestTeaching(session.messages)) continue;
    const labelMatches = labels.get(normalize(session.title || session.label));
    const stage = session.learningActivity?.stage_id;
    const stageMatches = stage ? stages.get(stage) : undefined;
    const matches = labelMatches?.length === 1 ? labelMatches : stageMatches;
    if (matches?.length !== 1) continue;
    const id = matches[0];
    if (byBlock.has(id)) continue;
    byBlock.set(id, session);
    bySession.set(session.id, id);
  }
  return { byBlock, bySession };
}

type KnowledgeCanvas =
  | { kind: 'graph'; buildId?: string }
  | { kind: 'intake'; request: number; initialBuild?: ProjectMotherTreeSummary };

type BlockStreamProgress = {
  activeStepIndex: number;
  completedStepIndices: ReadonlySet<number>;
  skippedStepIndices: ReadonlySet<number>;
  mastery: boolean;
};

function XiaoYuWorkspace({ workbenchProjectId, preferredView, selectView, openProjectGraph, deleteReflow }: ProjectNavigationActions & {
  workbenchProjectId: number | null;
  preferredView?: WorkbenchView;
}) {
  const locale = useLocale();
  const { chat } = useXiaoYuChat();
  const sidebar = useContext(WorkbenchSidebarContext);
  const { visible: chatVisible, open: openChatSidebar } = useContext(ProjectChatSidebarContext);
  const { open: notesVisible } = useContext(NotesSidebarContext);
  const { setActive: setFocusActive, navigationOpen, setNavigationOpen } = useContext(WorkspaceFocusContext);
  const isMobile = useIsMobile();
  const { open: openSidebar, close: closeSidebar } = sidebar;
  const inWorkbench = workbenchProjectId !== null;
  const projectId = workbenchProjectId ?? 0;
  const workspace = useLearningWorkspace({ autoOpen: !inWorkbench && preferredView !== 'ulp' });
  const landing = useXiaoYuLanding(workspace, !inWorkbench);
  useNotesSidebarAvailability(!inWorkbench && chat.hasConversation);
  const getLearningPayload = workspace.getExtraPayload;
  const project = inWorkbench ? workspace.project : undefined;
  const userId = useAuthStore(state => state.user?.id);
  const sourcesVisible = sidebar.view === 'project-sources';
  const toolboxVisible = sidebar.view === 'studio' || sidebar.view === 'home';
  const motherTrees = useWorkbenchMotherTrees(projectId);
  const client = useQueryClient();
  const [knowledgeCanvas, setKnowledgeCanvas] = useState<KnowledgeCanvas>({ kind: 'graph' });
  const [intakeChoices, setIntakeChoices] = useState<IntakeChoices>({});
  const intakeScope = projectId + ':' + chat.conversationId;
  const [choiceScope, setChoiceScope] = useState(intakeScope);
  if (choiceScope !== intakeScope) {
    setChoiceScope(intakeScope);
    setIntakeChoices({});
  }
  const intakeRequest = useRef(0);
  const projectBuildId = project?.knowledge?.builder?.build_id;
  const defaultBuildId = workbenchGraphBuildId(project, motherTrees.list.data, preferredView === 'chat');
  const configuring = !isMobile && knowledgeCanvas.kind === 'intake';
  const buildId = knowledgeCanvas.kind === 'graph' ? knowledgeCanvas.buildId ?? defaultBuildId : defaultBuildId;
  const graph = useProjectKnowledgeBuild(buildId);
  const tree = graph.data;
  const interest = isInterestLearning(tree);
  const learnerLevel = useLearnerLevel(projectId, userId, tree?.requirements.learner_level);
  const streamingProjectStatus = tree?.project_id === projectId && (tree.status === 'STREAMING'
    || (tree.status === 'COMPLETED' && tree.requirements.streaming_cold_start === true)) ? tree.status : undefined;
  const alignmentWatch = streamingProjectStatus === 'COMPLETED' && tree?.completed_at && tree.source_ids.length
    ? { sourceIds: tree.source_ids, completedAt: tree.completed_at } : undefined;
  const query = useWorkbenchSources(projectId, sourcesVisible || workspace.sidebar.visible, alignmentWatch);
  const projectFolder = useProjectFolder(projectId, inWorkbench);
  const folderId = projectFolder.snapshot?.id;
  const syncFolder = projectFolder.sync;
  const refreshFolder = projectFolder.refresh;
  const [locatedFile, setLocatedFile] = useState<string>();
  const unsyncedWrite = useRef(false);
  useEffect(() => {
    if (folderId) void syncFolder().catch(() => toast.error(t('文件夹同步失败，请在资料源中重试。')));
  }, [folderId, syncFolder]);
  const readyStreamingBlocks = streamingProjectStatus
    ? tree?.blocks.filter(block => block.materialization_status === 'ready').map(block => block.id).join(',')
    : undefined;
  useEffect(() => {
    if (streamingProjectStatus) void client.invalidateQueries({
      queryKey: learningKey(userId, projectId),
    }, { cancelRefetch: false });
  }, [buildId, client, projectId, readyStreamingBlocks, streamingProjectStatus, userId]);
  const adapted = useMemo(() => tree && adaptKnowledgeTree(tree, locale === 'en' ? t : undefined), [tree, locale]);
  const usesProjectPlan = !!buildId && buildId === projectBuildId;
  const knowledge = usesProjectPlan ? project?.knowledge : undefined;
  const stages = usesProjectPlan ? project?.plan.stages : undefined;
  const graphState = useMemo(() => getProjectGraphState(knowledge, stages), [knowledge, stages]);
  const blocks = adapted?.blocks;
  const stageProgressByBlock = project?.stage_progress;
  const progress = useMemo(() => adapted &&
    deriveBlockStates(adapted.blocks, adapted.edges, graphState.blockProgress, stageProgressByBlock, interest),
  [adapted, graphState, stageProgressByBlock, interest]);
  const projectSessions = useMemo(() => chat.sessions.filter(session => session.projectId === projectId), [chat.sessions, projectId]);
  const matches = useMemo(() => matchBlockSessions(blocks ?? [], projectSessions, graphState.stageByBlock), [blocks, projectSessions, graphState]);
  const hasGeneralConversation = projectSessions.some(session => session.learningActivity?.block_id === undefined && !matches.bySession.has(session.id));
  const quizEnabled = useInstitutionStore(state => state.hasFeature('quiz.exam'));
  const [openingEntry, setOpeningEntry] = useState<number | 'resume'>();
  const opening = openingEntry !== undefined;
  const chapterPosition = useRef({ buildId, top: 0, resume: false });
  const closeLearningPath = workspace.sidebar.close;
  const studying = preferredView === 'ulp' && quizEnabled && !!userId && !!workspace.project;
  useEffect(() => {
    if (studying) closeLearningPath();
  }, [studying, closeLearningPath]);
  const resumeChat = isMobile && !preferredView && chat.hasConversation;
  const projectViewMode = studying ? 'ulp' : !resumeChat && preferredView !== 'chat' && (buildId || configuring || preferredView === 'graph') ? 'graph' : 'chat';
  const showInitialIntake = !isMobile && preferredView !== 'chat' && !buildId && !chat.messages.length;
  const boundBlockId = chat.learningActivity?.block_id;
  const legacyBlockId = !boundBlockId && projectViewMode === 'chat' ? matches.bySession.get(chat.activeSessionId ?? -1) : undefined;
  const legacySession = legacyBlockId === undefined ? undefined : matches.byBlock.get(legacyBlockId);
  const activeBlock = projectViewMode === 'chat' && boundBlockId !== undefined ? adapted?.blockById.get(boundBlockId) : undefined;
  const focusActive = !!activeBlock;
  useLayoutEffect(() => {
    if (!focusActive) return;
    setFocusActive(true);
    return () => setFocusActive(false);
  }, [focusActive, setFocusActive]);
  const activeBlockId = activeBlock?.id;
  const learningBlock = activeBlock && tree?.blocks.find(block => block.id === activeBlock.id);
  const blockProgress = activeBlock && progress?.get(activeBlock.id);
  const successors = new Set(activeBlock && adapted?.edges.filter(edge => edge.isRetained && edge.from === activeBlock.id).map(edge => edge.to));
  const nextBlocks = adapted?.blocks.filter(block => successors.has(block.id) && block.id !== activeBlockId
    && block.materializationStatus === 'ready' && progress?.get(block.id)?.status !== 'completed') ?? [];
  const [streamProgress, setStreamProgress] = useState<Partial<Record<string, BlockStreamProgress>>>({});
  const streamKey = tree && activeBlock ? `${tree.id}:${activeBlock.id}` : undefined;
  const savedStream = streamKey ? streamProgress[streamKey] : undefined;
  const totalSteps = activeBlock?.steps.length ?? 0;
  const assessmentPassed = !interest && activeBlockId !== undefined && graphState.blockProgress[activeBlockId] === 'supported';
  const persistedStepIds = new Set(activeBlockId === undefined ? [] : stageProgressByBlock?.[activeBlockId]?.completed_step_ids);
  const completedStepIndices = new Set([
    ...(activeBlock?.steps.flatMap((step, index) => assessmentPassed || persistedStepIds.has(step.id) ? [index] : []) ?? []),
    ...(savedStream?.completedStepIndices ?? []),
  ]);
  const skippedStepIndices = new Set([...(savedStream?.skippedStepIndices ?? [])].filter(index => !completedStepIndices.has(index)));
  const firstIncompleteStep = activeBlock?.steps.findIndex((_, index) => !completedStepIndices.has(index)) ?? -1;
  const lastStepIndex = Math.max(0, totalSteps - 1);
  const activeStepIndex = Math.min(savedStream?.activeStepIndex ?? (firstIncompleteStep >= 0 ? firstIncompleteStep : lastStepIndex), lastStepIndex);
  const completedInteractiveBlock = totalSteps > 0 && activeBlock?.steps.every(step => persistedStepIds.has(step.id));
  const mastery = savedStream?.mastery ?? (totalSteps > 0 && completedStepIndices.size === totalSteps);
  // Keep the lesson in view while a successful save refreshes the persisted step list.
  if (project && streamKey && !savedStream && totalSteps > 0) {
    setStreamProgress(previous => ({ ...previous, [streamKey]: {
      activeStepIndex, completedStepIndices: new Set(), skippedStepIndices: new Set(), mastery,
    } }));
  }
  const [assessmentEntry, setAssessmentEntry] = useState<{ key: string; atomId?: number; skippedLearning: boolean; retest: boolean }>();
  const [retestBlockKey, setRetestBlockKey] = useState<string>();
  const [remediation, setRemediation] = useState<{ key: string; atomId: number; token: number }>();
  const remediationSequence = useRef(0);
  if (assessmentEntry && assessmentEntry.key !== streamKey) setAssessmentEntry(undefined);
  if (remediation && remediation.key !== streamKey) setRemediation(undefined);
  const mode = !interest && assessmentEntry && assessmentEntry.key === streamKey ? 'assessment' : 'learning';
  const assessment = useZenBlockAssessment(tree && learningBlock && project ? {
    tree, block: learningBlock, project, projectId, enabled: mode === 'assessment',
    atomId: assessmentEntry?.atomId, skippedLearning: assessmentEntry?.skippedLearning, retest: assessmentEntry?.retest,
  } : undefined);
  const studyGroups = tree && learningBlock ? getBlockStudySteps(learningBlock, tree.atoms) : [];
  const [selectedAtomsByBlock, setSelectedAtomsByBlock] = useState<Record<string, Record<number, number>>>({});
  const [reviewFocus, setReviewFocus] = useState<{ blockId: number; atomId?: number }>();
  if (reviewFocus && reviewFocus.blockId !== activeBlockId) setReviewFocus(undefined);
  const selectedAtoms = (streamKey && selectedAtomsByBlock[streamKey]) || {};
  const selectAtom = (stepId: number, atomId: number) => {
    if (!streamKey) return;
    setSelectedAtomsByBlock(previous => ({
      ...previous,
      [streamKey]: { ...previous[streamKey], [stepId]: atomId },
    }));
  };
  const reviewAtomId = interest ? undefined : reviewFocus && reviewFocus.blockId === activeBlockId ? reviewFocus.atomId
    : activeBlockId === undefined ? undefined : stageProgressByBlock?.[activeBlockId]?.review_atom_id;
  const reviewGroup = reviewAtomId === undefined ? undefined : studyGroups.find(group =>
    group.entries.some(entry => entry.atom.id === reviewAtomId));
  const studyGroup = reviewGroup ?? studyGroups[activeStepIndex];
  const stageEntry = studyGroup && (studyGroup.entries.find(entry => entry.atom.id === (reviewGroup ? reviewAtomId : selectedAtoms[studyGroup.step.id]))
    ?? preferredStudyEntry(studyGroup.entries));
  const atomId = stageEntry?.atom.id;
  const lessonBuildId = tree?.id;
  const lessonScope = lessonBuildId && atomId !== undefined ? `${lessonBuildId}:${atomId}` : undefined;
  const [scaffoldScope, setScaffoldScope] = useState<string>();
  const requireScaffold = learnerLevel.level === 'novice' && lessonScope !== undefined && scaffoldScope === lessonScope;
  function selectLearnerLevel(next: LearnerLevel, reason?: 'terms' | 'confused') {
    if (next === learnerLevel.level) return;
    setScaffoldScope(next === 'novice' ? lessonScope : undefined);
    learnerLevel.selectLevel(next, reason);
  }
  const lessonStyle = zenMicroLessonStyle(tree);
  const stageLesson = useAtomMicroLessonQuery(userId, lessonBuildId, atomId, learnerLevel.level, lessonStyle, !!tree);
  const { generate: generateStageLesson, generating, generationFailed } =
    useAtomMicroLessonGeneration(userId, lessonBuildId, atomId, learnerLevel.level, lessonStyle);
  const stageLessonGenerating = generating || stageLesson.polling;
  const stageLessonResponse = stageLesson.lesson;
  const reviewLessonMissing = !!reviewGroup && stageLessonResponse?.exists === false
    && stageLessonResponse.status !== 'generating' && stageLessonResponse.status !== 'failed' && !stageLesson.isError;
  useEffect(() => {
    if (mode === 'learning' && reviewLessonMissing && !generationFailed && !stageLessonGenerating) generateStageLesson(false);
  }, [generateStageLesson, generationFailed, mode, reviewLessonMissing, stageLessonGenerating]);

  useEffect(() => {
    if (!lessonBuildId || atomId === undefined || learnerLevel.level !== 'review' || stageLesson.data?.learner_level !== 'review') return;
    void client.prefetchQuery({
      queryKey: atomMicroLessonQueryKey(userId, lessonBuildId, atomId, 'novice', lessonStyle),
      queryFn: ({ signal }) => getAtomMicroLesson(lessonBuildId, atomId, signal, 'novice', lessonStyle),
      staleTime: 60_000,
    });
  }, [atomId, client, learnerLevel.level, lessonBuildId, lessonStyle, stageLesson.data?.learner_level, userId]);
  const interactive = useProjectBlockStages({
    userId, treeId: tree?.id, blockId: activeBlockId, projectId, atomId,
    lesson: stageLessonResponse?.prefer_micro_lesson_view
      || (requireScaffold && !stageLessonResponse?.upgrade_available && !hasAtomMicroLessonScaffold(stageLessonResponse))
      ? undefined : stageLessonResponse,
    learnerLevel: learnerLevel.level,
    interest, waitForReview: !!reviewGroup,
    restartToken: remediation && remediation.key === streamKey && remediation.atomId === atomId ? remediation.token : undefined,
  });
  if (reviewGroup && activeBlockId !== undefined && interactive && !interactive.closedBook) {
    setReviewFocus({ blockId: activeBlockId });
  }
  const archivedPitfalls = [...new Map(
    [...(interactive?.pitfalls ?? []), ...assessment.pitfalls].map(pitfall => [pitfall.id, pitfall]),
  ).values()];
  const loadingReviewLesson = !!reviewGroup && !interactive && (stageLesson.isPending || stageLessonGenerating
    || (reviewLessonMissing && !generationFailed));
  const reviewLessonFailed = !!reviewGroup && (stageLesson.isError || generationFailed || stageLessonResponse?.status === 'failed');
  const closedBook = mode === 'learning' && (loadingReviewLesson || !!interactive?.closedBook);
  const interactiveLesson = mastery && (interest || completedInteractiveBlock) && !closedBook ? undefined : interactive;
  const explanation = useBlockExplanation(
    mode === 'learning' && !closedBook ? learningBlock : undefined, chat.conversationId, chat.messages,
    stageLessonResponse?.experiments_available === true,
  );
  const onStepChange = (index: number, { complete, skip, finish = false }: {
    complete?: number; skip?: number; finish?: boolean;
  } = {}) => {
    if (!streamKey || index < 0 || index >= totalSteps) return;
    explanation.close();
    setStreamProgress(previous => {
      const current = previous[streamKey];
      const completed = new Set(current?.completedStepIndices);
      const skipped = new Set(current?.skippedStepIndices);
      if (complete !== undefined) {
        completed.add(complete);
        skipped.delete(complete);
      }
      if (skip !== undefined && !completedStepIndices.has(skip)) skipped.add(skip);
      return { ...previous, [streamKey]: {
        activeStepIndex: index, completedStepIndices: completed, skippedStepIndices: skipped, mastery: finish,
      } };
    });
  };
  const stageId = activeBlockId === undefined ? undefined : graphState.stageByBlock.get(activeBlockId);
  const versionId = project?.knowledge?.version_id;
  const blockVersionId = knowledge?.version_id;
  const { locateStage, clearStageFocus } = workspace;
  useEffect(() => {
    if (!inWorkbench) return;
    if (buildId && activeBlockId !== undefined) locateStage(stageId, { buildId, blockId: activeBlockId }, { openSidebar: false });
    else clearStageFocus();
  }, [activeBlockId, buildId, stageId, inWorkbench, locateStage, clearStageFocus]);
  const openBlockSession = chat.handleOpenBlockSession;
  useEffect(() => {
    const block = legacyBlockId === undefined ? undefined : adapted?.blockById.get(legacyBlockId);
    if (!block || !legacySession) return;
    void openBlockSession(projectId, blockTitle(block), {
      block_id: block.id, stage_id: graphState.stageByBlock.get(block.id), version_id: blockVersionId,
    }, legacySession);
  }, [adapted, blockVersionId, graphState.stageByBlock, legacyBlockId, legacySession, openBlockSession, projectId]);

  const teachingMessage = projectViewMode === 'chat' ? latestTeaching(chat.messages) : undefined;
  const lesson = teachingMessage?.metadata?.ulp;
  const pendingBlockEntry = useRef(0);
  const [graphReturn, setGraphReturn] = useState<(KnowledgeGraphReturn & { buildId: string })>();
  if (graphReturn && projectViewMode === 'chat') setGraphReturn(undefined);
  const [selection, setSelection] = useState<{ buildId: string; id: number }>();
  const graphBlock = selection && selection.buildId === buildId && projectViewMode === 'graph' && !configuring
    ? adapted?.blockById.get(selection.id) : undefined;
  if (selection && !graphBlock) setSelection(undefined);
  const [graphSource, setGraphSource] = useState<GraphNavigation['graphSource']>();
  if (graphSource && projectViewMode === 'chat') setGraphSource(undefined);
  const [excerpt, setExcerpt] = useState<GraphExcerpt>();
  const [dragExcerpt, setDragExcerpt] = useState<GraphExcerpt>();
  const excerptTarget = useRef<GraphExcerpt | undefined>(undefined);
  function relatedChats(blockId: number, pins: GraphExcerpt[]) {
    function highlight(text: string, snippet = false) {
      if (!mentions) return text;
      const { pattern, ids } = mentions;
      const hit = Array.from(text.matchAll(pattern)).find(([name]) => ids.get(name) === blockId);
      if (!hit) return text;
      if (snippet && hit.index > 7) text = '…' + text.slice(hit.index - 7);
      return text.split(pattern).map((part, i) => i % 2 && ids.get(part) === blockId
        ? <mark key={i} className="rounded-sm bg-primary/10 font-medium text-primary">{part}</mark> : part);
    }
    return [...projectSessions].reverse().flatMap(session => {
      const id = session.conversationId;
      const messages = [...(session.id === chat.activeSessionId ? chat.messages : session.messages)].reverse();
      const pin = id && pins.find(item => item.conversationId === id);
      const match = messages.find(message => !message.toolStep && !message.streaming && mentions &&
        Array.from(message.content.matchAll(mentions.pattern)).some(([name]) => mentions.ids.get(name) === blockId));
      if (!pin && !match && matches.bySession.get(session.id) !== blockId) return [];
      const text = pin ? pin.text : match?.content ?? messages.find(m => !m.toolStep && m.content)?.content;
      if (!text) return [];
      return [{ title: highlight(session.title || session.label), text: highlight(text, true), open() {
        ++pendingBlockEntry.current;
        const key = match?.id ?? match?._id;
        excerptTarget.current = pin || { text, conversationId: id, messageKey: key == null ? undefined : String(key) };
        chat.handleLoadSession(session);
        if (isMobile) showChat();
        else openChatSidebar();
      } }];
    });
  }
  function openExcerpt(pin: GraphExcerpt) {
    const session = projectSessions.find(item => item.conversationId === pin.conversationId);
    if (!session) return toast.error(t('原对话已不可用'));
    excerptTarget.current = pin;
    sidebar.close();
    chat.handleLoadSession(session);
    showChat();
  }
  useLayoutEffect(() => {
    const pin = excerptTarget.current;
    if (!pin || (projectViewMode !== 'chat' && !chatVisible) || pin.conversationId !== chat.conversationId) return;
    const message = Array.from(chat.scrollRef.current?.querySelectorAll<HTMLElement>('[data-message-key]') ?? [])
      .find(item => item.dataset.messageKey === pin.messageKey);
    excerptTarget.current = undefined;
    if (!message) return;
    chat.scrollToStart();
    message.scrollIntoView({ block: 'center' });
  }, [projectViewMode, chatVisible, chat.conversationId, chat.messages, chat.scrollRef, chat.scrollToStart]);
  function pinExcerpt(blockId: number, pin: GraphExcerpt) {
    if (!buildId) return;
    saveGraphExcerpt(userId, projectId, buildId, blockId, pin);
    ++pendingBlockEntry.current;
    setDragExcerpt(undefined);
    setExcerpt(undefined);
    setGraphReturn({ buildId, blockId });
    selectView(projectId, 'graph');
  }
  const showGraph = () => {
    ++pendingBlockEntry.current;
    if (lesson) void client.invalidateQueries({ queryKey: learningKey(userId, projectId) });
    const blockId = lesson?.block ?? activeBlockId;
    setGraphReturn(buildId && blockId !== undefined ? { buildId, blockId, nextBlockId: nextBlocks[0]?.id } : undefined);
    selectView(projectId, 'graph');
  };
  const nextStudyStep = nextIncompleteStudyStep(studyGroups.length, activeStepIndex, completedStepIndices, skippedStepIndices);
  const openGraph = (buildId?: string) => {
    const target = buildId ?? defaultBuildId;
    setKnowledgeCanvas(current => current.kind === 'graph' && current.buildId === target
      ? current : { kind: 'graph', buildId: target });
    if (isMobile) {
      setGraphSource(undefined);
      sidebar.close();
    }
    showGraph();
  };
  const openIntake = (initialBuild?: ProjectMotherTreeSummary) => {
    setKnowledgeCanvas({ kind: 'intake', request: ++intakeRequest.current, initialBuild });
    if (isMobile) {
      setGraphSource(undefined);
      sidebar.close();
    }
    showGraph();
  };
  const showChat = () => {
    ++pendingBlockEntry.current;
    selectView(projectId, 'chat');
  };
  const blockActivity = (blockId: number) => ({
    block_id: blockId, stage_id: graphState.stageByBlock.get(blockId), version_id: blockVersionId,
  });
  const connectBlockChat = (block: AdaptedBlock) => openBlockSession(projectId, blockTitle(block), blockActivity(block.id),
    matches.byBlock.get(block.id));
  const enterBlockChat = async (block: AdaptedBlock, source?: ProjectSourceList['sources'][number], question?: string) => {
    const status = tree?.blocks.find(item => item.id === block.id)?.materialization_status;
    if (status && status !== 'ready') return;
    const request = ++pendingBlockEntry.current;
    const opened = await connectBlockChat(block);
    if (!opened || request !== pendingBlockEntry.current) return;
    if (buildId) setKnowledgeCanvas({ kind: 'graph', buildId });
    if (activeBlockId === block.id && buildId) locateStage(stageId, { buildId, blockId: block.id }, { openSidebar: false });
    if (sidebar.view || workspace.sidebar.visible || notesVisible) sidebar.close();
    selectView(projectId, 'chat');
    if (question) void chat.doSend(question, false, { preserveDraft: true, workbenchSourceIds: source ? [source.id] : undefined });
    else if (source) void chat.doSend(t('请结合《{source}》重新讲解「{block}」，再出一道针对这个知识块的练习题。', {
      source: source.title, block: block.shortTitle,
    }), false, { preserveDraft: true, workbenchSourceIds: [source.id] });
  };
  const openBlockById = (id: number) => {
    const block = adapted?.blockById.get(id);
    if (block) void enterBlockChat(block);
  };
  const openAssessment = (skippedLearning: boolean) => {
    if (!streamKey || interest) return;
    if (sidebar.view || workspace.sidebar.visible || notesVisible) sidebar.close();
    if (navigationOpen) setNavigationOpen(false);
    setAssessmentEntry({ key: streamKey, atomId, skippedLearning, retest: retestBlockKey === streamKey });
    setRetestBlockKey(undefined);
  };
  const openStudyAtom = (targetAtomId?: number | null) => {
    const index = studyGroups.findIndex(group => group.entries.some(entry => entry.atom.id === targetAtomId));
    if (index === -1 || targetAtomId == null || activeBlockId === undefined) return;
    setReviewFocus({ blockId: activeBlockId });
    selectAtom(studyGroups[index].step.id, targetAtomId);
    onStepChange(index);
  };
  const reviewAssessmentWeakness = (targetAtomId: number) => {
    setAssessmentEntry(undefined);
    if (!streamKey) return;
    setRetestBlockKey(streamKey);
    setRemediation({ key: streamKey, atomId: targetAtomId, token: ++remediationSequence.current });
    openStudyAtom(targetAtomId);
  };
  const returnFromAssessment = async () => {
    if (!tree) return;
    const request = ++pendingBlockEntry.current;
    await Promise.all([
      client.invalidateQueries({ queryKey: learningKey(userId, projectId) }),
      client.invalidateQueries({ queryKey: ['learning-tasks', userId, projectId] }),
      client.invalidateQueries({ queryKey: queryKeys.knowledgeBuilder.detail(tree.id) }),
      client.invalidateQueries({ queryKey: queryKeys.knowledgeBuilder.retention(userId, tree.id), refetchType: 'all' }),
    ]);
    if (request === pendingBlockEntry.current) showGraph();
  };
  const canDropExcerpt = inWorkbench && !isMobile && projectViewMode === 'chat' && tree?.status === 'COMPLETED' && blocks?.length;
  const projectNavigation: ProjectSidebarNavigation | undefined = inWorkbench ? {
    projectId,
    graphActive: projectViewMode === 'graph',
    activeBlockId: activeBlock?.id,
    blockIdBySession: matches.bySession,
    onDropExcerpt: canDropExcerpt ? text => {
      const targets = activeBlock ? [activeBlock] : blocks.filter(block => text.includes(block.shortTitle));
      const pin = { text, conversationId: chat.conversationId,
        messageKey: window.getSelection()?.anchorNode?.parentElement?.closest<HTMLElement>('[data-message-key]')?.dataset.messageKey };
      setDragExcerpt(undefined);
      if (targets.length === 1) pinExcerpt(targets[0].id, pin);
      else setExcerpt(pin);
    } : undefined,
    onOpenGraph: configuring ? () => openGraph(buildId) : showGraph,
    onOpenIntake: () => openIntake(),
  } : undefined;

  const proposalVersionId = workspace.project?.pending_plan.plan?.knowledge_path?.version_id;
  useEffect(() => {
    if (inWorkbench && sourcesVisible) void client.invalidateQueries({ queryKey: queryKeys.workbench.sources(projectId) }, { cancelRefetch: false });
  }, [client, inWorkbench, projectId, sourcesVisible, versionId, proposalVersionId]);

  // Alignment can finish after the source has become readable. Only refresh dependent
  // panels when the project has gained, lost or updated an aligned source.
  const alignedSources = useMemo(() => query.data?.sources
    .filter(source => source.status === 'ready' && (source.aligned_atom_count ?? 0) > 0)
    .map(source => [source.id, source.updated_at, source.aligned_atom_count].join('/')).sort().join('|'), [query.data?.sources]);
  const previousAlignment = useRef<string>(undefined);
  useEffect(() => {
    const previous = previousAlignment.current;
    previousAlignment.current = alignedSources;
    if (previous === undefined || alignedSources === undefined || previous === alignedSources) return;
    if (buildId) void client.invalidateQueries({
      queryKey: queryKeys.knowledgeBuilder.detail(buildId),
    }, { cancelRefetch: false });
    void client.invalidateQueries({ queryKey: learningKey(userId, projectId) });
    void client.invalidateQueries({ queryKey: ['learning-knowledge-version', userId, projectId] });
    void client.invalidateQueries({ queryKey: ['knowledge-block-resources', userId] });
    void client.invalidateQueries({ queryKey: ['knowledge-atom-micro-lesson', userId] });
  }, [alignedSources, buildId, client, projectId, userId]);
  const selected = selectedReadySources(query.data?.sources ?? []);
  const [anchor, setAnchor] = useState<SourceAnchor | null>(null);
  const [addSourceOpen, setAddSourceOpen] = useState(false);
  const [passages, setPassages] = useState<GraphPassage[]>([]);
  const [sideNote, setSideNote] = useState<{ title: string; block: string; content: ReactNode }>();
  const reading = sidebar.view === 'studio' && projectViewMode === 'graph' && !configuring && sideNote;
  if (sideNote && !reading) setSideNote(undefined);
  const [projectScope, setProjectScope] = useState(projectId);
  if (projectScope !== projectId) {
    setProjectScope(projectId);
    setExcerpt(undefined);
    setDragExcerpt(undefined);
    setSideNote(undefined);
    setKnowledgeCanvas({ kind: 'graph' });
    setGraphReturn(undefined);
    setGraphSource(undefined);
    setAnchor(null);
    setAddSourceOpen(false);
    setLocatedFile(undefined);
    setReviewFocus(undefined);
  }
  useLayoutEffect(() => () => {
    ++pendingBlockEntry.current;
    excerptTarget.current = undefined;
    unsyncedWrite.current = false;
  }, [projectId]);
  const openSources = () => {
    setAnchor(null);
    openSidebar('project-sources');
  };
  const resourcesOpen = chatVisible || !!sidebar.view || workspace.sidebar.visible || notesVisible;
  useLayoutEffect(() => {
    if (!closedBook) return;
    setNavigationOpen(false);
    if (resourcesOpen) closeSidebar();
  }, [closedBook, closeSidebar, resourcesOpen, setNavigationOpen]);

  const toggleResources = () => {
    if (resourcesOpen) sidebar.close();
    else openSources();
  };
  function locateGraphSource(source: ProjectSourceList['sources'][number], target?: SourceAnchor) {
    setGraphSource({ id: source.id, title: source.title, blockId: target?.blockId,
      locate: next => setAnchor(target && target.blockId === next.blockId ? target : next) });
  }
  const onSelect = useCallback((target: SourceAnchor) => {
    setAnchor(target);
    openSidebar('project-sources');
  }, [openSidebar, setAnchor]);
  useEffect(() => {
    function onFileEvent(event: Event) {
      const detail = (event as CustomEvent<{ projectId: number; path: string }>).detail;
      if (detail.projectId !== projectId || !folderId) return;
      void refreshFolder();
      if (event.type === 'unimind:locate-project-file') {
        setLocatedFile(detail.path);
        setAnchor(null);
        openSidebar('project-sources');
      } else unsyncedWrite.current = true;
    }
    window.addEventListener('unimind:project-file-written', onFileEvent);
    window.addEventListener('unimind:locate-project-file', onFileEvent);
    return () => {
      window.removeEventListener('unimind:project-file-written', onFileEvent);
      window.removeEventListener('unimind:locate-project-file', onFileEvent);
    };
  }, [projectId, folderId, refreshFolder, openSidebar]);
  const locateMention = useCallback((blockId: number) => {
    if (!buildId) return;
    ++pendingBlockEntry.current;
    setKnowledgeCanvas({ kind: 'graph', buildId });
    setGraphReturn({ buildId, blockId, locate: true });
    selectView(projectId, 'graph');
    if (isMobile) closeSidebar();
  }, [buildId, selectView, projectId, isMobile, closeSidebar]);
  const mentions = useGraphMentions(blocks);
  const citationContext = {
    graph: !isMobile && buildId && tree?.status === 'COMPLETED' && !configuring && mentions ? { ...mentions, locate: locateMention } : undefined,
    readerAnchor: anchor, passages, onPassages: setPassages,
    onSelect, projectId, conversationId: chat.conversationId, projectSources: query.data?.sources,
  };
  const getSources = useCallback(() => client.getQueryData<ProjectSourceList>(queryKeys.workbench.sources(projectId)), [client, projectId]);
  const getExtraPayload = useCallback(() => ({
    workbench_source_ids: selectedReadySources(getSources()?.sources ?? []).map(source => source.id),
    ...(folderId && { project_folder_id: folderId }),
    ...getLearningPayload(),
  }), [getSources, getLearningPayload, folderId]);
  const beforeSend = useCallback(async () => {
    if (legacyBlockId !== undefined) throw new Error(t('正在打开知识块对话…'));
    if (!getSources()) throw new Error(t('请先加载项目资料，再发送消息。'));
    if (folderId && unsyncedWrite.current) {
      try {
        await syncFolder();
        unsyncedWrite.current = false;
      } catch { toast.error(t('文件夹同步失败，请在资料源中重试。')); }
    }
  }, [getSources, legacyBlockId, folderId, syncFolder]);
  const blockMessages = (id: number) => {
    const session = matches.byBlock.get(id);
    return session && session.id === chat.activeSessionId ? chat.messages : session?.messages ?? [];
  };
  const relatedBlockIds = new Set<number>();
  if (!isMobile && (projectViewMode === 'graph' || dragExcerpt)) {
    for (const block of tree?.blocks ?? []) {
      if (block.resources?.length ||
        Object.values(graphMessageNotes(blockMessages(block.id))).some(Boolean)) relatedBlockIds.add(block.id);
    }
  }
  const graphLookupPending = workspace.query.isPending || (!buildId && motherTrees.list.isPending);
  const graphLookupError = (!project && workspace.query.isError) || (projectViewMode === 'graph' && !buildId && motherTrees.list.isError);
  const canTeach = buildId && tree?.project_id === projectId && tree.requirements?.stage_preview !== 'finance_431_stage_preview' && ['STREAMING', 'COMPLETED'].includes(tree.status);
  const startTeaching = async (block?: number) => {
    if (!buildId || !chat.bot || opening) return;
    const request = ++pendingBlockEntry.current;
    const selection = chat.getSelectionVersion();
    const isCurrent = () => request === pendingBlockEntry.current && selection === chat.getSelectionVersion()
      && useAuthStore.getState().user?.id === userId;
    sidebar.close();
    const entry = block ?? 'resume';
    setOpeningEntry(entry);
    try {
      const url = `/ai/projects/${projectId}/learning/ulp/teach/${buildId}/`;
      const { data: page } = await api.get(url, { params: { block } });
      if (!isCurrent()) return;
      const { data } = await api.post(url, { unit: page.unit, revision: page.revision, block: page.block,
        intent: 'open', bot_id: chat.bot.id }, { timeout: 200000 });
      if (!isCurrent()) return;
      const { data: history } = await api.get<Message[]>('/ai/history/', {
        params: { bot_id: chat.bot.id, conversation_id: data.conversation_id },
      });
      if (!isCurrent()) return;
      const session = chat.groupIntoSessions(restoreVisualSteps(history.filter(m => m.content !== '[Thinking...]')))[0];
      if (!session || session.projectId !== projectId || session.conversationId !== data.conversation_id) {
        throw new Error('未能读取当前项目的带学对话。');
      }
      const enter = () => {
        if (!isCurrent()) return;
        chat.setSessions(prev => [...prev.filter(s => s.conversationId !== session.conversationId), session]);
        chat.handleLoadSession(session, false, true);
        const key = `ulp-draft:${userId}:${projectId}:${page.unit}:${page.revision}`;
        const draft = sessionStorage.getItem(key);
        if (draft && latestTeaching(session.messages)?.metadata?.ulp?.revision === page.revision) {
          chat.setInput(current => current || draft);
          sessionStorage.removeItem(key);
        }
        selectView(projectId, 'chat');
        requestAnimationFrame(() => chat.scrollToLatest('instant'));
      };
      if (isMobile) await transitionLesson(entry, 'enter', enter);
      else enter();
    } catch (error) {
      if (isCurrent()) toast.error(formatApiErrorToast(error, '暂时无法打开带学对话，请重试。'));
    } finally {
      setOpeningEntry(undefined);
    }
  };
  const resumeBlock = useMemo(() => {
    const unit = `ulp-live:${buildId}:${tree?.version}`;
    let latest: { revision: number; block: number } | undefined;
    for (const [id, stage] of Object.entries(stageProgressByBlock ?? {})) {
      if (stage.ulp_resume?.unit === unit) latest = { revision: stage.ulp_resume.revision, block: Number(id) };
    }
    for (const session of projectSessions) {
      const item = latestTeaching(session.messages)?.metadata?.ulp;
      if (item?.unit === unit && item.revision > (latest?.revision ?? 0)) latest = item;
    }
    return latest && adapted?.blockById.get(latest.block);
  }, [projectSessions, stageProgressByBlock, adapted, buildId, tree?.version]);
  const resumeButton = canTeach && (
    <button type="button" className="um-agent-button um-agent-button-primary um-resume-learning"
      disabled={!resumeBlock || opening} onClick={() => startTeaching()}>{t('继续学习')}</button>
  );
  const startExcerptDrag: React.PointerEventHandler<HTMLElement> = event => {
    startGraphDrag(event.nativeEvent, event.currentTarget, chat.conversationId, item => {
      setDragExcerpt(item?.kind === 'pin' ? item.pin : undefined);
    }, (item, target) => {
      if (item.kind !== 'pin') return;
      if (target.dataset.blockId) pinExcerpt(Number(target.dataset.blockId), item.pin);
      else if (target.closest('[data-reflow-row]')?.getAttribute('data-reflow-row') === `graph:${projectId}`) projectNavigation?.onDropExcerpt?.(item.title);
    });
  };
  const mobileChapters = isMobile && inWorkbench && projectViewMode === 'graph' && buildId;
  const chapterSource = mobileChapters && graphSource?.id;
  const sourceLinks = useQuery({
    queryKey: ['knowledge-tree-sources', userId, buildId],
    queryFn: ({ signal }) => listTreeSources(buildId!, signal),
    enabled: !!chapterSource,
    staleTime: 60_000,
  });
  const related = chapterSource ? sourceLinks.data?.sources.find(source => source.project_source_id === chapterSource)?.alignments : undefined;
  const chapterListRef = useRef<HTMLElement | null>(null);
  const restoreChapters = useCallback((list: HTMLElement | null) => {
    chapterListRef.current = list;
    if (list && chapterPosition.current.buildId === buildId) list.scrollTop = chapterPosition.current.top;
  }, [buildId]);
  useLayoutEffect(() => {
    if (!related?.length) return;
    const list = chapterListRef.current;
    const row = list?.querySelector('[data-related]');
    if (!list || !row) return;
    const bounds = list.getBoundingClientRect();
    const target = row.getBoundingClientRect();
    if (target.top < bounds.top || target.bottom > bounds.bottom) {
      row.scrollIntoView({ block: 'center', behavior: prefersReducedMotion() ? 'instant' : 'smooth' });
    }
  }, [related]);
  const chapters = useMemo(() => {
    if (!mobileChapters || !adapted) return [];
    const layout = computeColumnLayout(adapted.blocks, adapted.edges.filter(edge => edge.isRetained));
    const groups = graphChapters(layout, graphState.stageTitleByBlock);
    return groups.length ? groups : [{ id: 0, title: t('章节列表'), columns: layout.columns }];
  }, [mobileChapters, adapted, graphState, locale]);
  let chapterList: ReactNode;
  if (!mobileChapters) chapterList = null;
  else if (graph.isError && !tree) chapterList = <button className="m-auto" onClick={() => void graph.refetch()}>{t('重试')}</button>;
  else if (!tree || ['PENDING', 'RUNNING'].includes(tree.status)) chapterList = <p className="m-auto" role="status">{t('加载中…')}</p>;
  else if (!blocks?.length) chapterList = <p className="m-auto">{t('暂无章节')}</p>;
  else {
    let current = canTeach && resumeBlock?.materializationStatus === 'ready' ? resumeBlock : undefined;
    if (!canTeach) for (const session of [...projectSessions].reverse()) {
      const id = matches.bySession.get(session.id);
      const block = id !== undefined && adapted?.blockById.get(id);
      if (block && block.materializationStatus === 'ready') {
        current = block;
        break;
      }
    }
    const next = current ?? chapters.flatMap(group => group.columns.flatMap(column => column.blocks))
      .find(block => block.materializationStatus === 'ready');
    function row(block: AdaptedBlock, number?: number) {
      const resume = number === undefined;
      const entry = resume ? 'resume' : block.id;
      const ready = block.materializationStatus === 'ready';
      return <button type="button" key={entry} data-chapter-entry={entry} disabled={opening || !ready}
        data-related={!resume && related?.some(item => item.block === block.id) || undefined}
        aria-current={!resume && current?.id === block.id ? 'step' : undefined} onClick={event => {
          chapterPosition.current = { buildId, top: event.currentTarget.closest('.um-chapter-list')!.scrollTop, resume };
          if (canTeach) void startTeaching(resume ? undefined : block.id);
          else void enterBlockChat(block);
        }}>
        <span>{resume ? t(current ? '继续学习' : '开始学习') : String(number + 1).padStart(2, '0')}</span>
        <strong>{block.shortTitle}</strong>
        {openingEntry === entry ? <Spinner size={18} className="animate-spin motion-reduce:animate-none" aria-label={t('加载中…')} />
          : !ready ? <small>{t('准备中')}</small> : resume && <ArrowRight size={20} />}
      </button>;
    }
    chapterList = <nav className="um-chapter-list" ref={restoreChapters} aria-label={t('章节列表')}>
      {chapterSource && !related?.length && <p role="status" className="um-source-status" data-loading={sourceLinks.isPending || undefined}>
        <span>{sourceLinks.isPending ? t('加载中…') : sourceLinks.isError
          ? <button type="button" onClick={() => void sourceLinks.refetch()}>{t('重试')}</button>
          : t('暂无关联章节')}</span>
      </p>}
      {next && row(next)}
      {chapters.map((group, index) => <section key={group.id}>
        <h2>{group.title || t('第 {0} 章', { 0: index + 1 })}</h2>
        {group.columns.flatMap(column => column.blocks).map(row)}
      </section>)}
    </nav>;
  }
  const buildCanvas = !isMobile && (projectViewMode === 'graph' || dragExcerpt) && project && buildId && !configuring
    ? <div className={dragExcerpt ? 'absolute inset-0 z-20 flex flex-col bg-background' : 'um-zen-view-enter-graph flex min-h-0 min-w-0 flex-1 flex-col'}
        data-excerpt-drag={!!dragExcerpt || undefined}>
      <ProjectKnowledgeGraph key={buildId} buildId={buildId} project={project} mode="workbench"
        openedBlockIds={new Set(matches.byBlock.keys())} sidePanelOpen={resourcesOpen}
        hasRelated={id => relatedBlockIds.has(id)} relatedChats={relatedChats} graphSource={graphSource}
        onSelectBlock={id => setSelection(id === undefined ? undefined : { buildId, id })}
        onAskBlocks={!isMobile && !dragExcerpt ? prompt => {
          setSelection(undefined);
          openChatSidebar();
          if (chat.input.trim()) chat.setInput(`${chat.input}\n${prompt}`);
          else workspace.prefill(prompt);
        } : undefined}
        renderRelated={(id, links) => {
          const block = tree?.blocks.find(item => item.id === id);
          const target = adapted?.blockById.get(id);
          return tree && block && target && <GraphBlockLinks tree={tree} block={block} {...links}
            messages={blockMessages(id)} onStudy={(source, question) => void enterBlockChat(target, source, question)}
            onOpenExcerpt={openExcerpt} onRead={(title, content) => {
              setSideNote({ title, block: block.short_title, content });
              openSidebar('studio');
            }} />;
        }}
        viewportKey={spaceStorageKey(['graph-view', userId, projectId, buildId].join(':'))}
        returnFocus={graphReturn?.buildId === buildId ? graphReturn : undefined}
        onProposal={() => { workspace.show('proposal'); workspace.openLearning(); }}
        resumeButton={resumeButton}
        onOpenBlockChat={(id, block) => canTeach ? startTeaching(id) : void enterBlockChat(block)} onRebuild={openIntake} onRebuilt={openGraph} />
    </div>
    : undefined;
  const showGraphIntake = !isMobile && projectViewMode === 'graph' && (configuring || (!buildId && !graphLookupPending));
  const projectComposer = (controls: ChatComposerControls, projectTitle?: ReactNode) => {
    const inline = projectTitle === undefined;
    const setup = !inline && knowledgeCanvas.kind === 'intake' ? knowledgeCanvas : undefined;
    const chatEnabled = inline || !showGraphIntake;
    return project && query.data && <ProjectKnowledgeIntake key={`${projectId}:${setup?.request ?? chat.conversationId}`}
      project={project} projectTitle={projectTitle} motherTrees={motherTrees} sources={query.data.sources}
      initialBuild={setup?.initialBuild} onStartBuild={openGraph} onRebuild={openIntake}
      inline={inline ? chat.hasConversation ? 'chat' : 'landing' : undefined}
      controls={chatEnabled ? controls : undefined} choices={!buildId && !setup?.initialBuild ? [intakeChoices, setIntakeChoices] : undefined} />;
  };
  const intakeCanvas = project && (showGraphIntake || (showInitialIntake && !graphLookupPending && !graphLookupError))
    ? (projectTitle: ReactNode, controls: ChatComposerControls) => <section className="relative flex min-h-0 flex-1 flex-col overflow-y-auto px-4 py-10 md:px-6 [&>section]:shrink-0">
      {showGraphIntake && configuring && buildId && (
        <Button variant="ghost" size="sm" className="absolute left-4 top-4" onClick={() => openGraph(buildId)}>
          <ArrowLeft size={16} />{t('返回知识图谱')}
        </Button>
      )}
      {query.data ? projectComposer(controls, projectTitle)
        : query.isError ? <div className="grid justify-items-start gap-2" role="alert">
          <p>{t('项目资料暂时无法读取。')}</p>
          <Button variant="outline" onClick={() => void query.refetch()}>{t('重试')}</Button>
        </div> : <p role="status">{t('正在读取项目资料…')}</p>}
    </section> : undefined;
  const projectCanvas = mobileChapters ? chapterList : (dragExcerpt ? undefined : buildCanvas) ?? intakeCanvas ?? (graphLookupError
    ? <div className="flex flex-1 flex-col items-center justify-center gap-3 p-4" role="alert">
      <p>{t('项目暂时无法打开，请重试。')}</p>
      <Button variant="outline" onClick={() => { void workspace.query.refetch(); void motherTrees.list.refetch(); }}>{t('重试')}</Button>
    </div> : graphLookupPending && (preferredView !== 'chat' || boundBlockId !== undefined) ?
      <p className="p-4" role="status">{t('正在读取项目信息…')}</p> : undefined);
  const unitProject = workspace.project;
  const unitBuild = inWorkbench ? buildId : unitProject?.knowledge?.builder?.build_id;
  const openUnit = () => {
    if (!unitProject) return;
    selectView(unitProject.project_id, 'ulp');
  };
  const unitCanvas = studying && unitProject && userId ? <UlpUnit key={unitProject.project_id}
    projectId={unitProject.project_id} userId={userId}
    onBack={() => inWorkbench ? openGraph(unitBuild) : selectView(unitProject.project_id, 'chat')}
    onCreateGraph={isMobile ? undefined : () => {
      selectView(unitProject.project_id, 'chat');
      if (inWorkbench) openIntake();
      else landing.onOpenKnowledgeIntake();
    }}
    graph={!isMobile && unitBuild && <ProjectKnowledgeGraph key={unitBuild} buildId={unitBuild} project={unitProject}
      mode="workbench" onProposal={() => { workspace.show('proposal'); workspace.openLearning(); }}
      onOpenBlockChat={inWorkbench ? (id, block) => canTeach ? startTeaching(id) : void enterBlockChat(block) : undefined}
      onRebuilt={id => {
        if (inWorkbench) openGraph(id);
        else { selectView(unitProject.project_id, 'chat'); landing.onOpenKnowledgeGraph(id); }
      }} />} /> : undefined;
  const pathWorkspace = projectViewMode === 'graph' ? { ...workspace, ask: (...args: Parameters<typeof workspace.ask>) => {
    showChat();
    workspace.ask(...args);
  }, prefill: (text: string) => {
    showChat();
    workspace.prefill(text);
  } } : workspace;
  return <WorkbenchCitationContext.Provider value={inWorkbench ? citationContext : null}>
    <Dialog open={!!excerpt} onOpenChange={open => { if (!open) setExcerpt(undefined); }}>
      <DialogContent aria-describedby={undefined}>
        <DialogTitle className="text-base">{t('固定到知识块')}</DialogTitle>
        <div className="grid max-h-[50vh] overflow-auto">
          {blocks?.map(block => <Button key={block.id} variant="ghost" className="justify-start"
            onClick={() => excerpt && pinExcerpt(block.id, excerpt)}>{block.shortTitle}</Button>)}
        </div>
      </DialogContent>
    </Dialog>
    {workspace.sidebar.host && createPortal(
      <LearningPathCanvas workspace={pathWorkspace} messages={chat.messages} conversationId={chat.conversationId}
        onOpenChapters={isMobile && inWorkbench && buildId ? () => { closeLearningPath(); openGraph(buildId); } : undefined}
        mobileLessonTitle={isMobile && lesson ? lesson.transfer_title || lesson.title : undefined}
        studyButton={resumeButton || (!inWorkbench && quizEnabled &&
          <button type="button" className="um-agent-button um-agent-button-primary" onClick={openUnit}>
            <NotePencil size={16} />{t('材料研读')}
          </button>)}
        growthStatus={focusActive && tree && <ProjectBlockGrowthStatus tree={tree} />}
        onOpenKnowledgeGraph={isMobile ? undefined : inWorkbench ? openGraph : id => {
          if (unitProject) selectView(unitProject.project_id, 'chat');
          landing.onOpenKnowledgeGraph(id);
        }}
        onOpenKnowledgeIntake={isMobile ? undefined : inWorkbench ? () => openIntake() : landing.onOpenKnowledgeIntake}
        onOpenBlock={inWorkbench ? canTeach ? startTeaching : openBlockById : undefined} onOpenSources={inWorkbench ? openSources : undefined} />, workspace.sidebar.host,
    )}
    {inWorkbench && sidebar.host && createPortal(<>
      <section id="sidebar-panel-project-sources" aria-labelledby="sidebar-tab-project-sources" role="tabpanel" className="um-right-panel-content um-wb-sidebar" hidden={sidebar.view !== 'project-sources'}>
        <WorkbenchSourcesPane key={projectId} projectId={projectId} query={query} activeAnchor={isMobile && !sourcesVisible ? null : anchor} folder={projectFolder} locate={locatedFile}
          addOpen={addSourceOpen} setAddOpen={setAddSourceOpen}
          onSelect={target => {
            onSelect(target);
            const source = query.data?.sources.find(item => item.id === target.sourceId);
            if (!isMobile && projectViewMode === 'graph' && source?.status === 'ready') locateGraphSource(source);
          }} onBack={() => { setAnchor(null); setGraphSource(undefined); }}
          onLocateSource={tree?.status === 'COMPLETED' && !configuring ? (source, target) => {
            if (isMobile || projectViewMode !== 'graph') openGraph(buildId);
            locateGraphSource(source, target);
            if (!isMobile) setAnchor(target ?? { sourceId: source.id });
          } : undefined}
          conversationId={chat.conversationId} />
      </section>
      <section id="sidebar-panel-studio" aria-labelledby="sidebar-toolbox-trigger" role="region" className="um-right-panel-content um-wb-sidebar" hidden={!toolboxVisible}>
        {reading && <>
          <header className="um-wb-pane-header"><h2>{reading.block}</h2></header>
          <div className="um-wb-reader-content">
            <h2 className="font-semibold break-words">{reading.title}</h2>
            {reading.content}
          </div>
        </>}
        <div className={reading ? 'hidden' : 'contents'}>
        <WorkbenchStudioPane key={projectId} projectId={projectId} sources={query.data?.sources ?? []} selected={selected} motherTrees={motherTrees}
          toolboxOpenRequest={sidebar.toolboxOpenRequest} onChooseSources={isMobile ? () => {
            if (query.data?.sources.length) openSources();
            else setAddSourceOpen(true);
          } : undefined}
          onOpenGraph={openGraph} onOpenIntake={openIntake}
          onAskXiaoYu={(prompt: string) => {
            sidebar.close();
            showChat();
            workspace.ask(prompt);
          }} />
        </div>
      </section>
    </>, sidebar.host)}
    <XiaoYuConversation getExtraPayload={inWorkbench ? getExtraPayload : getLearningPayload}
      beforeSend={inWorkbench ? beforeSend : undefined}
      toolbarAction={inWorkbench ? undefined : landing.props.toolbarAction}
      landingShortcuts={landing.props.landingShortcuts}
      selectView={selectView} openProjectGraph={openProjectGraph} projectNavigation={projectNavigation} deleteReflow={deleteReflow}
      onSelectProjectSession={session => {
        if (!inWorkbench) {
          landing.clearKnowledge();
          return false;
        }
        const id = session.projectId === projectId ? matches.bySession.get(session.id) : undefined;
        const block = id === undefined ? undefined : adapted?.blockById.get(id);
        if (block) void enterBlockChat(block);
        else {
          ++pendingBlockEntry.current;
        }
        return !!block;
      }}
      workbench={unitCanvas ? { canvas: unitCanvas, canSend: false, renderEmpty: () => null } : inWorkbench ? {
        canSend: !!query.data && legacyBlockId === undefined,
        hasGraph: motherTrees.list.data?.some(row => row.status === 'STREAMING' || row.status === 'COMPLETED'),
        canvas: opening && !isMobile && projectViewMode === 'graph'
          ? <div className="m-auto px-6 text-center text-sm text-muted-foreground" role="status">
            <p className="animate-pulse">小宇正在准备讲解…</p>
          </div> : projectCanvas,
        sidebarChat: !opening && !isMobile && !!buildCanvas && !dragExcerpt && tree?.status === 'COMPLETED',
        excerptCanvas: dragExcerpt && buildCanvas,
        onExcerptPointerDown: canDropExcerpt ? startExcerptDrag : undefined,
        renderComposer: !isMobile && !activeBlock && (!buildId || chat.hasConversation) ? projectComposer : undefined,
        onDraftSent: intakeCanvas ? showChat : undefined,
        interactiveStage: focusActive,
        closedBook,
        graphContext: graphBlock && [graphBlock.shortTitle, graphBlock.narrativeSummary].filter(Boolean).join(' · '),
        hideBefore: lesson?.module === 'verify' ? teachingMessage?.id : undefined,
        mobileLesson: lesson && {
          title: lesson.transfer_title || lesson.title,
          onBack: () => void transitionLesson(chapterPosition.current.resume ? 'resume' : lesson.block, 'return', () => openGraph(lesson.unit.split(':')[1])),
        },
        chatHeader: lesson ? <UlpTeaching lesson={lesson} onBack={() => openGraph(lesson.unit.split(':')[1])} />
          : projectViewMode === 'graph' && buildCanvas ? graphBlock && (
          <div className="flex shrink-0 items-center gap-2 border-b px-4 py-2 text-sm text-muted-foreground">
            <Graph size={16} className="shrink-0 text-primary" />
            <span className="truncate" title={graphBlock.narrativeSummary}>{graphBlock.shortTitle}</span>
            <Button size="icon" variant="ghost" className="ml-auto size-7" aria-label={t('移除知识块引用')}
              onClick={() => setSelection(undefined)}><X size={14} /></Button>
          </div>
        ) : activeBlock && tree && project
          ? <ProjectBlockChatHeader key={streamKey} tree={tree} block={activeBlock}
            progress={blockProgress} onBack={showGraph} onStepChange={onStepChange}
            onOpenAtom={id => id == null ? openSources() : openStudyAtom(id)}
            activeStepIndex={activeStepIndex} completedStepIndices={completedStepIndices} skippedStepIndices={skippedStepIndices} mastery={mastery}
            onToggleNavigation={() => setNavigationOpen(!navigationOpen)} navigationOpen={navigationOpen}
            onToggleResources={toggleResources} resourcesOpen={resourcesOpen}
            assessment={mode === 'assessment' ? {
              index: assessment.index, total: assessment.total, onBack: () => setAssessmentEntry(undefined),
              pitfalls: archivedPitfalls,
            } : undefined}
            stageProgress={interactiveLesson?.progress} stagePitfalls={interactive || archivedPitfalls.length ? archivedPitfalls : undefined}
            closedBook={closedBook} learnerLevel={{ level: learnerLevel.level, selectLevel: selectLearnerLevel }} />
          : !isMobile && buildId ? <div className="shrink-0 px-3 pt-2"><Button variant="ghost" size="sm" onClick={showGraph}><ArrowLeft size={16} />{t('返回知识图谱')}</Button></div>
          : null,
        studyDraft: explanation.studyDraft,
        studySceneKey: `${streamKey}:${mode === 'assessment' ? `assessment:${assessment.index}` : explanation.panel ? 'explanation' : mastery ? 'mastery' : activeStepIndex}`,
        renderStudy: learningBlock && tree && project ? (onSend, canSend, conversation) => mode === 'assessment' ? <>
          <ZenBlockAssessment {...assessment.view} onReturnToGraph={() => void returnFromAssessment()}
            onReviewWeakness={reviewAssessmentWeakness} />
          {conversation}
        </> : loadingReviewLesson
          ? <section className="lesson-stages"><div className="stage-wrap"><p role="status">{t('正在读取复习安排…')}</p></div></section>
          : reviewLessonFailed && !interactive
          ? <section className="lesson-stages"><div className="stage-wrap">
            <p role="alert">{t(stageLesson.isError ? '暂时无法读取微课件。' : stageLessonResponse?.error_message || '暂时无法生成微课件。')}</p>
            <button type="button" className="stage-ghost"
              onClick={() => stageLesson.isError ? void stageLesson.refetch() : generateStageLesson(true)}>{t('重试')}</button>
          </div></section>
          : interactiveLesson && stageEntry && studyGroup
          ? <ProjectBlockLesson key={interactiveLesson.key} flow={interactiveLesson} block={learningBlock} atom={stageEntry.atom}
            expression={explanation.entry} expressionPanel={explanation.panel}
            conversation={conversation}
            upgrade={{ pending: stageLessonGenerating, failed: generationFailed, refresh: () => generateStageLesson(true) }}
            onNeedScaffold={reason => selectLearnerLevel('novice', reason)}
            onAsk={canSend ? onSend : undefined}
            onFinish={() => onStepChange(nextStudyStep === -1 ? activeStepIndex : nextStudyStep,
              { complete: activeStepIndex, finish: nextStudyStep === -1 })} onBack={showGraph}
            hasNextStep={nextStudyStep !== -1}
            onReviewStart={() => {
              if (activeBlockId !== undefined) setReviewFocus({ blockId: activeBlockId, atomId: stageEntry.atom.id });
            }}
            onOpenAssessment={skippedLearning => {
              if (!skippedLearning) onStepChange(activeStepIndex, { complete: activeStepIndex });
              openAssessment(skippedLearning);
            }}
            entries={studyGroup.entries} onSelectAtom={atomId => selectAtom(studyGroup.step.id, atomId)} />
          : <ProjectBlockOnboarding key={streamKey}
          expression={explanation.entry} expressionPanel={explanation.panel}
          tree={tree} block={learningBlock} projectId={projectId} onOpenAssessment={openAssessment}
          learnerLevel={learnerLevel.level} requireScaffold={requireScaffold} onNeedScaffold={() => selectLearnerLevel('novice', 'confused')}
          canSend={canSend} onSend={onSend} conversation={conversation} onBack={showGraph}
          nextBlocks={nextBlocks} onOpenNextBlock={openBlockById}
          activeStepIndex={activeStepIndex} completedStepIndices={completedStepIndices} skippedStepIndices={skippedStepIndices}
          onStepChange={onStepChange} mastery={mastery} selectedAtoms={selectedAtoms} onSelectAtom={selectAtom} /> : undefined,
        renderEmpty: (onSend, canSend) => !isMobile && !activeBlock && !hasGeneralConversation && query.data && <WorkbenchOverviewBanner
          projectId={projectId} totalCount={query.data.total_count} selected={selected} canSend={canSend} onSend={onSend} />,
      } : landing.props.workbench} />
  </WorkbenchCitationContext.Provider>;
}

function XiaoYuConversation({ selectView, openProjectGraph, deleteReflow, onSelectProjectSession, projectNavigation, ...props }: ProjectNavigationActions &
  Pick<AgentChatLayoutProps, 'getExtraPayload' | 'toolbarAction' | 'beforeSend' | 'workbench' | 'landingShortcuts'> & {
    projectNavigation?: ProjectSidebarNavigation;
    onSelectProjectSession?: (session: ConversationSession) => boolean;
  }) {
  const { chat, openProject } = useXiaoYuChat();
  const isMobile = useIsMobile();
  const personal = isPersonalWorkspace();
  return <AgentChatLayout
    {...props} composerId={learningComposerId}
    appearance="native" layout="inline" enableNoteMentions inputTourClass="xiaoyu-input"
    sidebar={props => <NativeSessionSidebar initialInstructions={chat.input} deleteReflow={deleteReflow} claimMenuRequest={props.claimMenuRequest}
      sessions={props.sessions} activeSessionId={props.activeSessionId} thinkingIds={props.thinkingIds} unreadIds={props.unreadIds}
      onSelect={props.onLoadSession} onUpdate={props.onUpdateSession} onDelete={props.onDeleteSession}
      onNew={props.onNewConversation} botDisplayName={props.botDisplayName} projectControls={props.projectControls}
      projectNavigation={projectNavigation} onOpenProjectGraph={personal ? openProjectGraph : undefined}
      onNewInProject={id => { selectView(id, 'chat'); props.onNewInProject(id); }} />}
    skills={SKILLS.map(skill => ({ ...skill, label: t(skill.label), prompt: t(skill.prompt) }))} typewriterWords={[t('让小宇分析薄弱知识点'), t('让小宇安排今天的复习'), t('让小宇推荐适合的课程'), t('让小宇看看复习进度')]}
    chatPlaceholder={props.workbench?.renderStudy ? t('随时问小宇…') : isMobile ? t('问问小宇') : t('和小宇对话，@ 引用笔记…')}
    landingTitle={t('小宇')} landingDescription="" botDisplayName={t('小宇')}
    onDeleteSession={() => {}}
    onOpenProject={isMobile ? id => {
      selectView(id, 'chat');
      if (id !== chat.projectId) void openProject(id);
    } : personal ? id => openProjectGraph(id, projectNavigation?.graphActive ? 'graph' : 'project') : undefined}
    onLoadSession={(session, handler) => {
      if (onSelectProjectSession?.(session)) return;
      if (session.projectId) selectView(session.projectId, 'chat');
      handler(session);
    }}
  />;
}

export default XiaoYu;
