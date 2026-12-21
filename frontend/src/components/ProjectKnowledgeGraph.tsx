import { useId, useLayoutEffect, useMemo, useRef, useState, type RefObject } from 'react';
import { useMutation, useMutationState, useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowUp, ArrowsOutSimple, FadersHorizontal, X } from '@phosphor-icons/react';
import { toast } from 'sonner';
import { t, useLocale } from '@/i18n';
import api from '@/lib/api';
import { normalizeApiError } from '@/lib/apiError';
import { adjustKnowledgeGraph, getBuildRetention, KNOWLEDGE_MICRO_LESSONS_ENABLED, prioritizeBlock } from '@/lib/knowledgeBuilderApi';
import type { AdaptedBlock, BoxRect } from '@/lib/knowledgeBuilderLayout';
import { isInterestLearning } from '@/lib/learningPolicy';
import { getProjectGraphState, useProjectKnowledgeBuild } from '@/lib/projectKnowledgeGraph';
import { learningKey, type ProjectLearning } from '@/lib/projectLearning';
import { queryKeys } from '@/lib/queryKeys';
import { useAuthStore } from '@/store/useAuthStore';
import { useSystemStore } from '@/store/useSystemStore';
import type { BuildRetention, GraphRechargeCompleteResult, KnowledgeTreeBuildDetail } from '@/types/knowledgeBuilder';
import { ProjectBlockGrowthStatus } from './ProjectBlockChatHeader';
import type { RenderRelated } from './useGraphLinks';
import { BlockStudyDialog } from './BlockStudyDialog';
import { GraphRechargeCapsule } from './GraphRechargeCapsule';
import { KnowledgeBuilderGraph, type GraphNavigation, type KnowledgeGraphReturn } from './KnowledgeBuilderGraph';
import { MorphButton } from '@/components/ui/morph-button';
import { XiaoYuComposerMark } from './XiaoYuComposerMark';
import '@/styles/knowledge-builder.css';
import '@/styles/project-knowledge-graph.css';

