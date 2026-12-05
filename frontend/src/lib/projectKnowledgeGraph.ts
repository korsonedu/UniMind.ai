import { skipToken, useQuery } from '@tanstack/react-query';
import { getKnowledgeBuildDetail } from '@/lib/knowledgeBuilderApi';
import type { ProjectLearning } from '@/lib/projectLearning';
import { queryKeys } from '@/lib/queryKeys';

export function useProjectKnowledgeBuild(buildId?: string) {
  return useQuery({
    queryKey: queryKeys.knowledgeBuilder.detail(buildId ?? ''),
    queryFn: buildId ? ({ signal }) => getKnowledgeBuildDetail(buildId, signal) : skipToken,
  });
}

export function getProjectGraphState(knowledge: ProjectLearning['knowledge'], stages: ProjectLearning['plan']['stages']) {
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
}
