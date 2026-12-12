import { isInterestLearning } from '@/lib/learningPolicy';
import { useId, useMemo, useRef, useState } from 'react';
import { useMutation, useMutationState, useQuery, useQueryClient } from '@tanstack/react-query';
import { ChatCircleText, Scissors } from '@phosphor-icons/react';
import { t, useLocale } from '@/i18n';
import api from '@/lib/api';
import { normalizeApiError } from '@/lib/apiError';
import { adjustKnowledgeGraph, getBuildRetention, KNOWLEDGE_MICRO_LESSONS_ENABLED, prioritizeBlock } from '@/lib/knowledgeBuilderApi';
import type { AdaptedBlock } from '@/lib/knowledgeBuilderLayout';
import { getProjectGraphState, useProjectKnowledgeBuild } from '@/lib/projectKnowledgeGraph';
import { learningKey, type ProjectLearning } from '@/lib/projectLearning';
import { queryKeys } from '@/lib/queryKeys';
import { useAuthStore } from '@/store/useAuthStore';
import type { BuildRetention, GraphRechargeCompleteResult, KnowledgeTreeBuildDetail } from '@/types/knowledgeBuilder';
import { BlockStudyDialog } from './BlockStudyDialog';
import { GraphRechargeCapsule } from './GraphRechargeCapsule';
import { KnowledgeBuilderGraph } from './KnowledgeBuilderGraph';
import '@/styles/knowledge-builder.css';
import '@/styles/project-knowledge-graph.css';