export function ProjectKnowledgeGraph({
  buildId, project, onTeach, mode = 'panel', onProposal, onLocateStage, onOpenBlockChat, onAskBlocks,
  onRebuild, onRebuilt, viewportKey, returnFocus, graphSource, onSelectBlock, relatedChats, openedBlockIds, renderRelated, hasRelated, sidePanelOpen,
}: {
  buildId: string;
  project: ProjectLearning;
  mode?: 'panel' | 'workbench';
  onProposal: () => void;
  onTeach?: () => void;
  onLocateStage?: (stageId: string) => void;
  onAskBlocks?: (prompt: string) => void;
  onOpenBlockChat?: (blockId: number, block: AdaptedBlock) => void;
  onRebuild?: (build: KnowledgeTreeBuildDetail) => void;
  onRebuilt: (buildId: string) => void;
  viewportKey?: string;
  returnFocus?: KnowledgeGraphReturn;
  openedBlockIds?: ReadonlySet<number>;
  renderRelated?: RenderRelated;
  hasRelated?: (id: number) => boolean;
  sidePanelOpen?: boolean;
} & GraphNavigation) {
  const locale = useLocale();
  const userId = useAuthStore(state => state.user?.id);
  const queryClient = useQueryClient();
  const detailKey = queryKeys.knowledgeBuilder.detail(buildId);
  const detail = useProjectKnowledgeBuild(buildId, mode !== 'workbench');
  const tree = detail.data;
  const interest = isInterestLearning(tree);
  const priorityKey = ['knowledge-builder-priority', buildId];
  const priority = useMutation({
    mutationKey: priorityKey,
    mutationFn: (id: number) => prioritizeBlock(buildId, id),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: detailKey }),
  });
  const pendingPriorityIds = new Set(useMutationState({
    filters: { mutationKey: priorityKey, status: 'pending' },
    select: mutation => mutation.state.variables as number,
  }));
  const retentionKey = queryKeys.knowledgeBuilder.retention(userId, buildId);
  const retention = useQuery({
    queryKey: retentionKey,
    queryFn: ({ signal }) => getBuildRetention(buildId, signal),
    enabled: !!tree && !interest,
    staleTime: 0,
  });
  const knowledge = project.knowledge?.builder?.build_id === buildId ? project.knowledge : undefined;
  const stages = knowledge ? project.plan.stages : undefined;
  const { blockProgress, pathBlockIds, stageByBlock, stageTitleByBlock, targetBlockIds } =
    useMemo(() => getProjectGraphState(knowledge, stages), [knowledge, stages]);
  const workbench = mode === 'workbench';
  const canPlan = project.planning_enabled && tree?.status === 'COMPLETED';
  const [editingScope, setEditingScope] = useState(false);
  const showScopeControls = canPlan && (!workbench || editingScope);
  const [selection, setSelection] = useState<Set<number>>();
  const selectedBlocks = selection ?? targetBlockIds;
  const [study, setStudy] = useState<{ blockId: number; atomId?: number | null }>();
  const [rechargeRequest, setRechargeRequest] = useState<{ blockIds: number[] }>();
  const [rechargedBlockIds, setRechargedBlockIds] = useState<ReadonlySet<number>>();
  const [feedback, setFeedback] = useState<AdaptedBlock | null>();
  const [feedbackExpanded, setFeedbackExpanded] = useState(false);
  const feedbackInput = useRef<HTMLTextAreaElement>(null);
  const feedbackTrigger = useRef<HTMLElement | null>(null);
  const activeFeedback = useRef<AdaptedBlock | null | undefined>(undefined);
  function openFeedback(target: AdaptedBlock | null) {
    if (document.activeElement instanceof HTMLElement && !document.activeElement.closest('.kb-feedback-composer')) {
      feedbackTrigger.current = document.activeElement;
    }
    activeFeedback.current = target;
    setFeedback(target);
    setFeedbackExpanded(false);
    if (feedback?.id === target?.id) feedbackInput.current?.focus({ preventScroll: true });
  }
  function closeFeedback(target: AdaptedBlock | null) {
    if (activeFeedback.current !== target) return;
    activeFeedback.current = undefined;
    setFeedback(undefined);
    feedbackTrigger.current?.focus();
  }
  const openRecharge = (blockIds: number[]) => {
    setRechargedBlockIds(undefined);
    setRechargeRequest({ blockIds });
  };
  const applyRecharge = async (result: GraphRechargeCompleteResult) => {
    const { block_id, retention, state, stability_days, last_reviewed_at, streak_days } = result;
    await queryClient.cancelQueries({ queryKey: retentionKey });
    queryClient.setQueryData<BuildRetention>(retentionKey, current => current && ({
      blocks: { ...current.blocks, [block_id]: { retention, state, stability_days, last_reviewed_at } },
      due_block_ids: state === 'fresh' ? current.due_block_ids.filter(id => id !== block_id) : current.due_block_ids,
      assessment_due_block_ids: result.passed
        ? current.assessment_due_block_ids?.filter(id => id !== block_id)
        : current.assessment_due_block_ids,
      streak_days,
    }));
    if (state === 'fresh') setRechargedBlockIds(new Set([block_id]));
    if (result.passed) void queryClient.invalidateQueries({ queryKey: learningKey(userId, project.project_id) });
    void queryClient.invalidateQueries({ queryKey: retentionKey });
  };
  const scopeChanged = selectedBlocks.size !== targetBlockIds.size || [...selectedBlocks].some(id => !targetBlockIds.has(id));
  const scope = useMutation({
    mutationFn: (blockIds: number[]) => api.post<ProjectLearning>(`/ai/projects/${project.project_id}/learning/knowledge/`, {
      action: 'from_build', build_id: buildId, block_ids: blockIds, revision: project.revision,
      depth: knowledge?.path?.depth ?? 'apply',
    }).then(response => response.data),
    onSuccess: async data => {
      const key = learningKey(userId, project.project_id);
      await queryClient.cancelQueries({ queryKey: key });
      queryClient.setQueryData(learningKey(userId, project.project_id, locale), data);
      void queryClient.invalidateQueries({ queryKey: key });
      void queryClient.invalidateQueries({ queryKey: ['learning-knowledge-maps', userId, project.project_id] });
    },
    onError: () => { void queryClient.invalidateQueries({ queryKey: learningKey(userId, project.project_id) }); },
  });
  if (!tree) return <div className="um-work-project-graph" data-mode={mode}>
    {workbench && <header className="um-project-graph-pending-header">
      <h1 className="um-project-graph-title">{project.name}</h1>
    </header>}
    {detail.isError ? <div className="um-work-knowledge-actions um-project-graph-status" role="alert">
      <p>{t('学科知识结构图谱暂时无法读取。')}</p>
      <button type="button" className="um-agent-button" onClick={() => void detail.refetch()}>{t('重试')}</button>
    </div> : <div className="um-project-graph-loading">
      <p className="um-project-graph-status" role="status">{t('正在读取学科知识结构图谱…')}</p>
    </div>}
  </div>;

  const block = tree.blocks.find(item => item.id === study?.blockId);
  const streaming = tree.status === 'STREAMING';
  const streamingBuild = streaming || tree.requirements?.streaming_cold_start === true;
  const useFeedbackComposer = workbench && canAdjustGraph(tree);
  const graphTitle = streamingBuild ? tree.subject : project.name;
  const enableMicroLessons = streamingBuild || KNOWLEDGE_MICRO_LESSONS_ENABLED;
  const preparing = tree.status === 'PENDING' || tree.status === 'RUNNING';
  const stopped = tree.status === 'FAILED' || tree.status === 'PAUSED' || tree.status === 'CANCELLED';
  const canvasStatus = preparing || stopped || priority.isError ? <div className="um-project-graph-canvas-status">
    {preparing && <p role="status">{t(tree.blocks.length ? '正在生成入口知识块…' : '正在勾画图谱…')}</p>}
    {stopped && <div className="um-project-graph-stopped" role="alert">
      <p>{tree.error_message || t('图谱生成已停止。')}</p>
      {onRebuild && <button type="button" className="um-agent-button" onClick={() => onRebuild(tree)}>{t('返回开局')}</button>}
    </div>}
    {priority.isError && <p role="alert">{normalizeApiError(priority.error, t('知识块暂时无法优先生成，请重试。')).message}</p>}
  </div> : undefined;
  const pathKey = !!pathBlockIds.size && <p className="um-work-project-graph-key">{t('当前项目路径中的知识块')}</p>;
  const submitScope = showScopeControls && <MorphButton type="button" className="um-agent-button um-agent-button-primary"
    disabled={!scopeChanged || !selectedBlocks.size}
    status={scope.isPending ? 'loading' : scope.isError ? 'error' : 'idle'}
    idleLabel={t('查看并确认学习路径')} loadingLabel={t('正在准备学习路径…')} errorLabel={t('重试')}
    onClick={() => scope.mutate([...selectedBlocks], { onSuccess: () => {
      setEditingScope(false);
      onProposal();
    } })} />;
  return <div className="um-work-project-graph" data-mode={mode}>
    {!workbench && pathKey}
    <KnowledgeBuilderGraph tree={tree} guided={!!onTeach} centerInViewport={workbench} canvasControls={workbench} viewportKey={viewportKey} returnFocus={returnFocus}
      blockProgress={blockProgress} stageProgress={project.stage_progress} pathBlockIds={pathBlockIds}
      relatedChats={relatedChats} graphSource={graphSource} onSelectBlock={onSelectBlock}
      stageTitleByBlock={stageTitleByBlock} openedBlockIds={openedBlockIds} renderRelated={renderRelated} hasRelated={hasRelated} sidePanelOpen={sidePanelOpen}
      blockRetention={interest ? undefined : retention.data?.blocks} rechargedBlockIds={rechargedBlockIds}
      assessmentDueBlockIds={new Set(retention.data?.assessment_due_block_ids)}
      onRechargeBlock={blockId => openRecharge([blockId])}
      canvasTopSlot={!interest && <GraphRechargeCapsule key={buildId} buildId={buildId} dueBlockIds={retention.data?.due_block_ids ?? []}
        closedBookBlockIds={retention.data?.assessment_due_block_ids}
        request={rechargeRequest} onOpen={openRecharge} onClose={() => setRechargeRequest(undefined)} onComplete={applyRecharge} />}
      headerLeftSlot={workbench ? <h1 className="um-project-graph-title" title={graphTitle}>{graphTitle}</h1> : undefined}
      headerRightSlot={<><ProjectBlockGrowthStatus tree={tree} />{onTeach && !showScopeControls && tree.blocks.some(b => (b.materialization_status ?? 'ready') === 'ready') &&
        <button type="button" className="um-agent-button um-agent-button-primary" onClick={onTeach}>{t('小宇带我学')}</button>}{workbench ? useFeedbackComposer && <button type="button"
        className="kb-icon-btn um-project-graph-adjust" aria-label={t('调整方向')} title={t('调整方向')}
        aria-expanded={feedback === null} onClick={() => openFeedback(null)}>
        <FadersHorizontal size={18} aria-hidden="true" /><span>{t('调整方向')}</span>
      </button> : <KnowledgeGraphAdjust tree={tree} onRebuilt={onRebuilt} />}</>}
      canvasStatus={canvasStatus}
      onPrioritizeBlock={preparing || streaming ? id => priority.mutate(id) : undefined}
      pendingPriorityBlockIds={pendingPriorityIds}
      cardMode={workbench ? showScopeControls ? 'scope' : 'study' : undefined}
      onOpenBlockChat={onOpenBlockChat} onAskBlocks={onAskBlocks}
      onAdjustBlock={feedback !== undefined && !showScopeControls ? openFeedback : undefined}
      feedbackBlockId={feedback?.id}
      renderFeedback={useFeedbackComposer && feedback !== undefined ? (viewport, anchor) => <GraphFeedbackComposer
        key={feedback?.id ?? 'graph'} tree={tree} block={feedback} viewport={viewport} anchor={anchor}
        inputRef={feedbackInput} expanded={feedbackExpanded} onExpand={() => setFeedbackExpanded(true)}
        onClose={() => closeFeedback(feedback)} onRebuilt={onRebuilt} /> : undefined}
      selectedBlockIds={showScopeControls ? selectedBlocks : undefined}
      onToggleBlockSelection={showScopeControls && !scope.isPending ? id => setSelection(previous => {
        const next = new Set(previous ?? targetBlockIds);
        if (next.has(id)) next.delete(id);
        else next.add(id);
        return next;
      }) : undefined}
      onStudyBlock={workbench ? undefined : (blockId, atomId) => setStudy({ blockId, atomId })}
      studyLabel={t(enableMicroLessons ? '微课件' : '资源与任务')}
      onLocateBlock={onLocateStage && (id => {
        const stageId = stageByBlock.get(id);
        if (stageId) onLocateStage(stageId);
      })} />
    {(canPlan || (workbench && pathKey)) && <div className="um-work-knowledge-actions um-work-project-graph-scope">
      {workbench && pathKey}
      {canPlan && <>
        {showScopeControls && <span aria-live="polite">{t('已选择 {0} 个目标学习块', { 0: selectedBlocks.size })}</span>}
        {workbench ? <div className="um-project-scope-actions">
          <button type="button" className="um-agent-button" disabled={scope.isPending} onClick={() => {
            setSelection(undefined);
            scope.reset();
            setEditingScope(!editingScope);
          }}>{t(editingScope ? '取消调整' : '调整学习范围')}</button>
          {submitScope}
        </div> : submitScope}
        {showScopeControls && scope.isError && <p role="alert">{normalizeApiError(scope.error, t('学习路径暂时无法准备，请重试。')).message}</p>}
      </>}
    </div>}
    {block && <BlockStudyDialog key={`${buildId}:${block.id}`} tree={tree} block={block} project={project} inProjectWorkspace
      enableMicroLessons={enableMicroLessons} initialAtomId={study?.atomId} onClose={() => setStudy(undefined)} onChanged={() => {
        void queryClient.invalidateQueries({ queryKey: detailKey });
        void queryClient.invalidateQueries({ queryKey: retentionKey });
        void queryClient.invalidateQueries({ queryKey: ['knowledge-tree-public-assets', userId, buildId] });
      }} />}
  </div>;
}

