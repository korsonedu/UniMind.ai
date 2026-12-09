import { t, useLocale } from '@/i18n';
import { useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { Link, useSearchParams } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import api from '@/lib/api';
import { activeWorkspace } from '@/lib/activeWorkspace';
import { learningKey, learningUrl, type ProjectLearning } from '@/lib/projectLearning';
import { useIsMobile } from '@/lib/useIsMobile';
import { useInstitutionStore } from '@/store/useInstitutionStore';
import type { CourseProgress } from './course-center/types';
import { LearningPathCanvas } from '@/components/LearningPathCanvas';
import { learningComposerId, useLearningWorkspace } from '@/components/LearningWorkspace';
import { ArrowLeft, Target, CalendarCheck, CheckCircle, ChartBar, BookOpen, Lightbulb, ChatCircleText, Brain, Stethoscope, WarningCircle, PlayCircle, NotePencil, CaretRight } from '@phosphor-icons/react';
import AgentChatLayout, { type AgentChatLayoutProps } from '@/components/AgentChatLayout';
import NativeSessionSidebar, { type ProjectSidebarNavigation } from '@/components/NativeSessionSidebar';
import { useNotesSidebarAvailability, WorkbenchSidebarContext } from '@/components/WorkspaceContext';
import { useAuthStore } from '@/store/useAuthStore';
import { useXiaoYuChat } from './xiaoyu/xiaoYuChatContext';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog';
import '@/components/workbench/workbench.css';
import { WorkbenchOverviewBanner } from '@/components/workbench/WorkbenchOverviewBanner';
import { WorkbenchSourcesPane } from '@/components/workbench/WorkbenchSourcesPane';
import { WorkbenchStudioPane } from '@/components/workbench/WorkbenchStudioPane';
import { WorkbenchCitationContext } from '@/components/workbench/workbenchCitations';
import { queryKeys } from '@/lib/queryKeys';
import { selectedReadySources, useWorkbenchSources } from '@/lib/workbenchApi';
import { isPersonalWorkspace, personalWorkbenchProjectId } from '@/lib/workbenchMode';
import type { ProjectSourceList, SourceAnchor } from '@/types/workbench';
import type { ProjectMotherTreeSummary } from '@/types/motherTree';
import { ProjectKnowledgeGraph } from '@/components/ProjectKnowledgeGraph';
import { getProjectGraphState, useProjectKnowledgeBuild } from '@/lib/projectKnowledgeGraph';
import { BlockStudyDialog } from '@/components/BlockStudyDialog';
import { ProjectBlockChatHeader } from '@/components/ProjectBlockChatHeader';
import { ProjectBlockOnboarding } from '@/components/ProjectBlockOnboarding';
import { ProjectKnowledgeIntake } from '@/components/ProjectKnowledgeIntake';
import { isBuildingMotherTree, isStoppedMotherTree, useWorkbenchMotherTrees } from '@/lib/workbenchMotherTree';
import { BUILD_STAGE_LABELS } from '@/types/knowledgeBuilder';
import { adaptKnowledgeTree, deriveBlockStates, type AdaptedBlock } from '@/lib/knowledgeBuilderLayout';
import type { ConversationSession } from '@/hooks/useAgentConversation';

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

type SelectWorkbenchView = (projectId: number, mode: 'graph' | 'chat') => void;

export const XiaoYu = () => {
  useLocale();
  const { chat, initError, openProject, retryInitialization } = useXiaoYuChat();
  const userId = useAuthStore(state => state.user?.id);
  const projectId = personalWorkbenchProjectId(chat.projectId);
  const key = `${userId}:${chat.projectId}`;
  const [view, setView] = useState<{ projectId: number; mode: 'graph' | 'chat' }>();
  const [params] = useSearchParams();
  const selectView: SelectWorkbenchView = useCallback((projectId, mode) => setView({ projectId, mode }), []);
  const linkedConversation = params.get('conversation');
  const linkedProjectId = Number(params.get('project'));
  const linkKey = linkedConversation && linkedProjectId > 0 ? `${linkedProjectId}:${linkedConversation}` : null;
  const [handledLink, setHandledLink] = useState<string | null>(null);
  if (linkKey !== handledLink) {
    setHandledLink(linkKey);
    if (linkKey) setView({ projectId: linkedProjectId, mode: 'chat' });
  }
  const openProjectGraph = useCallback((id: number) => {
    selectView(id, 'graph');
    if (id !== projectId) void openProject(id);
  }, [openProject, projectId, selectView]);
  if (initError) return <div className="flex h-full flex-col items-center justify-center gap-3 p-4">
    <p role="status" className="text-sm text-muted-foreground">{t('小宇加载失败')}</p>
    <Button variant="outline" onClick={retryInitialization}>{t('重试')}</Button>
  </div>;
  return projectId === null
    ? <XiaoYuProject key={key} selectView={selectView} openProjectGraph={openProjectGraph} />
    : <XiaoYuWorkbench key={key} projectId={projectId} preferredView={view?.projectId === projectId ? view.mode : undefined}
      selectView={selectView} openProjectGraph={openProjectGraph} />;
};

type ProjectNavigationActions = {
  selectView: SelectWorkbenchView;
  openProjectGraph: (projectId: number) => void;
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
  const [requestedBuildId, setRequestedBuildId] = useState<string>();
  const completed = motherTrees.list.data?.find(tree => tree.id === requestedBuildId && tree.status === 'COMPLETED');
  const buildId = view.kind === 'graph' ? view.buildId : completed?.id;
  return <section className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto p-4">
    <div className="shrink-0">
      <Button variant="ghost" size="sm" onClick={onBack}><ArrowLeft size={16} />{t('返回项目对话')}</Button>
    </div>
    {buildId
      ? <ProjectKnowledgeGraph key={buildId} buildId={buildId} project={project} onProposal={onProposal} onLocateStage={onLocateStage} />
      : <ProjectKnowledgeIntake key={rebuild?.id} initialBuild={rebuild} project={project} motherTrees={motherTrees}
        selected={[]} trackedBuildId={requestedBuildId} onStartBuild={setRequestedBuildId} onRebuild={build => {
          setRequestedBuildId(undefined);
          setRebuild(build);
        }} />}
  </section>;
}

function XiaoYuProject({ selectView, openProjectGraph }: ProjectNavigationActions) {
  useLocale();
  const { chat } = useXiaoYuChat();
  const workspace = useLearningWorkspace();
  const [knowledgeView, setKnowledgeView] = useState<ProjectKnowledgeView>();
  const isMobile = useIsMobile();
  const openKnowledge = (view: ProjectKnowledgeView) => {
    if (isMobile) workspace.sidebar.close();
    setKnowledgeView(view);
  };
  const knowledgeCanvas = workspace.project && knowledgeView
    ? <ProjectLearningKnowledgeCanvas key={knowledgeView.kind} project={workspace.project} view={knowledgeView}
      onBack={() => setKnowledgeView(undefined)}
      onProposal={() => { workspace.show('proposal'); workspace.openLearning(); }}
      onLocateStage={workspace.locateStage} /> : undefined;
  const courseSpace = activeWorkspace();
  const { hasFeature, hasCourseCatalog } = useInstitutionStore();
  const { data: progress } = useQuery({
    queryKey: ['mobile-course-progress', courseSpace],
    enabled: isMobile && !chat.hasConversation && courseSpace !== 'personal' && hasCourseCatalog && hasFeature('course.video'),
    queryFn: async ({ signal }) => (await api.get<CourseProgress[]>('/courses/learning-progress/', { signal })).data,
    staleTime: 0,
    retry: false,
  });
  const resumeCourse = progress?.find(course => !course.is_finished && course.last_position > 0);
  useNotesSidebarAvailability(chat.hasConversation);
  return <>
    {workspace.sidebar.host && createPortal(<LearningPathCanvas workspace={workspace} messages={chat.messages} conversationId={chat.conversationId}
      onOpenKnowledgeGraph={buildId => openKnowledge({ kind: 'graph', buildId })}
      onOpenKnowledgeIntake={() => openKnowledge({ kind: 'intake' })} />, workspace.sidebar.host)}
    <XiaoYuConversation
      selectView={selectView} openProjectGraph={openProjectGraph}
      getExtraPayload={workspace.getExtraPayload}
      workbench={knowledgeCanvas ? { canvas: knowledgeCanvas, canSend: true, renderEmpty: () => null } : undefined}
      onSelectProjectSession={() => { setKnowledgeView(undefined); return false; }}
      toolbarAction={chat.projectId !== null || (!isMobile && courseSpace !== 'personal') ? { icon: BookOpen, label: t('学习路径'), tooltip: t('在右侧查看学习路径'), onClick: workspace.openLearning } : undefined}
      landingShortcuts={isMobile ? ({ fillPrompt }) => (
        <div className="um-m-landing-prompts" aria-label={t('学习快捷入口')}>
          <div className="um-m-prompt-pills">
            <button type="button" className="um-m-prompt-pill" onClick={() => fillPrompt(t(SKILLS[0].prompt))}>
              <Target size={14} /><span>{t('制定学习路径')}</span>
            </button>
            <button type="button" className="um-m-prompt-pill" onClick={() => fillPrompt(t(SKILLS[6].prompt))}>
              <Lightbulb size={14} /><span>{t('解释一个概念')}</span>
            </button>
            <button type="button" className="um-m-prompt-pill" onClick={() => fillPrompt(t(SKILLS[11].prompt))}>
              <PlayCircle size={14} /><span>{t('开始刷题')}</span>
            </button>
            <Link className="um-m-prompt-pill" to="/notes?new=1">
              <NotePencil size={14} /><span>{t('新建笔记')}</span>
            </Link>
          </div>
          {resumeCourse && (
            <Link className="um-m-resume-strip um-m-card" to={learningUrl(`/course/${resumeCourse.course}?view=video`, chat.projectId)}>
              <PlayCircle size={17} weight="fill" className="um-m-resume-play" />
              <span>{t('继续观看')}</span>
              <CaretRight size={14} className="um-m-resume-arrow" />
            </Link>
          )}
        </div>
      ) : undefined}
    />
  </>;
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
    if (session.learningActivity?.block_id !== undefined) continue;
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

function XiaoYuWorkbench({ projectId, preferredView, selectView, openProjectGraph }: ProjectNavigationActions & {
  projectId: number;
  preferredView?: 'graph' | 'chat';
}) {
  const locale = useLocale();
  const { chat } = useXiaoYuChat();
  const sidebar = useContext(WorkbenchSidebarContext);
  const isMobile = useIsMobile();
  const { open: openSidebar } = sidebar;
  const workspace = useLearningWorkspace({ autoOpen: false });
  const getLearningPayload = workspace.getExtraPayload;
  const project = workspace.project;
  const userId = useAuthStore(state => state.user?.id);
  const sourcesVisible = sidebar.view === 'project-sources';
  const toolboxVisible = sidebar.view === 'studio' || sidebar.view === 'home';
  const query = useWorkbenchSources(projectId, sourcesVisible || workspace.sidebar.visible);
  const motherTrees = useWorkbenchMotherTrees(projectId);
  const client = useQueryClient();
  const [selectedBuildId, setSelectedBuildId] = useState<string>();
  const [trackedBuildId, setTrackedBuildId] = useState<string>();
  const [intake, setIntake] = useState<{ initialBuild?: ProjectMotherTreeSummary }>();
  const [intakeSources, setIntakeSources] = useState(false);
  const [intakeAnchor, setIntakeAnchor] = useState<SourceAnchor | null>(null);
  const intakeHeading = useRef<HTMLHeadingElement>(null);
  const projectBuildId = project?.knowledge?.builder?.build_id;
  const builds = motherTrees.list.data ?? [];
  const buildId = selectedBuildId ?? projectBuildId ?? builds.find(tree => tree.status === 'COMPLETED')?.id;
  const buildNotice = builds.find(isBuildingMotherTree) ?? builds.find(tree => tree.id === trackedBuildId)
    ?? builds.find(isStoppedMotherTree);
  const graph = useProjectKnowledgeBuild(buildId);
  const tree = graph.data;
  const adapted = useMemo(() => tree && adaptKnowledgeTree(tree, locale === 'en' ? t : undefined), [tree, locale]);
  const usesProjectPlan = !!buildId && buildId === projectBuildId;
  const knowledge = usesProjectPlan ? project?.knowledge : undefined;
  const stages = usesProjectPlan ? project?.plan.stages : undefined;
  const graphState = useMemo(() => getProjectGraphState(knowledge, stages), [knowledge, stages]);
  const blocks = adapted?.blocks;
  const progress = useMemo(() => adapted && deriveBlockStates(adapted.blocks, adapted.edges, graphState.blockProgress), [adapted, graphState]);
  const projectSessions = useMemo(() => chat.sessions.filter(session => session.projectId === projectId), [chat.sessions, projectId]);
  const matches = useMemo(() => matchBlockSessions(blocks ?? [], projectSessions, graphState.stageByBlock), [blocks, projectSessions, graphState]);
  const hasGeneralConversation = projectSessions.some(session => session.learningActivity?.block_id === undefined && !matches.bySession.has(session.id));
  const graphLookupPending = workspace.query.isPending || (!buildId && motherTrees.list.isPending);
  const graphLookupError = (!project && workspace.query.isError) || (!buildId && motherTrees.list.isError);
  const firstIntake = preferredView === 'graph' && !buildId && !graphLookupPending && !graphLookupError;
  const intakeOpen = firstIntake || !!intake;
  const projectViewMode = firstIntake ? 'chat' : preferredView ?? 'chat';
  const boundBlockId = chat.learningActivity?.block_id;
  const legacyBlockId = !boundBlockId && projectViewMode === 'chat' ? matches.bySession.get(chat.activeSessionId ?? -1) : undefined;
  const legacySession = legacyBlockId === undefined ? undefined : matches.byBlock.get(legacyBlockId);
  const activeBlock = projectViewMode === 'chat' && boundBlockId !== undefined ? adapted?.blockById.get(boundBlockId) : undefined;
  const activeBlockId = activeBlock?.id;
  const learningBlock = activeBlock && tree?.blocks.find(block => block.id === activeBlock.id);
  const blockProgress = activeBlock && progress?.get(activeBlock.id);
  const [blockStudy, setBlockStudy] = useState<{
    buildId: string;
    blockId: number;
    atomId: number;
    tab: 'overview' | 'quiz';
    trigger: HTMLElement | null;
  }>();
  if (blockStudy && (blockStudy.blockId !== activeBlockId || blockStudy.buildId !== tree?.id)) setBlockStudy(undefined);
  const stageId = activeBlockId === undefined ? undefined : graphState.stageByBlock.get(activeBlockId);
  const versionId = project?.knowledge?.version_id;
  const blockVersionId = knowledge?.version_id;
  const { locateStage, clearStageFocus } = workspace;
  useEffect(() => {
    if (buildId && activeBlockId !== undefined) locateStage(stageId, { buildId, blockId: activeBlockId }, { openSidebar: !isMobile });
    else clearStageFocus();
  }, [activeBlockId, buildId, stageId, locateStage, clearStageFocus, isMobile]);
  const openBlockSession = chat.handleOpenBlockSession;
  useEffect(() => {
    const block = legacyBlockId === undefined ? undefined : adapted?.blockById.get(legacyBlockId);
    if (!block || !legacySession) return;
    void openBlockSession(projectId, blockTitle(block), {
      block_id: block.id, stage_id: graphState.stageByBlock.get(block.id), version_id: blockVersionId,
    }, legacySession);
  }, [adapted, blockVersionId, graphState.stageByBlock, legacyBlockId, legacySession, openBlockSession, projectId]);

  const pendingBlockEntry = useRef(0);
  const showGraph = () => {
    ++pendingBlockEntry.current;
    selectView(projectId, 'graph');
  };
  const openGraph = (buildId?: string) => {
    setSelectedBuildId(buildId);
    setTrackedBuildId(undefined);
    if (isMobile) sidebar.close();
    showGraph();
  };
  const openIntake = (initialBuild?: ProjectMotherTreeSummary) => {
    setIntakeSources(false);
    setIntakeAnchor(null);
    setIntake({ initialBuild });
  };
  const startBuild = (buildId: string) => {
    setTrackedBuildId(buildId);
    setIntake(undefined);
    setIntakeSources(false);
    setIntakeAnchor(null);
    if (sidebar.view || workspace.sidebar.visible) sidebar.close();
    showChat();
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
  const enterBlockChat = async (block: AdaptedBlock) => {
    const request = ++pendingBlockEntry.current;
    const opened = await connectBlockChat(block);
    if (!opened || request !== pendingBlockEntry.current) return;
    if (activeBlockId === block.id && buildId) locateStage(stageId, { buildId, blockId: block.id }, { openSidebar: !isMobile });
    if (isMobile) sidebar.close();
    selectView(projectId, 'chat');
  };
  const openBlockById = (id: number) => {
    const block = adapted?.blockById.get(id);
    if (block) void enterBlockChat(block);
  };
  const openBlockStudy = (atomId: number, tab: 'overview' | 'quiz') => {
    if (!tree || !learningBlock) return;
    setBlockStudy({ buildId: tree.id, blockId: learningBlock.id, atomId, tab,
      trigger: document.activeElement instanceof HTMLElement ? document.activeElement : null });
  };
  const openGeneralChat = () => {
    if (!boundBlockId && !matches.bySession.has(chat.activeSessionId ?? -1) && (chat.messages.length || chat.input.trim())) {
      showChat();
      return;
    }
    const existing = [...projectSessions].reverse().find(session => !session.learningActivity?.block_id && !matches.bySession.has(session.id));
    if (existing) chat.handleLoadSession(existing);
    else {
      chat.handleReset(false);
      chat.setProjectId(projectId);
    }
    showChat();
  };
  const projectNavigation: ProjectSidebarNavigation = {
    projectId,
    graphActive: projectViewMode === 'graph' || intakeOpen,
    activeBlockId: activeBlock?.id,
    blocks: (blocks ?? []).flatMap(block => {
      const session = matches.byBlock.get(block.id);
      if (!session) return [];
      const status = graphState.blockProgress[block.id];
      return [{ id: block.id, title: blockTitle(block), session,
        status: status === 'supported' ? 'completed' : status === 'review' || status === 'recheck' ||
          activeBlock?.id === block.id || session.messages.some(message => message.role === 'user') ? 'active' : 'unstarted' }];
    }),
    onOpenGraph: () => {
      if (buildId) openGraph(buildId);
      else showGraph();
    },
    onOpenBlock: openBlockById,
  };

  const proposalVersionId = workspace.project?.pending_plan.plan?.knowledge_path?.version_id;
  useEffect(() => {
    if (sourcesVisible) void client.invalidateQueries({ queryKey: queryKeys.workbench.sources(projectId) }, { cancelRefetch: false });
  }, [client, projectId, sourcesVisible, versionId, proposalVersionId]);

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
    void client.invalidateQueries({ queryKey: learningKey(userId, projectId) });
    void client.invalidateQueries({ queryKey: ['learning-knowledge-version', userId, projectId] });
    void client.invalidateQueries({ queryKey: ['knowledge-block-resources', userId] });
    void client.invalidateQueries({ queryKey: ['knowledge-atom-micro-lesson', userId] });
  }, [alignedSources, client, projectId, userId]);
  const selected = selectedReadySources(query.data?.sources ?? []);
  const [anchor, setAnchor] = useState<SourceAnchor | null>(null);
  const openSources = () => {
    setAnchor(null);
    openSidebar('project-sources');
  };
  const onSelect = useCallback((target: SourceAnchor) => {
    setAnchor(target);
    openSidebar('project-sources');
  }, [openSidebar]);
  const citationContext = useMemo(() => ({
    onSelect, conversationId: chat.conversationId, projectSources: query.data?.sources,
  }), [onSelect, chat.conversationId, query.data?.sources]);
  const getSources = useCallback(() => client.getQueryData<ProjectSourceList>(queryKeys.workbench.sources(projectId)), [client, projectId]);
  const getExtraPayload = useCallback(() => ({
    workbench_source_ids: selectedReadySources(getSources()?.sources ?? []).map(source => source.id),
    ...getLearningPayload(),
  }), [getSources, getLearningPayload]);
  const beforeSend = useCallback(async () => {
    if (legacyBlockId !== undefined) throw new Error(t('正在打开知识块对话…'));
    if (!getSources()) throw new Error(t('请先加载项目资料，再发送消息。'));
  }, [getSources, legacyBlockId]);
  const renderIntake = () => {
    if (!project) return null;
    if (!query.data) return query.isError
      ? <div className="grid justify-items-start gap-2" role="alert">
        <p>{t('项目资料暂时无法读取。')}</p>
        <Button variant="outline" onClick={() => void query.refetch()}>{t('重试')}</Button>
      </div>
      : <p role="status">{t('正在读取项目资料…')}</p>;
    return <ProjectKnowledgeIntake key={intake?.initialBuild?.id} embedded
      initialBuild={intake?.initialBuild} trackedBuildId={trackedBuildId}
      project={project} motherTrees={motherTrees} selected={selected} onStartBuild={startBuild} onRebuild={openIntake}
      onOpenSources={() => setIntakeSources(true)} />;
  };
  const buildCanvas = projectViewMode === 'graph' && project && buildId
    ? <ProjectKnowledgeGraph key={`${buildId}:${versionId}`} buildId={buildId} project={project} mode="workbench"
      onProposal={() => { workspace.show('proposal'); workspace.openLearning(); }}
      onOpenGeneralChat={openGeneralChat} onOpenBlockChat={(_id, block) => void enterBlockChat(block)} />
    : undefined;
  const projectCanvas = projectViewMode === 'graph' ? (buildCanvas ?? (graphLookupError
    ? <div className="flex flex-1 flex-col items-center justify-center gap-3 p-4" role="alert">
      <p>{t('项目暂时无法打开，请重试。')}</p>
      <Button variant="outline" onClick={() => { void workspace.query.refetch(); void motherTrees.list.refetch(); }}>{t('重试')}</Button>
    </div> : graphLookupPending ?
      <p className="p-4" role="status">{t('正在读取项目信息…')}</p> : undefined)) : undefined;
  const pathWorkspace = projectViewMode === 'graph' ? { ...workspace, ask: (...args: Parameters<typeof workspace.ask>) => {
    showChat();
    workspace.ask(...args);
  }, prefill: (text: string) => {
    showChat();
    workspace.prefill(text);
  } } : workspace;
  return <WorkbenchCitationContext.Provider value={citationContext}>
    {workspace.sidebar.host && createPortal(
      <LearningPathCanvas workspace={pathWorkspace} messages={chat.messages} conversationId={chat.conversationId}
        onOpenKnowledgeGraph={openGraph} onOpenKnowledgeIntake={() => openIntake()}
        onOpenBlock={openBlockById} onOpenSources={openSources} />, workspace.sidebar.host,
    )}
    {sidebar.host && createPortal(<>
      <section id="sidebar-panel-project-sources" aria-labelledby="sidebar-tab-project-sources" role="tabpanel" className="um-right-panel-content um-wb-sidebar" hidden={sidebar.view !== 'project-sources'}>
        <WorkbenchSourcesPane projectId={projectId} query={query} activeAnchor={anchor}
          onSelect={onSelect} onBack={() => setAnchor(null)}
          conversationId={chat.conversationId} />
      </section>
      <section id="sidebar-panel-studio" aria-labelledby="sidebar-toolbox-trigger" role="region" className="um-right-panel-content um-wb-sidebar" hidden={!toolboxVisible}>
        <WorkbenchStudioPane key={projectId} projectId={projectId} sources={query.data?.sources ?? []} selected={selected} motherTrees={motherTrees}
          toolboxOpenRequest={sidebar.toolboxOpenRequest} onOpenGraph={openGraph} onOpenIntake={openIntake}
          onAskXiaoYu={(prompt: string) => {
            sidebar.close();
            showChat();
            workspace.ask(prompt);
          }} />
      </section>
    </>, sidebar.host)}
    <XiaoYuConversation getExtraPayload={getExtraPayload} beforeSend={beforeSend}
      selectView={selectView} openProjectGraph={openProjectGraph} projectNavigation={projectNavigation}
      onSelectProjectSession={session => {
        const id = session.projectId === projectId ? matches.bySession.get(session.id) : undefined;
        const block = id === undefined ? undefined : adapted?.blockById.get(id);
        if (block) void enterBlockChat(block);
        else ++pendingBlockEntry.current;
        return !!block;
      }}
      toolbarAction={{ icon: BookOpen, label: t('学习路径'), tooltip: t('在右侧查看学习路径'), onClick: workspace.openLearning }}
      workbench={{
        canSend: !!query.data && legacyBlockId === undefined,
        canvas: projectCanvas,
        chatHeader: <>
          {buildNotice && <div className="um-wb-graph-notice"><p role="status">{t(buildNotice.status === 'COMPLETED'
            ? '知识图谱已就绪' : buildNotice.status === 'RUNNING' ? BUILD_STAGE_LABELS.get(buildNotice.current_stage) ?? '正在构建知识图谱…'
              : buildNotice.status === 'PENDING' ? '等待构建' : '构建未完成')}</p>
            <button type="button" className="um-wb-text-action" onClick={() => {
              if (buildNotice.status === 'COMPLETED') openGraph(buildNotice.id);
              else openIntake();
            }}>{t(buildNotice.status === 'COMPLETED' ? '打开图谱' : '查看进度')}</button>
          </div>}
          {activeBlock && tree && project
          ? <ProjectBlockChatHeader key={`${tree.id}:${activeBlock.id}`} tree={tree} block={activeBlock} project={project}
            progress={blockProgress} learningActivity={blockActivity(activeBlock.id)} hasMessages={chat.messages.length > 0}
            connectBlockChat={() => connectBlockChat(activeBlock)} onBack={showGraph}
            onStudyStep={atomId => openBlockStudy(atomId, 'overview')} />
          : null}
        </>,
        renderEmpty: (onSend, canSend, projectPicker) => {
          if (learningBlock && tree && project) return <ProjectBlockOnboarding key={`${tree.id}:${learningBlock.id}`}
            tree={tree} block={learningBlock} progress={blockProgress} onOpenStudy={openBlockStudy} onOpenSources={openSources}
            canSend={canSend} onSend={onSend} />;
          if (selected.length > 0 && !hasGeneralConversation && query.data) return <WorkbenchOverviewBanner
            projectId={projectId} totalCount={query.data.total_count} selected={selected} canSend={canSend} onSend={onSend} />;
          const [before, after] = t('我们想在{0}中做点什么？').split('{0}');
          return <section className="um-wb-project-start">
            <h2>{before}{projectPicker(project?.name)}{after}</h2>
          </section>;
        },
      }} />
    <Dialog open={intakeOpen} onOpenChange={open => {
      if (open) return;
      setIntake(undefined);
      setIntakeSources(false);
      setIntakeAnchor(null);
      if (firstIntake) showChat();
    }}>
      <DialogContent className="um-native-agent um-project-intake-dialog" onOpenAutoFocus={event => {
        event.preventDefault();
        intakeHeading.current?.focus();
      }}>
        <header className="um-project-intake-heading">
          {intakeSources && <button type="button" className="um-wb-text-action" onClick={() => setIntakeSources(false)}>
            {t('返回构建设置')}
          </button>}
          <DialogTitle ref={intakeHeading} tabIndex={-1} className="outline-none">{t(intakeSources ? '构建资料' : '构建知识图谱')}</DialogTitle>
          {intakeSources
            ? <DialogDescription className="sr-only">{t('添加资料')}</DialogDescription>
            : <DialogDescription className="um-project-intake-subject"><span className="sr-only">{t('学习主题')} </span>{intake?.initialBuild?.subject ?? project?.name}</DialogDescription>}
        </header>
        <div className="um-project-intake-scroll">
          <div hidden={intakeSources}>{renderIntake()}</div>
          {intakeSources && <WorkbenchSourcesPane projectId={projectId} query={query} activeAnchor={intakeAnchor}
            onSelect={setIntakeAnchor} onBack={() => setIntakeAnchor(null)} conversationId={chat.conversationId} />}
        </div>
      </DialogContent>
    </Dialog>
    {blockStudy && learningBlock && activeBlock && tree && project && <BlockStudyDialog tree={tree} block={learningBlock}
      project={project} inProjectWorkspace enableMicroLessons initialAtomId={blockStudy.atomId} initialTab={blockStudy.tab}
      learningActivity={blockActivity(activeBlock.id)} connectBlockChat={() => connectBlockChat(activeBlock)}
      onClose={() => {
        setBlockStudy(undefined);
        requestAnimationFrame(() => blockStudy.trigger?.focus());
      }} onChanged={() => {
        workspace.refresh();
        void client.invalidateQueries({ queryKey: queryKeys.knowledgeBuilder.detail(tree.id) });
        void client.invalidateQueries({ queryKey: ['knowledge-tree-public-assets', userId, tree.id] });
      }} />}
  </WorkbenchCitationContext.Provider>;
}

function XiaoYuConversation({ selectView, openProjectGraph, onSelectProjectSession, projectNavigation, ...props }: ProjectNavigationActions &
  Pick<AgentChatLayoutProps, 'getExtraPayload' | 'toolbarAction' | 'beforeSend' | 'workbench' | 'landingShortcuts'> & {
    projectNavigation?: ProjectSidebarNavigation;
    onSelectProjectSession?: (session: ConversationSession) => boolean;
  }) {
  const { chat, openProject } = useXiaoYuChat();
  const isMobile = useIsMobile();
  const personal = isPersonalWorkspace();
  const openProjectChat = (id: number) => {
    selectView(id, 'chat');
    if (id !== chat.projectId) void openProject(id);
  };
  return <AgentChatLayout
    {...props} composerId={learningComposerId}
    appearance="native" layout="inline" enableNoteMentions inputTourClass="xiaoyu-input"
    sidebar={props => <NativeSessionSidebar initialInstructions={chat.input} claimMenuRequest={props.claimMenuRequest}
      sessions={props.sessions} activeSessionId={props.activeSessionId} thinkingIds={props.thinkingIds} unreadIds={props.unreadIds}
      onSelect={props.onLoadSession} onUpdate={props.onUpdateSession} onDelete={props.onDeleteSession}
      onNew={props.onNewConversation} botDisplayName={props.botDisplayName}
      projectControls={personal ? { ...props.projectControls, open: openProjectChat } : props.projectControls}
      projectNavigation={projectNavigation} onOpenProjectGraph={personal ? openProjectGraph : undefined}
      onNewInProject={id => { selectView(id, 'chat'); props.onNewInProject(id); }} />}
    skills={SKILLS.map(skill => ({ ...skill, label: t(skill.label), prompt: t(skill.prompt) }))} typewriterWords={[t('让小宇分析薄弱知识点'), t('让小宇安排今天的复习'), t('让小宇推荐适合的课程'), t('让小宇看看复习进度')]}
    chatPlaceholder={isMobile ? t('问问小宇') : t('和小宇对话，@ 引用笔记…')}
    landingPlaceholder={personal && chat.projectId === null ? t('说说你想学什么，或直接贴一道题') : undefined}
    landingTitle={t('小宇')} landingDescription="" botDisplayName={t('小宇')}
    onDeleteSession={() => {}}
    onOpenProject={personal ? openProjectChat : undefined}
    onLoadSession={(session, handler) => {
      if (onSelectProjectSession?.(session)) return;
      if (session.projectId) selectView(session.projectId, 'chat');
      handler(session);
    }}
  />;
}

export default XiaoYu;
