import { useCallback, useContext, useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { useQuery } from '@tanstack/react-query';
import { ArrowLeft, ArrowRight, BookOpen, CaretDown, Check, Clock, NotePencil, Paperclip, PushPin, TreeStructure } from '@phosphor-icons/react';
import { Link } from 'react-router-dom';
import { t, useLocale } from '@/i18n';
import type { Message } from '@/hooks/useAgentConversation';
import api from '@/lib/api';
import { uniqueBlockSourceAlignments } from '@/lib/blockStudyResources';
import { getBlockResources, getKnowledgeBuildDetail } from '@/lib/knowledgeBuilderApi';
import { adaptKnowledgeTree, deriveBlockStates } from '@/lib/knowledgeBuilderLayout';
import { isInterestLearning } from '@/lib/learningPolicy';
import { MOTION_SPRING, prefersReducedMotion } from '@/lib/motion';
import { getProjectGraphState } from '@/lib/projectKnowledgeGraph';
import { queryKeys } from '@/lib/queryKeys';
import { playableLearningTask, type LearningBuilderAtom, type LearningKnowledgeNode, type LearningKnowledgeVersion, type LearningResource, type LearningPlan, type LearningStage, type LearningTask, type ProjectLearning } from '@/lib/projectLearning';
import type { PracticeResult } from '@/pages/xiaoyu/visuals/PracticeQuizCard';
import { useAuthStore } from '@/store/useAuthStore';
import type { DshCard } from './DshToolCard';
import { projectCoursePath } from './course/projectCourseLinks';
import { LearningKnowledgeView } from './LearningKnowledgeView';
import { LearningMemorySources } from './LearningMemorySources';
import { LearningStageAtoms } from './LearningStageAtoms';
import { LearningTaskDetail } from './LearningTaskDetail';
import type { LearningWorkspace } from './LearningWorkspace';
import { MarkdownContent } from './MarkdownContent';
import { WorkbenchSidebarContext } from './WorkspaceContext';
import { Switch } from './ui/switch';
import { WorkbenchCitationContext } from './workbench/workbenchCitations';
import '@/styles/learning-workspace.css';
import '@/styles/learning-path-canvas.css';

type StageState = 'passed' | 'current' | 'remediate' | 'upcoming';
type CourseLink = { href: string; title: string; stageId?: string };

const stageLabels = { passed: '训练达标', current: '当前阶段', remediate: '待巩固', upcoming: '待学习' };
const taskLabels = { ready: '待作答', processing: '批改中', completed: '已批改', partial: '批改未全部完成', failed: '批改待重试', unavailable: '内容不可用' };
const taskActions = { processing: '查看批改进度', partial: '查看批改情况', failed: '查看批改情况' } as const;
const knowledgeLabels = { supported: '已有支持观察', review: '待复习', recheck: '待换题检验', unassessed: '待检查' };

const stageKey = (projectId: number, id: string, isProposal: boolean, knowledgeVersion?: number) =>
  `${projectId}:${knowledgeVersion ?? ''}:${isProposal}:${id}`;

function conversationCourses(messages: Message[], project: ProjectLearning, conversationId: string, tasks: LearningTask[]) {
  const stages = project.plan.stages || [];
  const links = new Map<string, CourseLink>();
  let stageId: string | undefined;
  const add = (url: string, title: string) => {
    const href = projectCoursePath(url, project.project_id, conversationId);
    if (!href || !/^\/course\/\d+/.test(href)) return;
    if (!links.has(href) || (!links.get(href)?.stageId && stageId)) links.set(href, { href, title, stageId });
  };
  for (const message of messages) {
    if (message.role === 'user') {
      const activity = message.metadata?.learning_activity as { stage_id?: string; kind?: string; content?: { id: string }; task_id?: string; task?: { stage_id: string } } | undefined;
      const selected = activity?.stage_id || (activity?.kind === 'stage' ? activity.content?.id : undefined)
        || activity?.task?.stage_id || tasks.find(task => activity?.task_id === task.id)?.stage_id;
      stageId = stages.find(stage => stage.id === selected)?.id;
      continue;
    }
    if (message.visible === false) continue;
    const toolCards = (message.metadata?.dsh_cards as DshCard[] | undefined) || [];
    const step = message.toolStep?.status === 'succeeded' ? message.toolStep : undefined;
    const visuals = step?.visuals?.length ? step.visuals : step?.visual ? [step.visual] : [];
    for (const card of [...toolCards, ...visuals.map(visual => ({ ...visual, tool: step?.name }) as DshCard)]) {
      if (card.type !== 'data_card' || (card.tool !== 'search_courses' && card.tool !== 'search_asr' && !['相关课程', '课程讲稿来源'].includes(String(card.payload.title)))) continue;
      const items = card.payload.items as { label?: string; action_link?: string }[] | undefined;
      for (const item of items || []) if (item.action_link) add(item.action_link, item.label || t('课程片段'));
    }
    for (const match of message.content.matchAll(/\[([^\]]+)\]\(((?:https?:\/\/[^/\s)]+)?\/course\/\d+\/?(?:[?#][^\s)]*)?)\)/g)) add(match[2], match[1]);
  }
  return [...links.values()];
}

function hasSubmittedAnswer(task: LearningTask) {
  return !!task.exam_id || task.status === 'completed';
}

function TaskRow({ task, openTask }: { task: LearningTask; openTask: (id: string) => void }) {
  const status = task.status === 'completed' && task.purpose === 'diagnostic' ? '摸底已完成' : taskLabels[task.status];
  return <button type="button" className="um-path-task" onClick={() => openTask(task.id)}>
    <span>{task.title}<small>{task.is_current === false && `${t('旧安排')} · `}{t(status)}{task.status === 'completed' && task.summary?.max_score ? ` · ${task.summary.total_score}/${task.summary.max_score}` : ''}</small></span><ArrowRight size={15} />
  </button>;
}

function CourseLinks({ links }: { links: CourseLink[] }) {
  return <ul className="um-path-links">{links.map(link => <li key={link.href}>
    <Link to={link.href}><BookOpen size={15} /><span>{link.title}</span><ArrowRight size={14} /></Link>
  </li>)}</ul>;
}

function Materials({ resources }: { resources: LearningResource[] }) {
  return resources.map(resource => <details key={resource.id}>
    <summary>{resource.title}</summary><MarkdownContent content={resource.excerpt} />
    {/^https?:\/\//i.test(resource.url) && <a href={resource.url} target="_blank" rel="noreferrer">{t('打开原文')}</a>}
  </details>);
}

function stageSourceAnchors(nodes: LearningKnowledgeNode[]) {
  const anchors = nodes.flatMap(node => node.project_source_anchors ?? []);
  return new Map(anchors.map(anchor => [`${anchor.source_id}:${anchor.chunk_id}`, anchor] as const));
}

function TaskReview({ task, diagnostics, openTask }: { task: LearningTask; diagnostics?: boolean; openTask: (id: string) => void }) {
  const examId = task.exam_id!;
  const result = useQuery({
    queryKey: queryKeys.exams.detail(examId),
    queryFn: ({ signal }) => api.get<PracticeResult>(`/quizzes/exams/${examId}/`, { signal }).then(response => response.data),
    staleTime: 5000,
  });
  const rows = result.data?.results.filter(item => item.status === 'graded' && (diagnostics || item.score < item.max_score)) || [];
  if (!diagnostics && result.isSuccess && !rows.length && !task.source_task_id) return null;
  return <article className="um-path-review">
    <TaskRow task={task} openTask={openTask} />
    {diagnostics && result.data && task.summary?.label_source === 'objective_answer_key' && <p>{t('正确率')} {Math.round(100 * result.data.correct_count / Math.max(1, result.data.total_questions))}%</p>}
    {task.source_task_id && <button className="um-learning-text-button" onClick={() => openTask(task.source_task_id!)}>{t('回看补救前的作答')}</button>}
    {result.isPending && <small role="status">{t('正在读取逐题反馈…')}</small>}
    {result.isError && <button type="button" className="um-learning-text-button" onClick={() => void result.refetch()}>{t('重试读取反馈')}</button>}
    {rows.map(item => <div key={item.position}>
      <strong>{t('第 {0} 题', { 0: item.position })} · {item.score}/{item.max_score}</strong>
      <MarkdownContent content={item.feedback || item.analysis || (item.is_correct ? t('该题已通过') : t('可打开任务查看原作答与解析'))} />
    </div>)}
  </article>;
}

function atomPracticePrompt(stage: string, step: string, atom: LearningBuilderAtom) {
  return t('请带我练习这个知识点。先用一个简短例子说明，再提一道题，等我回答后给反馈。\n【阶段】{0}\n【步骤】{1}\n【知识点】{2}\n【掌握目标】{3}', {
    0: stage, 1: step, 2: atom.title, 3: atom.outcome,
  });
}

function BlockLearningPath({ buildId, blockId, project, visible, onOpenKnowledgeGraph, onOpenBlock, onOpenSources }: {
  buildId: string; blockId: number; project: ProjectLearning; visible: boolean;
  onOpenKnowledgeGraph?: (buildId: string) => void;
  onOpenBlock?: (blockId: number) => void;
  onOpenSources?: () => void;
}) {
  const userId = useAuthStore(state => state.user?.id);
  const citations = useContext(WorkbenchCitationContext);
  const sidebar = useContext(WorkbenchSidebarContext);
  const treeQuery = useQuery({
    queryKey: queryKeys.knowledgeBuilder.detail(buildId),
    queryFn: ({ signal }) => getKnowledgeBuildDetail(buildId, signal),
    enabled: visible,
  });
  const resources = useQuery({
    queryKey: ['knowledge-block-resources', userId, buildId, blockId],
    queryFn: () => getBlockResources(buildId, blockId, undefined, { includeCandidates: false }),
    enabled: visible,
  });
  const tree = treeQuery.data;
  const interest = isInterestLearning(tree);
  const adapted = useMemo(() => tree && adaptKnowledgeTree(tree), [tree]);
  const knowledge = project.knowledge?.builder?.build_id === buildId ? project.knowledge : undefined;
  const stages = project.plan.stages;
  const progress = useMemo(() => {
    if (!adapted) return undefined;
    const { blockProgress } = getProjectGraphState(knowledge, stages);
    return deriveBlockStates(adapted.blocks, adapted.edges, blockProgress, project.stage_progress, interest);
  }, [adapted, knowledge, stages, project.stage_progress, interest]);
  if (!adapted || !progress) return treeQuery.isError ? <p role="alert">{t('知识块暂时无法读取。')}{' '}
    <button type="button" className="um-agent-button" onClick={() => void treeQuery.refetch()}>{t('重试')}</button>
  </p> : <p role="status">{t('正在读取知识块…')}</p>;
  if (!adapted.blockById.has(blockId)) return <p role="alert">{t('这个知识块在当前图谱中已不可用。')}</p>;

  const totalBlocks = adapted.blocks.length;
  const completedBlocks = [...progress.values()].filter(state => state.status === 'completed').length;
  const progressLabel = t('项目全局学习路径 ({0}/{1} 块)', { 0: completedBlocks, 1: totalBlocks });
  const alignments = uniqueBlockSourceAlignments(resources.data?.source_alignments ?? []);
  return <>
    <header className="um-path-overview um-path-directory-heading">
      <h2>{progressLabel}</h2>
      <div className="um-path-progress"><progress value={completedBlocks} max={totalBlocks} aria-label={progressLabel} /></div>
      {onOpenKnowledgeGraph && <button type="button" className="um-agent-button" onClick={() => onOpenKnowledgeGraph(buildId)}>
        <TreeStructure size={16} aria-hidden="true" />{t('查看知识图谱')}
      </button>}
    </header>
    <ol className="um-path-directory">
      {adapted.blocks.map((block, index) => {
        const current = block.id === blockId;
        const state = progress.get(block.id)!;
        const label = current ? t('当前学习中 · Step {0}/{1}', { 0: state.completedSteps, 1: state.totalSteps })
          : state.status === 'completed' ? t('已完成') : t('待学 · {0} 步', { 0: state.totalSteps });
        const content = <>
          <span className="um-path-directory-number" aria-hidden="true">{index + 1}</span>
          <span className="um-path-directory-label"><strong>{block.code} · {block.shortTitle}</strong><small>{label}</small></span>
        </>;
        return <li key={block.id}>
          {current ? <div className="um-path-directory-row" aria-current="step">{content}</div>
            : <button type="button" className="um-path-directory-row" disabled={!onOpenBlock}
              onClick={() => onOpenBlock?.(block.id)}>{content}<ArrowRight size={14} aria-hidden="true" /></button>}
        </li>;
      })}
    </ol>
    {alignments.length > 0 ? <details className="um-path-block um-path-directory-sources">
      <summary><PushPin size={16} aria-hidden="true" />{t('本块已对齐的资料切片')}<CaretDown size={14} aria-hidden="true" /></summary>
      {alignments.map(item => {
        const chunkId = item.source_chunk_id;
        const excerpt = item.full_excerpt || item.excerpt_quote;
        return <details key={item.id}>
          <summary>{item.source_title}{item.locator && ` · ${item.locator}`}</summary>
          {excerpt && <MarkdownContent content={excerpt} />}
          {chunkId && citations?.projectSources?.some(source => source.id === item.project_source_id) &&
            <button type="button" className="um-learning-text-button" onClick={() => citations.onSelect({
              sourceId: item.project_source_id, chunkId,
            })}>{t('打开原文')}</button>}
        </details>;
      })}
    </details> : resources.isSuccess && <button type="button" className="um-path-block um-path-directory-bind"
      onClick={onOpenSources ?? (() => sidebar.open('project-sources'))}>
      <Paperclip size={16} aria-hidden="true" />{t('本块暂未绑定专属资料 · 点击上传或对齐资料源')}
    </button>}
    {resources.isPending && <p className="um-path-muted" role="status">{t('正在读取本块资料切片…')}</p>}
    {resources.isError && <p role="alert">{t('教材切片暂时无法读取。')}{' '}
      <button type="button" className="um-agent-button" onClick={() => void resources.refetch()}>{t('重试')}</button>
    </p>}
  </>;
}

const taskAction = (task: LearningTask, readyLabel: string) =>
  t(task.status === 'processing' || task.status === 'partial' || task.status === 'failed' ? taskActions[task.status] : readyLabel);

function learningActions(workspace: LearningWorkspace, project: ProjectLearning) {
  const { tasks, ask, act, openTask, nextStage } = workspace;
  const activeTasks = tasks.filter(task => task.is_current !== false);
  const diagnostics = tasks.filter(task => task.purpose === 'diagnostic' && (task.is_current !== false || task.exam_id));
  const latestDiagnostic = [...diagnostics].reverse().find(task => task.is_current !== false && task.status === 'completed' && task.summary?.max_score);
  const pendingDiagnostic = [...diagnostics].reverse().find(playableLearningTask);
  const generatePath = (task: LearningTask) => ask(t('根据我的摸底结果制定学习路径吧'), { task_id: task.id });
  const guidance = project.teaching_guidance;
  const nextFailure = project.status === 'active' && guidance?.status === 'remediate' && guidance.stage_id === nextStage?.id
    ? activeTasks.find(task => task.stage_id === guidance.stage_id && task.status === 'completed'
      && task.id === (guidance.basis_task_id || guidance.task_id)) : undefined;
  const nextTask = activeTasks.find(task => task.id === guidance?.task_id && task.stage_id === nextStage?.id && playableLearningTask(task));
  const needsCheck = guidance?.status === 'recheck' || guidance?.status === 'remediate';
  const nextTaskIsRemedial = nextTask && (nextFailure || nextTask.purpose === 'recheck' || nextTask.source_task_id);
  const resume = workspace.mobile && guidance?.status === 'continue';
  const startStage = (stage: LearningStage) =>
    ask(t(resume ? '接着上次的进度，继续学「{0}」' : '帮我开始「{0}」这一阶段的学习',
      { 0: stage.title }), { stage_id: stage.id });
  const acceptAndStart = async () => {
    const accepted = await act('accept');
    if (!accepted || accepted.status !== 'active') return;
    const guidance = accepted.teaching_guidance;
    const stage = accepted.plan.stages?.find(item => item.id === (guidance?.stage_id || accepted.current_stage));
    if (!stage || guidance?.review_stage_ids?.includes(stage.id)) return;
    if (guidance?.task_id && guidance.task_id !== guidance.basis_task_id) openTask(guidance.task_id);
    else startStage(stage);
  };
  const requestRemedialTask = (stage: LearningStage, failedTask: LearningTask) => ask(
    t('帮我复盘「{0}」刚做错的题，并出一道新的补救题再测一次', { 0: stage.title }),
    { task_id: failedTask.id, stage_id: stage.id });
  const continueStage = async () => {
    if (!nextStage) return;
    if (nextTask) {
      if (project.current_stage !== nextTask.stage_id && !(await act('focus', { task_id: nextTask.id }))) return;
      openTask(nextTask.id);
    } else if (nextFailure) {
      requestRemedialTask(nextStage, nextFailure);
    } else if (needsCheck) {
      ask(t('请根据上次作答，换一道题让我独立复测。'), { stage_id: nextStage.id, task_id: guidance?.basis_task_id });
    } else {
      startStage(nextStage);
    }
  };
  const stageLabel = nextTask ? taskAction(nextTask, nextTaskIsRemedial ? '打开巩固练习' : '打开当前练习')
    : t(nextFailure ? '复盘并换题再测' : needsCheck ? '换题独立复测'
      : resume ? '继续学习' : '开始本阶段学习');
  const canContinue = !!nextStage && project.status === 'active' && (!guidance?.task_id || !!nextTask || !!nextFailure);
  return { activeTasks, pendingDiagnostic, latestDiagnostic, generatePath, nextFailure, nextTask, requestRemedialTask, canContinue,
    continueStage, stageLabel, acceptAndStart };
}

export function MobileLearningAction({ workspace }: { workspace: LearningWorkspace }) {
  const { project, openingProject, busy, nextStage, taskQuery, show, openLearning, openTask } = workspace;
  if (!project?.planning_enabled || openingProject || workspace.sidebar.visible) return null;
  const pending = project.pending_plan.plan;
  const stages = project.plan.stages;
  const { acceptAndStart, continueStage, nextTask, canContinue, stageLabel, pendingDiagnostic, latestDiagnostic, generatePath } =
    learningActions(workspace, project);
  const viewPath = () => { show(pending ? 'proposal' : 'path'); openLearning(); };
  const action = (label: string, run: () => void, title?: string) => (
    <div className="um-mobile-topics scrollbar-none" role="group" aria-label={t('学习快捷入口')}>
      <button type="button" disabled={busy} onClick={run} className="min-w-0 !shrink">
        <ArrowRight size={16} className="shrink-0" />{label}{title && <span className="truncate">{title}</span>}
      </button>
      {run !== viewPath && <button type="button" onClick={viewPath}>{t('查看路径')}</button>}
    </div>
  );
  if (pending) return stages?.length ? action(t('查看待确认路径'), viewPath)
    : action(t('确认并开始'), acceptAndStart, pending.stages[0]?.title);
  if (taskQuery.isError || (project.status !== 'active' && project.status !== 'preparing')) return null;
  if (!stages?.length) {
    if (pendingDiagnostic) return action(taskAction(pendingDiagnostic, '打开摸底小测'), () => openTask(pendingDiagnostic.id));
    return latestDiagnostic ? action(t('生成学习路径'), () => generatePath(latestDiagnostic)) : null;
  }
  if (!canContinue || !nextStage) return null;
  const label = nextTask?.status === 'ready' ? t('去作答')
    : !nextTask && project.teaching_guidance?.status === 'start' ? t('开始学习') : stageLabel;
  return action(label, continueStage, nextTask?.title || nextStage.title);
}

export function LearningPathCanvas({ workspace, messages, conversationId, onOpenKnowledgeGraph, onOpenKnowledgeIntake, onOpenBlock,
  onOpenSources, studyButton, mobileLessonTitle, onOpenChapters, growthStatus }: {
  workspace: LearningWorkspace; messages: Message[]; conversationId: string;
  onOpenKnowledgeGraph?: (buildId: string) => void;
  onOpenKnowledgeIntake?: () => void;
  onOpenBlock?: (blockId: number) => void;
  onOpenSources?: () => void;
  studyButton?: ReactNode;
  mobileLessonTitle?: string;
  onOpenChapters?: () => void;
  growthStatus?: ReactNode;
}) {
  const locale = useLocale();
  const mobile = workspace.mobile;
  const userId = useAuthStore(state => state.user?.id);
  const workbenchCitations = useContext(WorkbenchCitationContext);
  const { project, query, taskQuery, tasks, openingProject, busy, view, show, sidebar,
    completedStages, nextStage, allDone, act, ask, locateStage, openTask, backFromTask, prefill, refresh, setupSample } = workspace;
  const history = useQuery({
    queryKey: ['learning-history', userId, project?.project_id, project?.revision],
    enabled: !!project && view.kind === 'report' && sidebar.visible,
    queryFn: ({ signal }) => api.get<{ id: number; created_at: string; plan?: LearningPlan; reflection?: string; goal?: string; outcome?: string;
      excluded: boolean; summary?: { stages: { title: string; score: number | null; max_score: number | null }[] } }[]>(
      '/ai/projects/' + project!.project_id + '/learning/?history=plans', { signal }).then(response => response.data),
  });
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  const [hoveredStageKey, setHoveredStageKey] = useState<string | null>(null);
  const [highlightedStageKey, setHighlightedStageKey] = useState<string | null>(null);
  const [appliedStage, setAppliedStage] = useState<{ id: string }>();
  const [selection, setSelection] = useState<{ projectId: number; versionId: number; nodeId: string }>();
  const [fallbackNow] = useState(() => Date.now());
  const scroll = useRef<HTMLDivElement>(null);
  const returnScroll = useRef(0);
  const stagesWrapRef = useRef<HTMLDivElement>(null);
  const stageBgRef = useRef<HTMLDivElement>(null);
  const stageStopRefs = useRef<Map<string, HTMLLIElement>>(new Map());
  const stageRafRef = useRef<number | null>(null);
  const stageBgMountedRef = useRef(false);
  const blockLocation = view.kind === 'block' ? view.block : undefined;
  const stageLocation = view.kind === 'path' ? view.stage : undefined;
  const locatedStageId = stageLocation && appliedStage !== stageLocation ? stageLocation.id : undefined;
  const taskId = view.kind === 'task' ? view.id : undefined;
  const pending = project?.pending_plan.plan;
  const proposal = view.kind === 'proposal' && !!pending;
  const versionId = project?.knowledge?.version_id;
  const proposalVersionId = proposal ? pending.knowledge_path?.version_id : undefined;
  const proposalVersion = useQuery({
    queryKey: ['learning-knowledge-version', userId, project?.project_id, String(proposalVersionId ?? '')],
    enabled: sidebar.visible && !!proposalVersionId && proposalVersionId !== versionId,
    queryFn: ({ signal }) => api.get<LearningKnowledgeVersion>(
      `/ai/projects/${project?.project_id}/learning/knowledge/`, { params: { version_id: proposalVersionId }, signal },
    ).then(response => response.data),
  });
  const visibleKnowledge = proposal && proposalVersionId !== versionId ? proposalVersion.data : project?.knowledge;
  const visibleVersionId = proposal ? proposalVersionId : versionId;
  const buildId = visibleKnowledge?.builder?.build_id;
  const needsLegacyDetails = sidebar.visible && (view.kind === 'path' || proposal) && visibleKnowledge?.nodes.some(node =>
    node.builder_atoms?.some(atom => atom.block_id == null));
  const buildDetail = useQuery({
    queryKey: queryKeys.knowledgeBuilder.detail(buildId ?? ''),
    queryFn: ({ signal }) => getKnowledgeBuildDetail(buildId!, signal),
    enabled: !!buildId && !!needsLegacyDetails,
  });
  const tree = buildDetail.data;
  useEffect(() => {
    if (scroll.current) scroll.current.scrollTop = view.kind === 'path' ? returnScroll.current : 0;
    if (view.kind !== 'task') returnScroll.current = 0;
  }, [view.kind, taskId, blockLocation]);
  useEffect(() => {
    if (!project || !sidebar.visible || openingProject || !locatedStageId) return;
    const details = [...(scroll.current?.querySelectorAll<HTMLElement>('[data-stage-id]') ?? [])]
      .find(element => element.dataset.stageId === locatedStageId)?.querySelector('summary');
    if (!details) return;
    details.scrollIntoView?.({ block: 'nearest' });
    setAppliedStage(stageLocation);
    const key = stageKey(project.project_id, locatedStageId, false, versionId);
    setExpanded(previous => ({ ...previous, [key]: true }));
  }, [locatedStageId, openingProject, project, sidebar.visible, stageLocation, versionId]);
  const openPathTask = (id: string) => {
    returnScroll.current = scroll.current?.scrollTop || 0;
    openTask(id);
  };
  const courses = useMemo(() => project && sidebar.visible ? conversationCourses(messages, project, conversationId, tasks) : [],
    [messages, project, conversationId, tasks, sidebar.visible]);

  const stagesForBackdrop = useMemo(
    () => (proposal ? pending?.stages ?? [] : project?.plan.stages ?? []),
    [pending?.stages, project?.plan.stages, proposal],
  );
  const activeStageBackdropKey = useMemo(() => {
    if (!project || !stagesForBackdrop.length) return null;
    const entries = stagesForBackdrop.map((stage, index) => {
      const key = stageKey(project.project_id, stage.id, proposal, visibleVersionId);
      const isCurrent = !proposal && stage.id === nextStage?.id && project.status === 'active';
      const isOpen = stage.id === locatedStageId || (expanded[key] ?? (proposal ? index === 0 : isCurrent));
      return { key, isOpen };
    });
    if (hoveredStageKey && entries.some(item => item.key === hoveredStageKey)) return hoveredStageKey;
    if (highlightedStageKey && entries.some(item => item.key === highlightedStageKey && item.isOpen)) return highlightedStageKey;
    return entries.find(item => item.isOpen)?.key ?? null;
  }, [expanded, highlightedStageKey, hoveredStageKey, locatedStageId, nextStage?.id, project, proposal, stagesForBackdrop, visibleVersionId]);

  const syncStageBackdrop = useCallback((instant: boolean) => {
    const wrap = stagesWrapRef.current;
    const bg = stageBgRef.current;
    if (!wrap || !bg) return;
    const activeRow = activeStageBackdropKey ? stageStopRefs.current.get(activeStageBackdropKey) : null;
    if (!activeRow) {
      bg.style.opacity = '0';
      return;
    }
    const cr = wrap.getBoundingClientRect();
    const tr = activeRow.getBoundingClientRect();
    if (tr.height === 0) return;
    const noAnim = instant || prefersReducedMotion();
    bg.style.opacity = '1';
    bg.style.transition = noAnim
      ? 'none'
      : `transform 300ms ${MOTION_SPRING}, height 120ms linear, opacity 180ms ease`;
    bg.style.height = `${tr.height + 8}px`;
    bg.style.transform = `translateY(${tr.top - cr.top - wrap.clientTop - 4}px)`;
  }, [activeStageBackdropKey]);

  useLayoutEffect(() => {
    if (!stageBgMountedRef.current || prefersReducedMotion()) {
      syncStageBackdrop(true);
      stageBgMountedRef.current = true;
      return;
    }
    if (stageRafRef.current !== null) cancelAnimationFrame(stageRafRef.current);
    const start = performance.now();
    const track = (now: number) => {
      syncStageBackdrop(false);
      if (now - start < 360) {
        stageRafRef.current = requestAnimationFrame(track);
      } else {
        stageRafRef.current = null;
      }
    };
    stageRafRef.current = requestAnimationFrame(track);
    return () => {
      if (stageRafRef.current !== null) {
        cancelAnimationFrame(stageRafRef.current);
        stageRafRef.current = null;
      }
    };
  }, [activeStageBackdropKey, expanded, syncStageBackdrop]);

  useEffect(() => {
    const wrap = stagesWrapRef.current;
    if (!wrap || typeof ResizeObserver === 'undefined') return;
    const ro = new ResizeObserver(() => syncStageBackdrop(true));
    ro.observe(wrap);
    return () => ro.disconnect();
  }, [syncStageBackdrop, view.kind]);

  if (openingProject || (query.fetchStatus === 'fetching' && !project)) return <p className="um-path-loading" role="status">{t('正在打开学习项目…')}</p>;
  if (query.isError && !project) return <p className="um-path-loading" role="alert">{t('学习安排暂时无法读取。')} <button className="um-agent-button" onClick={() => void query.refetch()}>{t('重试')}</button></p>;
  const studyEntry = project && view.kind === 'path' && studyButton;
  const knowledgeEntry = mobile
    ? onOpenChapters && <button className="um-agent-button" onClick={onOpenChapters}>{t('章节列表')}</button>
    : project && <button className="um-agent-button" onClick={() => show('knowledge')}>{t('查看知识关系')}</button>;
  if (!project || (!project.planning_enabled && view.kind !== 'knowledge' && !blockLocation)) return <div className="um-path-empty">
    {mobile && project ? <>
      <h2>{mobileLessonTitle || project.name}</h2>
      {mobileLessonTitle
        ? <button className="um-agent-button um-agent-button-primary" onClick={sidebar.close}>{t('继续学习')}</button>
        : studyEntry}
      {knowledgeEntry}
    </> : <>
      <TreeStructure size={28} /><h2>{t('在项目中制定学习路径')}</h2>
      <p>{project && <>{t('当前项目使用自由对话。')} </>}{t('新建学习项目后，在对话里告诉小宇你想学什么。')}</p>
    </>}
    {project ? <button className="um-agent-button um-agent-button-primary" disabled={busy}
      onClick={async () => { if (await act('enable_planning')) show('path'); }}>{t('在当前项目制定学习路径')}</button>
      : <Link className="um-agent-button um-agent-button-primary" to="/xiaoyu?new=project&planning=1">{t('新建学习项目')}</Link>}
    {!mobile && <>{knowledgeEntry}{studyEntry}</>}
    {project?.memory_connectors &&
      <LearningMemorySources key={`sources:${project.project_id}`} projectId={project.project_id} />
    }
  </div>;

  const node = selection?.projectId === project.project_id && selection.versionId === versionId
    ? selection.nodeId : project.last_viewed_node?.node_id || '';
  const selectNode = (nodeId: string) => {
    if (!versionId) return;
    setSelection({ projectId: project.project_id, versionId, nodeId });
    if (project.memory_connectors) {
      void api.post(`/ai/projects/${project.project_id}/learning/knowledge/`, {
        action: 'remember_view', version_id: versionId, node_id: nodeId,
      }).catch(() => undefined);
    }
  };
  const stages = project.plan.stages || [];
  const visibleStages = proposal ? pending.stages : stages;
  const { activeTasks, pendingDiagnostic, latestDiagnostic, generatePath, nextFailure, nextTask,
    requestRemedialTask, continueStage, canContinue, stageLabel, acceptAndStart } = learningActions(workspace, project);
  const assessed = tasks.filter(task => task.status !== 'unavailable' && task.exam_id && task.summary?.graded_count
    && (task.is_current !== false || (task.purpose === 'diagnostic' && !task.stage_id)));
  const startingTask = !pending && !stages.length ? pendingDiagnostic || latestDiagnostic : undefined;
  const submissions = tasks.filter(hasSubmittedAnswer).reverse();
  const otherSubmissions = submissions.filter(task => task.id !== startingTask?.id && !stages.some(stage => stage.id === task.stage_id));
  const plannedGoal = (proposal ? pending.goal : project.plan.goal) || project.instructions.trim();
  const goal = plannedGoal || project.name;
  const unassignedResources = project.resources.filter(resource => !stages.some(stage => stage.sources.includes(resource.id)));
  const state = (stage: LearningStage): StageState => {
    if (proposal) return 'upcoming';
    if (completedStages.has(stage.id)) return 'passed';
    if (nextFailure?.stage_id === stage.id) return 'remediate';
    if (stage.id === nextStage?.id && project.status === 'active') return 'current';
    return 'upcoming';
  };
  const serverNow = project.server_time ? Date.parse(project.server_time) : Number.NaN;
  const now = Number.isFinite(serverNow) ? serverNow : fallbackNow;
  const nextReview = project.reminders_enabled ? activeTasks.map(task => task.review_due_at).filter((date): date is string => !!date && Date.parse(date) > now).sort((a, b) => Date.parse(a) - Date.parse(b))[0] : undefined;
  const reviewAt = project.status === 'completed' && project.followup_at ? project.followup_at : nextReview;
  const reminder = (report = false) => <label className="um-path-reminder">
    {t(report ? '到期主动提醒' : '主动提醒')}
    <Switch checked={project.reminders_enabled && (!report || project.status !== 'completed' || !!project.followup_at)} disabled={busy}
      onCheckedChange={enabled => void act('reminders', { enabled, ...(report ? { review_at: reviewAt } : {}) })} />
  </label>;
  const progressLabel = t('训练达标 {0} / {1} 个阶段', { 0: completedStages.size, 1: stages.length });
  const task = tasks.find(item => item.id === taskId);
  const loadingTasks = project.planning_enabled && taskQuery.isPending;
  const report = view.kind === 'report';
  const previousPlans = history.data?.flatMap(row => row.plan?.goal ? [{ id: row.id, plan: row.plan }] : []) || [];
  const startOnAccept = mobile && !stages.length;
  const statusLabel = proposal ? '待确认' : project.status === 'completed' ? '已结项'
    : project.status === 'active' ? '学习中' : project.status === 'paused' ? '已暂停' : '准备中';

  return <section className="um-path-canvas" aria-label={t('学习路径画布')}>
    <div className="um-path-scroll" ref={scroll}>
      {growthStatus}
      {blockLocation ? <BlockLearningPath key={`${blockLocation.buildId}:${blockLocation.blockId}`} {...blockLocation} project={project}
        visible={sidebar.visible} onOpenKnowledgeGraph={onOpenKnowledgeGraph} onOpenBlock={onOpenBlock} onOpenSources={onOpenSources} /> : view.kind === 'task' ? <>
        <button className="um-agent-button" onClick={backFromTask}><ArrowLeft size={16} />{t('返回')}</button>
        {task ? <LearningTaskDetail active={sidebar.visible} project={project} task={task} tasks={tasks} refresh={refresh}
          onSelect={openTask} onStudy={ask} needsRepair={task.id === nextFailure?.id} remedialTask={nextTask} /> : loadingTasks ? <p role="status">{t('正在读取任务…')}</p> :
          taskQuery.isError ? <p role="alert">{t('任务暂时无法读取。')} <button onClick={() => void taskQuery.refetch()}>{t('重试')}</button></p> : <p>{t('这项任务已不可用。')}</p>}
        {task?.purpose === 'diagnostic' && task.status === 'completed' && project.status === 'preparing' && !pending &&
          <button className="um-agent-button um-agent-button-primary" onClick={() => generatePath(task)}>{t('生成学习路径')}<ArrowRight size={16} /></button>}
        {mobile && task?.status === 'completed' && task.purpose !== 'diagnostic' && !pending
          && canContinue && task.id !== nextFailure?.id && !loadingTasks && !taskQuery.isError &&
          <button className="um-agent-button um-agent-button-primary" disabled={busy} onClick={() => void continueStage()}>{stageLabel}<ArrowRight size={16} /></button>}
        {allDone && <button className="um-agent-button um-agent-button-primary" onClick={() => show('report')}>{t('查看学习成果报告')}<ArrowRight size={16} /></button>}
      </> : view.kind === 'knowledge' ?
        <LearningKnowledgeView project={project} selected={node} onSelect={selectNode} tasks={tasks} tasksLoading={loadingTasks} onStudy={ask} onTask={openTask}
          onEnablePlanning={() => void act('enable_planning')} onBack={() => show(pending ? 'proposal' : 'path')} onProposal={() => show('proposal')} onLocateStage={locateStage}
          onOpenGraph={onOpenKnowledgeGraph} onOpenIntake={onOpenKnowledgeIntake} />
      : <>
        <header className="um-path-overview">
          <div className="um-path-heading">
            <span className="um-path-pill">{t(statusLabel)}</span>
            {!report && goal !== project.name && <span>{project.name}</span>}
          </div>
          <h2>{report ? t('学习成果报告') : goal}</h2>
          {report && <p>{goal}</p>}
          {!proposal && (!report || !!stages.length) && <div className="um-path-progress">
            {!!stages.length && <strong>{progressLabel}</strong>}
            {!report && <div className="flex flex-wrap items-center justify-end gap-1">
              {mobile ? knowledgeEntry : <button type="button" className="um-path-knowledge-button" onClick={() => show('knowledge')}>
                <TreeStructure size={15} />{t('知识关系')}
              </button>}
              {!allDone && ['active', 'paused'].includes(project.status) &&
                <button type="button" className="um-path-knowledge-button" onClick={() => show('report')}>{t('学习成果')}</button>}
            </div>}
            {!!stages.length && <progress value={completedStages.size} max={stages.length} aria-label={progressLabel} />}
          </div>}
        </header>

        {studyEntry}
        {report ? <>
          {nextStage && <section className="um-path-block">
            <h3>{t('下一步')} · {nextStage.title}</h3>
            <p>{nextStage.outcome}</p>
            {nextStage.task && <p>{nextStage.task}</p>}
          </section>}
          <section className="um-path-block">
            <h3>{t('我的判断')}</h3>
            <form key={project.project_id} onSubmit={async event => {
              event.preventDefault();
              const form = event.currentTarget;
              const reason = String(new FormData(form).get('reason')).trim();
              if (reason && await act('reflection', { reason })) form.reset();
            }}>
              <textarea className="w-full rounded border p-2" name="reason" required maxLength={2000}
                placeholder={t('哪些已经能独立完成？还有哪些疑问，或需要更正的判断？')} />
              <button disabled={busy} className="um-agent-button">{t('保存我的判断')}</button>
            </form>
            {history.isError && <button onClick={() => void history.refetch()}>{t('重新读取历史记录')}</button>}
            {history.data?.map(row => (row.reflection || row.summary) && <div key={row.id}>
              <p>{new Date(row.created_at).toLocaleDateString(locale)} · {row.goal} · {row.reflection ||
                t(row.outcome === 'achieved' ? '已达成目标' : row.outcome === 'ended' ? '提前结束' : '已结项')}</p>
              {row.summary && <details><summary>{t('查看结项时的记录')}</summary>
                {row.summary.stages.map((stage, index) => <p key={index}>{stage.title} · {stage.score == null
                  ? t('暂无评分') : stage.score + '/' + stage.max_score}</p>)}
                {row.outcome !== 'ended' && <button className="um-agent-button" disabled={busy}
                  onClick={() => void act('recall', { outcome_id: row.id, excluded: !row.excluded })}>
                  {t(row.excluded ? '允许新项目参考这条成果' : '新项目不再参考这条成果')}</button>}
              </details>}
            </div>)}
          </section>
          <section className="um-path-block"><h3>{t('系统判断与作答依据')}</h3>
            {project.feedback && <p>{project.feedback}</p>}
            {assessed.filter(task => task.purpose === 'diagnostic').map(task => <TaskReview key={task.id} task={task} diagnostics openTask={openTask} />)}
            {!assessed.some(task => task.purpose === 'diagnostic') && <p>{t('本轮没有已评分的摸底小测。')}</p>}
            <ol className="um-path-summary-list">{stages.map(stage => {
              const scores = assessed.filter(task => task.stage_id === stage.id && task.purpose !== 'diagnostic' && task.status === 'completed' && task.summary?.max_score);
              const best = scores.reduce<LearningTask | undefined>((best, task) => !best || task.summary!.total_score / task.summary!.max_score > best.summary!.total_score / best.summary!.max_score ? task : best, undefined);
              const verification = project?.stage_verification?.[stage.id];
              const independent = verification?.independent;
              const delayed = verification?.delayed;
              return <li key={stage.id}><span>{stage.title}
                <small className="block text-muted-foreground">{t(independent === 'passed' ? '独立验证通过' : independent === 'review' ? '独立作答待巩固' : '待独立验证')}
                  {delayed === 'passed' ? ' · ' + t('延迟复测通过') : delayed === 'review' ? ' · ' + t('复测待巩固') : ''}</small>
              </span><strong>{completedStages.has(stage.id) ? t('训练达标') : t(best ? '待巩固' : '暂无通过记录')}{best && ` · ${t('最佳')} ${best.summary!.total_score}/${best.summary!.max_score}`}</strong></li>;
            })}</ol>
          </section>
          <section className="um-path-block"><h3>{t('作答复盘')}</h3>
            {assessed.filter(task => task.purpose !== 'diagnostic' && (task.source_task_id || task.summary!.total_score < task.summary!.max_score)).map(task => <TaskReview key={task.id} task={task} openTask={openTask} />)}
            {!!courses.length && <><h4>{t('回看课程与讲稿片段')}</h4><CourseLinks links={courses} /></>}
            <button className="um-agent-button" onClick={sidebar.openNotes}><NotePencil size={15} />{t('打开笔记')}</button>
          </section>
          {!!previousPlans.length && <details className="um-path-settings">
            <summary>{t('查看之前的目标和方案')}<CaretDown size={14} /></summary>
            {previousPlans.map(({ id, plan }) => <section key={id} className="um-path-block">
              <h3>{plan.goal}</h3>
              {plan.deadline && <p>{t('原定期限')} · {plan.deadline}</p>}
              {plan.stages.map(stage => <p key={stage.id}>{stage.title} · {stage.outcome}</p>)}
            </section>)}
          </details>}
          <section className="um-path-block"><h3><Clock size={16} />{t('间隔复习')}</h3>
            <p>{reviewAt ? t('建议在 {0} 复测', { 0: new Date(reviewAt).toLocaleString(locale) }) : t('后续学习中遇到相关内容时再回顾。')}</p>
            {reviewAt && reminder(true)}
            <p>{project.status !== 'completed' ? t('完成目标后，小宇会在新的学习项目中参考本次成果。')
              : project.events.some(event => event.kind === 'complete' && event.content.summary) ? t('本次学习成果已保存，小宇会在后续学习项目中参考这些记录。')
              : t('阶段任务与反馈已保存在项目中，随时可以回来复盘。')}</p>
          </section>
        </> : <>
          {!proposal && !pending && !stages.length && <section className="um-path-block">
            <h3>{t(startingTask ? '起点小测' : '学习目标')}</h3>
            {startingTask ? <TaskRow task={startingTask} openTask={openPathTask} />
              : <p>{t(plannedGoal ? '请小宇根据项目目标准备起点小测或学习路径。' : '告诉小宇你想学什么、准备用在哪里，以及已经会哪些内容。')}</p>}
          </section>}
          {proposal && project.pending_plan.reason && <p className="um-path-reason">{project.pending_plan.reason}</p>}
          {proposal && stages.length > 0 && pending.knowledge_path?.version_id !== project.knowledge?.version_id &&
            <p className="um-path-reason">{t('采用新知识版本后，已提交的作答仍可回看。')}</p>}
          {proposalVersion.isEnabled && proposalVersion.isPending && <p role="status">{t('正在读取版本…')}</p>}
          {proposalVersion.isEnabled && proposalVersion.isError && <p role="alert">{t('这个版本暂时无法读取。')}{' '}
            <button type="button" className="um-agent-button" onClick={() => void proposalVersion.refetch()}>{t('重试')}</button>
          </p>}
          {!!visibleStages.length && <div ref={stagesWrapRef} className="um-shared-accordion" onMouseLeave={() => setHoveredStageKey(null)}>
            <div ref={stageBgRef} aria-hidden="true" className="um-shared-accordion-bg" style={{ opacity: 0, left: -5, right: -5, borderRadius: '16px' }} />
            <ol className="um-path-stages relative z-10" role="list" aria-label={t('学习阶段')}>{visibleStages.map((stage, index) => {
            const status = state(stage);
            const stageTasks = activeTasks.filter(task => task.stage_id === stage.id);
            const stagePractice = stageTasks.filter(task => !hasSubmittedAnswer(task));
            const stageSubmissions = submissions.filter(task => task.stage_id === stage.id);
            const latestFailedTask = status === 'remediate' ? nextFailure : undefined;
            const prerequisites = visibleStages.filter(item => stage.prerequisites.includes(item.id));
            const resources = project.resources.filter(resource => stage.sources.includes(resource.id));
            const recommended = courses.filter(link => link.stageId === stage.id);
            const nodes = visibleKnowledge?.nodes.filter(item => stage.knowledge_nodes?.includes(item.id)) || [];
            const anchors = workbenchCitations ? stageSourceAnchors(nodes) : undefined;
            const structuredNodes = nodes.filter(item => item.builder_block_ids?.length && item.builder_atoms?.length);
            const questions = [...new Set(structuredNodes.map(item => item.core_question).filter(Boolean))];
            const isCurrent = !proposal && stage.id === nextStage?.id && project.status === 'active';
            const canPrepareTask = !isCurrent && project.status === 'active' && !loadingTasks && !taskQuery.isError
              && !(latestFailedTask ? nextTask : stageTasks.some(playableLearningTask));
            const key = stageKey(project.project_id, stage.id, proposal, visibleVersionId);
            const isOpen = stage.id === locatedStageId || (expanded[key] ?? (proposal ? index === 0 : isCurrent));
            return <li key={key} ref={el => {
              if (el) stageStopRefs.current.set(key, el);
              else stageStopRefs.current.delete(key);
            }} onMouseEnter={() => setHoveredStageKey(key)} onFocus={() => setHighlightedStageKey(key)} className="um-path-stop" data-state={status} data-current={isCurrent} data-stage-id={stage.id}>
              <span className="um-path-stage-number" aria-hidden="true">
                {status === 'passed' ? <Check size={14} weight="bold" /> : index + 1}
              </span>
              <details className="um-path-stage" open={isOpen} onToggle={event => {
                const open = event.currentTarget.open;
                if (open !== isOpen) {
                  setExpanded(previous => ({ ...previous, [key]: open }));
                  if (open) setHighlightedStageKey(key);
                }
              }}>
                <summary aria-current={isCurrent ? 'step' : undefined}>
                  <span className="um-path-stage-heading"><strong>{stage.title}</strong>
                    {stage.priority && <small>{t({ required: '必须掌握', recommended: '建议了解', explore: '进一步探索' }[stage.priority])}</small>}
                    {!proposal && <small>{t(stageLabels[status])}</small>}
                  </span><CaretDown size={14} />
                </summary>
                <div className="um-path-stage-content">
                  <section><h4>{t('阶段目标')}</h4>
                    {!!questions.length && <div className="um-path-core-question">
                      <strong>{t('核心问题')}</strong>
                      {questions.map(question => <p key={question}>{question}</p>)}
                    </div>}
                    <MarkdownContent content={stage.outcome} />
                    {!!prerequisites.length && <p className="um-path-muted">{t('先修阶段：{0}', { 0: prerequisites.map(item => item.title).join(locale === 'en' ? ', ' : '、') })}</p>}
                    {!mobile && !proposal && !!nodes.length && <ul>{nodes.map(item => <li key={item.id}><button className="um-learning-text-button" onClick={() => { selectNode(item.id); show('knowledge'); }}>
                      {item.title} · {t(knowledgeLabels[item.learning_status || 'unassessed'])}</button></li>)}</ul>}
                  </section>
                  {sidebar.visible && isOpen && visibleVersionId && structuredNodes.map(item => <LearningStageAtoms key={item.id}
                    node={item} multipleNodes={structuredNodes.length > 1} tree={tree}
                    onPractice={(atom, step) => ask(atomPracticePrompt(stage.title, step, atom),
                      { stage_id: stage.id, node_id: item.id, version_id: visibleVersionId })} />)}
                  {isCurrent && (nextTask || nextFailure || project.teaching_guidance?.status === 'recheck') &&
                    <button className="um-agent-button" disabled={busy} onClick={() => ask(
                      t('先不做额外练习，继续讲「{0}」，遇到新例子时再检验我的理解。', { 0: stage.title }), { stage_id: stage.id })}>{t('先继续听讲')}</button>}
                  {(proposal || !isCurrent) && <button className="um-agent-button" disabled={busy}
                    onClick={() => ask(t('我想先试学「{0}」。请从一个具体例子开始，保留原来的学习安排。', { 0: stage.title }))}>{t('先试学')}</button>}
                  {stage.task && <section><h4>{t('学习与练习')}</h4><MarkdownContent content={stage.task} /></section>}
                  {(!!resources.length || !!anchors?.size || !proposal && !!recommended.length) && <section><h4>{t('课程与资料')}</h4>
                    {!proposal && <CourseLinks links={recommended} />}
                    {workbenchCitations && !!anchors?.size && <ul className="um-path-links" aria-label={t('已对齐的教材切片')}>
                      {[...anchors].map(([key, anchor]) => <li key={key}>
                        <button type="button" className="um-path-task" onClick={() => workbenchCitations.onSelect({
                          sourceId: anchor.source_id, chunkId: anchor.chunk_id,
                        })}>
                          <span>{anchor.source_title}<small>{anchor.locator}</small></span><ArrowRight size={14} aria-hidden="true" />
                        </button>
                      </li>)}
                    </ul>}
                    <Materials resources={resources} />
                  </section>}
                  {!proposal && <>
                    {!!stageSubmissions.length && <section><h4>{t('作答记录')}</h4>
                      {stageSubmissions.map(item => <TaskRow key={item.id} task={item} openTask={openPathTask} />)}
                    </section>}
                    {(!!stagePractice.length || canPrepareTask) && <section><h4>{t('练习任务')}</h4>
                      {stagePractice.map(item => <TaskRow key={item.id} task={item} openTask={openPathTask} />)}
                      {canPrepareTask && (latestFailedTask
                        ? <button className="um-agent-button" onClick={() => requestRemedialTask(stage, latestFailedTask)}>{t('复盘并换题再测')}</button>
                        : <button className="um-agent-button" onClick={() => ask(
                          t('帮我为「{0}」准备一道练习题', { 0: stage.title }), { stage_id: stage.id })}>{t('请小宇准备练习')}</button>)}
                    </section>}
                  </>}
                </div>
              </details>
            </li>;
          })}</ol>
          </div>}
          {!proposal && !!otherSubmissions.length && <details className="um-path-disclosure">
            <summary>{t('其他作答')}<CaretDown size={14} /></summary>
            <div className="um-path-disclosure-items">{otherSubmissions.map(item => <TaskRow key={item.id} task={item} openTask={openPathTask} />)}</div>
          </details>}
          {!proposal && courses.some(link => !link.stageId) && <section className="um-path-block">
            <h3>{t('项目对话中的课程')}</h3><CourseLinks links={courses.filter(link => !link.stageId)} />
          </section>}
          {taskQuery.isError && <p role="alert">{t('任务暂时无法读取。')} <button className="um-agent-button" onClick={() => void taskQuery.refetch()}>{t('重试')}</button></p>}
          {!proposal && <details className="um-path-settings">
            <summary>{t('项目设置')}<CaretDown size={14} /></summary>
            {reminder()}
            {project.status === 'active' && <div className="um-path-actions">
              <button className="um-agent-button" disabled={busy} onClick={() => void act('pause')}>{t('暂停学习')}</button>
            </div>}
            {!allDone && ['active', 'paused'].includes(project.status) && <button className="um-agent-button" disabled={busy}
              onClick={() => void act('complete', { outcome: 'achieved' })}>{t('确认已达成目标')}</button>}
            {['active', 'paused'].includes(project.status) && <details className="um-path-setting-section">
              <summary>{t('提前结束学习')}<CaretDown size={14} /></summary>
              <button className="um-agent-button" disabled={busy || loadingTasks || taskQuery.isError}
                onClick={() => void act('complete', { outcome: 'ended' })}>{t('确认结束学习')}</button>
            </details>}
            {!!unassignedResources.length && <details className="um-path-setting-section">
              <summary>{t('项目资料')}<CaretDown size={14} /></summary>
              <div className="um-path-disclosure-items"><Materials resources={unassignedResources} /></div>
            </details>}
          </details>}
          {!proposal && project.memory_connectors &&
            <LearningMemorySources key={`sources:${project.project_id}`} projectId={project.project_id} />}
          {!mobile && !proposal && !stages.length && !project.instructions.trim() && <details className="um-path-sample">
            <summary>{t('体验函数基础样板')}</summary><button className="um-agent-button" disabled={busy} onClick={() => void setupSample()}>{t('接入样板')}</button>
          </details>}
        </>}
      </>}
    </div>
    {(view.kind === 'path' || view.kind === 'proposal' || report) && <footer className="um-path-footer">
      {report ? <>
        {project.status === 'completed' ? <button className="um-agent-button" disabled={busy} onClick={() => void act('resume')}>{t('恢复继续学习')}</button> :
          allDone && <button className="um-agent-button um-agent-button-primary" disabled={busy || loadingTasks || taskQuery.isError} onClick={() => void act('complete', { outcome: 'achieved', review_at: reviewAt })}>{t('确认已达成目标')}<Check size={16} /></button>}
        <button className="um-agent-button" onClick={() => show('path')}>{t(project.status === 'completed' ? '回看路径明细' : '返回路径视图')}</button>
      </> : proposal ? <>
        <button className="um-agent-button um-agent-button-primary" disabled={busy} onClick={() => void (startOnAccept ? acceptAndStart() : act('accept'))}>
          {t(startOnAccept ? '确认并开始' : stages.length ? '采用调整' : '采用这条路径')}<ArrowRight size={16} /></button>
        <button className="um-agent-button" onClick={() => prefill(t('我想微调一下学习路径：'))}>{t('微调路径')}</button>
        {!!stages.length && <button className="um-agent-button" disabled={busy} onClick={() => void act('reject')}>{t('保留原安排')}</button>}
      </> : pending ? <button className="um-agent-button um-agent-button-primary" onClick={() => show('proposal')}>{t('查看待确认路径')}<ArrowRight size={16} /></button>
        : project.status === 'completed' || allDone ? <button className="um-agent-button um-agent-button-primary" onClick={() => show('report')}>{t('查看学习成果报告')}<ArrowRight size={16} /></button>
        : project.status === 'paused' ? <button className="um-agent-button um-agent-button-primary" disabled={busy} onClick={() => void act('resume')}>{t('恢复学习')}<ArrowRight size={16} /></button>
        : nextStage ? <button className="um-agent-button um-agent-button-primary" disabled={busy || loadingTasks || taskQuery.isError} onClick={() => void continueStage()}>
          {stageLabel}<ArrowRight size={16} /></button>
        : pendingDiagnostic ? <><button className="um-agent-button" onClick={() => ask(t('跳过摸底，根据已有信息制定学习计划，等我确认。'))}>{t('跳过摸底')}</button><button className="um-agent-button um-agent-button-primary" onClick={() => openTask(pendingDiagnostic.id)}>{taskAction(pendingDiagnostic, '打开摸底小测')}<ArrowRight size={16} /></button></>
        : latestDiagnostic ? <button className="um-agent-button um-agent-button-primary" onClick={() => generatePath(latestDiagnostic)}>{t('生成学习路径')}<ArrowRight size={16} /></button>
        : <button className="um-agent-button um-agent-button-primary" disabled={!!plannedGoal && (loadingTasks || taskQuery.isError)} onClick={() => plannedGoal
          ? ask(t('请根据这个项目的目标和已有学习记录，帮我确定起点和学习路径。')) : prefill(t('我想系统学习'))}>
          {t(plannedGoal ? '请小宇制定路径' : '告诉小宇学习目标')}<ArrowRight size={16} />
        </button>}
    </footer>}
  </section>;
}