function canAdjustGraph(tree: KnowledgeTreeBuildDetail) {
  return tree.can_adjust ?? (tree.status === 'STREAMING' || (tree.status === 'COMPLETED' && tree.requirements?.streaming_cold_start === true));
}

function useGraphAdjustment(tree: KnowledgeTreeBuildDetail, onApplied: () => void, onRebuilt: (id: string) => void) {
  const client = useQueryClient();
  const userId = useAuthStore(state => state.user?.id);
  return useMutation({
    mutationFn: ({ instruction, blockCode }: { instruction: string; blockCode?: string }) =>
      adjustKnowledgeGraph(tree.id, instruction, blockCode),
    onSuccess: async adjusted => {
      if (adjusted.id !== tree.id) {
        client.setQueryData(queryKeys.knowledgeBuilder.detail(adjusted.id), adjusted);
        client.setQueryData(queryKeys.knowledgeBuilder.status(adjusted.id), adjusted);
        void client.invalidateQueries({ queryKey: queryKeys.knowledgeBuilder.list(userId) });
        if (adjusted.project_id !== null) {
          void client.invalidateQueries({ queryKey: ['workbench', adjusted.project_id, 'mother-trees'] });
        }
        toast.success(t('正在按要求重建图谱'));
        onRebuilt(adjusted.id);
        return;
      }
      await client.invalidateQueries({ queryKey: queryKeys.knowledgeBuilder.detail(tree.id) });
      if (adjusted.project_id !== null) {
        void client.invalidateQueries({ queryKey: learningKey(userId, adjusted.project_id) });
      }
      onApplied();
    },
  });
}

