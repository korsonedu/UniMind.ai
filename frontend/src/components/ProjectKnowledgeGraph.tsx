import { useMemo, useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { ChatCircleText } from '@phosphor-icons/react';
import { t, useLocale } from '@/i18n';
import api from '@/lib/api';
import { normalizeApiError } from '@/lib/apiError';
import { KNOWLEDGE_MICRO_LESSONS_ENABLED } from '@/lib/knowledgeBuilderApi';
import type { AdaptedBlock } from '@/lib/knowledgeBuilderLayout';
import { getProjectGraphState, useProjectKnowledgeBuild } from '@/lib/projectKnowledgeGraph';
import { learningKey, type ProjectLearning } from '@/lib/projectLearning';
import { queryKeys } from '@/lib/queryKeys';
import { useAuthStore } from '@/store/useAuthStore';
import { BlockStudyDialog } from './BlockStudyDialog';
import { KnowledgeBuilderGraph } from './KnowledgeBuilderGraph';
import '@/styles/knowledge-builder.css';
import '@/styles/project-knowledge-graph.css';

export function ProjectKnowledgeGraph({
  buildId, project, mode = 'panel', onProposal, onLocateStage, onOpenGeneralChat, onOpenBlockChat,
}: {
  buildId: string;
  project: ProjectLearning;
  mode?: 'panel' | 'workbench';
  onProposal: () => void;
  onLocateStage?: (stageId: string) => void;
  onOpenGeneralChat?: () => void;
  onOpenBlockChat?: (blockId: number, block: AdaptedBlock) => void;
}) {
  const locale = useLocale();
  const userId = useAuthStore(state => state.user?.id);
  const queryClient = useQueryClient();
  const detailKey = queryKeys.knowledgeBuilder.detail(buildId);
  const detail = useProjectKnowledgeBuild(buildId);
  const knowledge = project.knowledge?.builder?.build_id === buildId ? project.knowledge : undefined;
  const stages = knowledge ? project.plan.stages : undefined;
  const { blockProgress, pathBlockIds, stageByBlock, targetBlockIds } =
    useMemo(() => getProjectGraphState(knowledge, stages), [knowledge, stages]);
  const workbench = mode === 'workbench';
  const canPlan = project.planning_enabled;
  const [editingScope, setEditingScope] = useState(false);
  const showScopeControls = canPlan && (!workbench || editingScope);
  const [selectedBlocks, setSelectedBlocks] = useState(() => targetBlockIds);
  const [study, setStudy] = useState<{ blockId: number; atomId?: number | null }>();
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
  const tree = detail.data;
  const generalChatAction = onOpenGeneralChat && (
    <button type="button" className="um-agent-button um-project-graph-general-chat"
      aria-label={t('项目全局小宇对话')} title={t('项目全局小宇对话')} onClick={onOpenGeneralChat}>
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
    </div> : <p className="um-project-graph-status" role="status">{t('正在读取学科知识结构图谱…')}</p>}
  </div>;

  const block = tree.blocks.find(item => item.id === study?.blockId);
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
    <KnowledgeBuilderGraph tree={tree} blockProgress={blockProgress} pathBlockIds={pathBlockIds}
      headerLeftSlot={workbench ? <h1 className="um-project-graph-title" title={project.name}>{project.name}</h1> : undefined}
      headerRightSlot={workbench ? generalChatAction : undefined}
      cardMode={workbench ? showScopeControls ? 'scope' : 'study' : undefined}
      onOpenBlockChat={onOpenBlockChat}
      selectedBlockIds={showScopeControls ? selectedBlocks : undefined}
      onToggleBlockSelection={showScopeControls && !scope.isPending ? id => setSelectedBlocks(previous => {
        const next = new Set(previous);
        if (next.has(id)) next.delete(id);
        else next.add(id);
        return next;
      }) : undefined}
      onStudyBlock={workbench ? undefined : (blockId, atomId) => setStudy({ blockId, atomId })}
      studyLabel={t(KNOWLEDGE_MICRO_LESSONS_ENABLED ? '微课件' : '资源与任务')}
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
            setSelectedBlocks(targetBlockIds);
            scope.reset();
            setEditingScope(!editingScope);
          }}>{t(editingScope ? '取消调整' : '调整学习范围')}</button>
          {submitScope}
        </div> : submitScope}
        {showScopeControls && scope.isError && <p role="alert">{normalizeApiError(scope.error, t('学习路径暂时无法准备，请重试。')).message}</p>}
      </>}
    </div>}
    {block && <BlockStudyDialog key={`${buildId}:${block.id}`} tree={tree} block={block} project={project} inProjectWorkspace
      initialAtomId={study?.atomId} onClose={() => setStudy(undefined)} onChanged={() => {
        void queryClient.invalidateQueries({ queryKey: detailKey });
        void queryClient.invalidateQueries({ queryKey: ['knowledge-tree-public-assets', userId, buildId] });
      }} />}
  </div>;
}
