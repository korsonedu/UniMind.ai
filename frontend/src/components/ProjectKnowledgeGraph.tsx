import { useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { t, useLocale } from '@/i18n';
import api from '@/lib/api';
import { normalizeApiError } from '@/lib/apiError';
import { getKnowledgeBuildDetail } from '@/lib/knowledgeBuilderApi';
import { learningKey, type ProjectLearning } from '@/lib/projectLearning';
import { queryKeys } from '@/lib/queryKeys';
import { useAuthStore } from '@/store/useAuthStore';
import { BlockStudyDialog } from './BlockStudyDialog';
import { KnowledgeBuilderGraph } from './KnowledgeBuilderGraph';
import '@/styles/knowledge-builder.css';

export function ProjectKnowledgeGraph({ buildId, project, onProposal, onLocateStage }: {
  buildId: string;
  project: ProjectLearning;
  onProposal: () => void;
  onLocateStage: (stageId: string) => void;
}) {
  const locale = useLocale();
  const userId = useAuthStore(state => state.user?.id);
  const queryClient = useQueryClient();
  const detailKey = queryKeys.knowledgeBuilder.detail(buildId);
  const detail = useQuery({ queryKey: detailKey, queryFn: ({ signal }) => getKnowledgeBuildDetail(buildId, signal) });
  const knowledge = project.knowledge;
  const stages = project.plan.stages;
  const { blockProgress, pathBlockIds, stageByBlock, targetBlockIds } = useMemo(() => {
    const stageByNode = new Map(stages?.flatMap(stage => stage.knowledge_nodes?.map(id => [id, stage.id] as const) ?? []));
    const targets = new Set(knowledge?.path?.targets);
    const blockProgress: Record<number, string> = {};
    const stageByBlock = new Map<number, string>();
    const targetBlockIds = new Set<number>();
    for (const node of knowledge?.nodes ?? []) {
      const stageId = stageByNode.get(node.id);
      for (const blockId of node.builder_block_ids ?? []) {
        blockProgress[blockId] = node.learning_status ?? 'unassessed';
        if (stageId) stageByBlock.set(blockId, stageId);
        if (targets.has(node.id)) targetBlockIds.add(blockId);
      }
    }
    return { blockProgress, pathBlockIds: new Set(stageByBlock.keys()), stageByBlock, targetBlockIds };
  }, [knowledge, stages]);
  const [selectedBlocks, setSelectedBlocks] = useState(() => targetBlockIds);
  const [study, setStudy] = useState<{ blockId: number; atomId?: number | null }>();
  const canPlan = project.planning_enabled;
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
  if (!tree) return detail.isError ? <div className="um-work-knowledge-actions" role="alert">
    <p>{t('学科知识结构图谱暂时无法读取。')}</p>
    <button type="button" className="um-agent-button" onClick={() => void detail.refetch()}>{t('重试')}</button>
  </div> : <p role="status">{t('正在读取学科知识结构图谱…')}</p>;

  const block = tree.blocks.find(item => item.id === study?.blockId);
  return <div className="um-work-project-graph">
    {!!pathBlockIds.size && <p className="um-work-project-graph-key">{t('当前项目路径中的知识块')}</p>}
    <KnowledgeBuilderGraph tree={tree} blockProgress={blockProgress} pathBlockIds={pathBlockIds}
      selectedBlockIds={canPlan ? selectedBlocks : undefined}
      onToggleBlockSelection={canPlan && !scope.isPending ? id => setSelectedBlocks(previous => {
        const next = new Set(previous);
        if (next.has(id)) next.delete(id);
        else next.add(id);
        return next;
      }) : undefined}
      onStudyBlock={(blockId, atomId) => setStudy({ blockId, atomId })}
      studyLabel={t('微课件')}
      onLocateBlock={id => {
        const stageId = stageByBlock.get(id);
        if (stageId) onLocateStage(stageId);
      }} />
    {canPlan && <div className="um-work-knowledge-actions um-work-project-graph-scope">
      <span aria-live="polite">{t('已选择 {0} 个目标学习块', { 0: selectedBlocks.size })}</span>
      <button type="button" className="um-agent-button um-agent-button-primary"
        disabled={!scopeChanged || !selectedBlocks.size || scope.isPending}
        onClick={() => scope.mutate([...selectedBlocks], { onSuccess: onProposal })}>
        {scope.isPending ? t('正在准备学习路径…') : t('查看并确认学习路径')}
      </button>
      {scope.isError && <p role="alert">{normalizeApiError(scope.error, t('学习路径暂时无法准备，请重试。')).message}</p>}
    </div>}
    {block && <BlockStudyDialog key={`${buildId}:${block.id}`} tree={tree} block={block} project={project} inProjectWorkspace
      initialAtomId={study?.atomId} onClose={() => setStudy(undefined)} onChanged={() => {
        void queryClient.invalidateQueries({ queryKey: detailKey });
        void queryClient.invalidateQueries({ queryKey: ['knowledge-tree-public-assets', userId, buildId] });
      }} />}
  </div>;
}