function GraphFeedbackComposer({ tree, block, viewport, anchor, inputRef, expanded, onExpand, onClose, onRebuilt }: {
  tree: KnowledgeTreeBuildDetail;
  block: AdaptedBlock | null;
  viewport: { w: number; h: number };
  anchor?: BoxRect;
  inputRef: RefObject<HTMLTextAreaElement | null>;
  expanded: boolean;
  onExpand: () => void;
  onClose: () => void;
  onRebuilt: (id: string) => void;
}) {
  const titleId = useId();
  const [instruction, setInstruction] = useState('');
  const formRef = useRef<HTMLFormElement>(null);
  const collapsedBounds = useRef<DOMRect | undefined>(undefined);
  const compact = !!block && !expanded;
  const sendShortcut = useSystemStore(state => state.sendShortcut);
  const adjust = useGraphAdjustment(tree, () => { toast.success(t('已提交图谱修改')); onClose(); }, onRebuilt);
  const placeholder = t(block ? '告诉小宇你想怎么调整这一块…' : '描述你想怎么改，例如按新材料重做整张图谱…');
  const width = Math.min(360, Math.max(0, viewport.w - 24));
  const compactPosition = compact && anchor ? {
    width,
    left: Math.max(12, Math.min(viewport.w - width - 12, anchor.x + (anchor.w - width) / 2)),
    top: Math.max(12, Math.min(viewport.h - 150, anchor.y + anchor.h + 10)),
  } : undefined;

  useLayoutEffect(() => {
    const from = collapsedBounds.current;
    const form = formRef.current;
    if (!expanded || !from || !form) return;
    collapsedBounds.current = undefined;
    inputRef.current?.focus({ preventScroll: true });
    if (!form.animate || document.documentElement.dataset.reduceMotion === 'true'
      || window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
    const to = form.getBoundingClientRect();
    const animation = form.animate([
      { transform: `translate(${from.left - to.left}px, ${from.top - to.top}px) scale(${from.width / to.width}, ${from.height / to.height})`, borderRadius: '14px' },
      { transform: 'none', borderRadius: '18px' },
    ], { duration: 340, easing: 'cubic-bezier(.22,.74,.25,1)' });
    return () => animation.cancel();
  }, [expanded, inputRef]);

  return <form ref={formRef} className="kb-feedback-composer" data-compact={compact || undefined} data-expanded={expanded || undefined}
    style={compactPosition} role="dialog" aria-labelledby={titleId} aria-busy={adjust.isPending}
    onSubmit={event => {
      event.preventDefault();
      if (instruction.trim() && !adjust.isPending) adjust.mutate({ instruction: instruction.trim(), blockCode: block?.code });
    }} onKeyDown={event => {
      if (event.key === 'Escape' && !adjust.isPending) { event.stopPropagation(); onClose(); }
    }}>
    {!compact && <XiaoYuComposerMark />}
    <div className="kb-feedback-header">
      <span id={titleId} className="kb-feedback-context">{block ? `${block.code} · ${block.shortTitle}` : t('调整图谱方向')}</span>
      {compact && <button type="button" className="kb-icon-btn" aria-label={t('展开输入框')} title={t('展开输入框')} onClick={() => {
        collapsedBounds.current = formRef.current?.getBoundingClientRect();
        onExpand();
      }}><ArrowsOutSimple size={16} /></button>}
      <button type="button" className="kb-icon-btn" aria-label={t('关闭')} disabled={adjust.isPending} onClick={onClose}><X size={16} /></button>
    </div>
    <textarea ref={inputRef} autoFocus rows={2} aria-label={t('描述要调整的图谱方向')} placeholder={placeholder}
      value={instruction} maxLength={500} disabled={adjust.isPending}
      onChange={event => setInstruction(event.target.value)} onKeyDown={event => {
        if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing
          && (sendShortcut === 'enter' || event.ctrlKey || event.metaKey)) {
          event.preventDefault();
          event.currentTarget.form?.requestSubmit();
        }
      }} />
    <div className="kb-feedback-footer">
      {adjust.isError && <p role="alert">{normalizeApiError(adjust.error, t('图谱暂时无法调整，请重试。')).message}</p>}
      {adjust.isPending && <span role="status">{t('正在调整…')}</span>}
      <MorphButton type="submit" className="um-agent-button um-agent-button-primary" animateWidth={false}
        aria-label={t(adjust.isPending ? '正在调整…' : adjust.isError ? '重试调整' : '应用调整')}
        status={adjust.isPending ? 'loading' : adjust.isError ? 'error' : 'idle'} disabled={!instruction.trim()}
        idleLabel={<ArrowUp size={18} weight="bold" aria-hidden="true" />}
        loadingLabel={<span className="sr-only">{t('正在调整…')}</span>}
        errorLabel={<span className="sr-only">{t('重试调整')}</span>} />
    </div>
  </form>;
}

