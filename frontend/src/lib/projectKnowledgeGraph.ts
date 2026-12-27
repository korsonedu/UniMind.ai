import { skipToken, useQuery } from '@tanstack/react-query';
import type { KnowledgeTreeBuildDetail } from '@/types/knowledgeBuilder';
import { isInterestLearning } from '@/lib/learningPolicy';
import { getBuildRetention, getKnowledgeBuildDetail } from '@/lib/knowledgeBuilderApi';
import type { ProjectLearning } from '@/lib/projectLearning';
import { queryKeys } from '@/lib/queryKeys';

export function useProjectKnowledgeBuild(buildId?: string, poll = true) {
  return useQuery({
    queryKey: queryKeys.knowledgeBuilder.detail(buildId ?? ''),
    queryFn: buildId ? ({ signal }) => getKnowledgeBuildDetail(buildId, signal) : skipToken,
    refetchInterval: ({ state }) => {
      if (!poll) return false;
      const tree = state.data;
      if (tree?.status === 'PENDING' || tree?.status === 'RUNNING') {
        const starting = tree.requirements.streaming_cold_start === true && Date.now() - Date.parse(tree.created_at) < 10_000;
        return starting ? 500 : 2000;
      }
      return tree?.status === 'STREAMING' ? 2000 : false;
    },
  });
}

export function useGraphReview(userId: number | undefined, tree?: KnowledgeTreeBuildDetail) {
  const buildId = tree && !isInterestLearning(tree) ? tree.id : undefined;
  const retention = useQuery({
    queryKey: queryKeys.knowledgeBuilder.retention(userId, buildId ?? ''),
    queryFn: buildId ? ({ signal }) => getBuildRetention(buildId, signal) : skipToken,
    staleTime: 0,
  });
  return { blockRetention: retention.data?.blocks, assessmentDueBlockIds: new Set(retention.data?.assessment_due_block_ids) };
}

export function getProjectGraphState(knowledge: ProjectLearning['knowledge'], stages: ProjectLearning['plan']['stages']) {
  const stageByNode = new Map(stages?.flatMap(stage => stage.knowledge_nodes?.map(id => [id, stage] as const) ?? []));
  const targets = new Set(knowledge?.path?.targets);
  const blockProgress: Record<number, string> = {};
  const stageByBlock = new Map<number, string>();
  const stageTitleByBlock = new Map<number, string>();
  const targetBlockIds = new Set<number>();
  for (const node of knowledge?.nodes ?? []) {
    const stage = stageByNode.get(node.id);
    for (const blockId of node.builder_block_ids ?? []) {
      blockProgress[blockId] = node.block_status?.[blockId] ?? node.learning_status ?? 'unassessed';
      if (stage) {
        stageByBlock.set(blockId, stage.id);
        stageTitleByBlock.set(blockId, stage.title);
      }
      if (targets.has(node.id)) targetBlockIds.add(blockId);
    }
  }
  return { blockProgress, pathBlockIds: new Set(stageByBlock.keys()), stageByBlock, stageTitleByBlock, targetBlockIds };
}