export function ProjectKnowledgeGraph({
  buildId, project, mode = 'panel', onProposal, onLocateStage, onOpenGeneralChat, onOpenBlockChat,
  autoEnterEntryBlock, onEntryAutoEnterHandled, onRebuild,
}: {
  buildId: string;
  project: ProjectLearning;
  mode?: 'panel' | 'workbench';
  onProposal: () => void;
  onLocateStage?: (stageId: string) => void;
  onOpenGeneralChat?: () => void;
  onOpenBlockChat?: (blockId: number, block: AdaptedBlock) => void;
  autoEnterEntryBlock?: boolean;
  onEntryAutoEnterHandled?: () => void;
  onRebuild?: (build: KnowledgeTreeBuildDetail) => void;
}) {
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
  const { blockProgress, pathBlockIds, stageByBlock, targetBlockIds } =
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
  const generalChatAction = onOpenGeneralChat && (
    <button type="button" className="um-agent-button um-project-graph-general-chat"
      aria-label={t('项目全局小宇对话')} title={t('项目全局小宇对话')} onClick={() => {
        if (autoEnterEntryBlock) onEntryAutoEnterHandled?.();
        onOpenGeneralChat();
      }}>
      <ChatCircleText size={16} aria-hidden="true" /><span>{t('项目全局小宇对话')}</span>
    </button>
  );
  if (!tree) return <div className="um-work-project-graph" data-mode={mode}>
    {workbench && <header className="um-project-graph-pending-header">
      <h1 className="um-project-graph-title">{project.name}</h1>{generalChatAction}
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
  const growth = streaming && <span className="um-project-graph-growth" role="status">
    {t('后台生长中 {0}/{1} 块', {
      0: tree.completed_blocks ?? tree.blocks.filter(item => (item.materialization_status ?? 'ready') === 'ready').length,
      1: tree.planned_blocks ?? tree.blocks.length,
    })}
  </span>;
  const pathKey = !!pathBlockIds.size && <p className="um-work-project-graph-key">{t('当前项目路径中的知识块')}</p>;
  const submitScope = showScopeControls && <button type="button" className="um-agent-button um-agent-button-primary"
    disabled={!scopeChanged || !selectedBlocks.size || scope.isPending}
    onClick={() => scope.mutate([...selectedBlocks], { onSuccess: () => {
      setEditingScope(false);
      onProposal();
    } })}>
    {scope.isPending ? t('正在准备学习路径…') : t('查看并确认学习路径')}
  </button>;
  return <div className="um-work-project-graph" data-mode={mode}>
    {!workbench && pathKey}
    <KnowledgeBuilderGraph tree={tree} blockProgress={blockProgress} stageProgress={project.stage_progress} pathBlockIds={pathBlockIds}
      blockRetention={interest ? undefined : retention.data?.blocks} rechargedBlockIds={rechargedBlockIds}
      assessmentDueBlockIds={new Set(retention.data?.assessment_due_block_ids)}
      onRechargeBlock={blockId => openRecharge([blockId])}
      canvasTopSlot={!interest && <GraphRechargeCapsule key={buildId} buildId={buildId} dueBlockIds={retention.data?.due_block_ids ?? []}
        closedBookBlockIds={retention.data?.assessment_due_block_ids}
        request={rechargeRequest} onOpen={openRecharge} onClose={() => setRechargeRequest(undefined)} onComplete={applyRecharge} />}
      headerLeftSlot={workbench ? <h1 className="um-project-graph-title" title={graphTitle}>{graphTitle}</h1> : undefined}
      headerRightSlot={<>{growth}<KnowledgeGraphAdjust tree={tree}
        onBegin={autoEnterEntryBlock ? onEntryAutoEnterHandled : undefined} />{workbench && generalChatAction}</>}
      canvasStatus={canvasStatus}
      autoEnterEntryBlock={autoEnterEntryBlock && !stopped} onEntryAutoEnterHandled={onEntryAutoEnterHandled}
      onPrioritizeBlock={preparing || streaming ? id => priority.mutate(id) : undefined}
      pendingPriorityBlockIds={pendingPriorityIds}
      cardMode={workbench ? showScopeControls ? 'scope' : 'study' : undefined}
      onOpenBlockChat={onOpenBlockChat}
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

export function KnowledgeGraphAdjust({ tree, onBegin }: { tree: KnowledgeTreeBuildDetail; onBegin?: () => void }) {
  const adjustmentId = useId();
  const queryClient = useQueryClient();
  const toggleRef = useRef<HTMLButtonElement>(null);
  const [editing, setEditing] = useState(false);
  const [instruction, setInstruction] = useState('');
  const adjust = useMutation({
    mutationFn: (text: string) => adjustKnowledgeGraph(tree.id, text),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: queryKeys.knowledgeBuilder.detail(tree.id) });
      setInstruction('');
      closeForm();
    },
  });
  function closeForm() {
    setEditing(false);
    toggleRef.current?.focus();
  }
  const canAdjust = tree.status === 'STREAMING' ||
    (tree.status === 'COMPLETED' && tree.requirements?.streaming_cold_start === true);
  if (!canAdjust) return null;

  return <>
    <button type="button" ref={toggleRef} className="um-agent-button um-project-graph-adjust"
      aria-label={t('调整方向')} title={t('调整方向')} aria-expanded={editing} disabled={adjust.isPending}
      aria-controls={editing ? adjustmentId : undefined} onClick={() => {
        if (editing) closeForm();
        else {
          adjust.reset();
          onBegin?.();
          setEditing(true);
        }
      }}>
      <Scissors size={16} aria-hidden="true" /><span>{t('调整方向')}</span>
    </button>
    {editing && <form id={adjustmentId} className="um-project-graph-adjustment" onSubmit={event => {
      event.preventDefault();
      if (instruction.trim() && !adjust.isPending) adjust.mutate(instruction.trim());
    }} onKeyDown={event => {
      if (event.key === 'Escape' && !adjust.isPending) closeForm();
    }}>
      <input aria-label={t('描述要调整的图谱方向')} placeholder={t('描述要调整的图谱方向')}
        value={instruction} maxLength={500} disabled={adjust.isPending}
        onChange={event => setInstruction(event.target.value)} autoFocus />
      <button type="submit" className="um-agent-button um-agent-button-primary" disabled={!instruction.trim() || adjust.isPending}>
        {t(adjust.isPending ? '正在调整…' : '应用调整')}
      </button>
      {adjust.isError && <p role="alert">{normalizeApiError(adjust.error, t('图谱暂时无法调整，请重试。')).message}</p>}
    </form>}
  </>;
}