export function KnowledgeGraphAdjust({ tree, onBegin, onRebuilt }: {
  tree: KnowledgeTreeBuildDetail;
  onBegin?: () => void;
  onRebuilt: (id: string) => void;
}) {
  const adjustmentId = useId();
  const toggleRef = useRef<HTMLButtonElement>(null);
  const [editing, setEditing] = useState(false);
  const [instruction, setInstruction] = useState('');
  const adjust = useGraphAdjustment(tree, () => { setInstruction(''); closeForm(); }, onRebuilt);
  function closeForm() {
    setEditing(false);
    toggleRef.current?.focus();
  }
  if (!canAdjustGraph(tree)) return null;

  return <>
    <button type="button" ref={toggleRef} className="kb-icon-btn um-project-graph-adjust"
      aria-label={t('调整方向')} title={t('调整方向')} aria-expanded={editing} disabled={adjust.isPending}
      aria-controls={editing ? adjustmentId : undefined} onClick={() => {
        if (editing) closeForm();
        else {
          adjust.reset();
          onBegin?.();
          setEditing(true);
        }
      }}>
      <FadersHorizontal size={18} aria-hidden="true" /><span>{t('调整方向')}</span>
    </button>
    {editing && <form id={adjustmentId} className="um-project-graph-adjustment" onSubmit={event => {
      event.preventDefault();
      if (instruction.trim() && !adjust.isPending) adjust.mutate({ instruction: instruction.trim() });
    }} onKeyDown={event => {
      if (event.key === 'Escape' && !adjust.isPending) closeForm();
    }}>
      <input aria-label={t('描述要调整的图谱方向')} placeholder={t('描述要调整的图谱方向')}
        value={instruction} maxLength={500} disabled={adjust.isPending}
        onChange={event => setInstruction(event.target.value)} autoFocus />
      <MorphButton type="submit" className="um-agent-button um-agent-button-primary" disabled={!instruction.trim()}
        status={adjust.isPending ? 'loading' : adjust.isError ? 'error' : 'idle'}
        idleLabel={t('应用调整')} loadingLabel={t('正在调整…')} errorLabel={t('重试调整')} />
      {adjust.isError && <p role="alert">{normalizeApiError(adjust.error, t('图谱暂时无法调整，请重试。')).message}</p>}
    </form>}
  </>;
}
