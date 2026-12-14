import { useEffect, useMemo, useRef, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { toast } from 'sonner';
import { t } from '@/i18n';
import { normalizeApiError } from '@/lib/apiError';
import { cancelKnowledgeBuild } from '@/lib/knowledgeBuilderApi';
import { createMotherTree, getMotherTreeStatus, graftMotherTree, listMotherTrees, resumeMotherTree } from '@/lib/motherTreeApi';
import { learningKey, type ProjectLearning } from '@/lib/projectLearning';
import { queryKeys } from '@/lib/queryKeys';
import { useAuthStore } from '@/store/useAuthStore';
import type { CreateMotherTreePayload, GraftMotherTreeResponse, ProjectMotherTreeSummary } from '@/types/motherTree';

const POLL_DELAY = 2500;

export function workbenchMotherTreesQuery(projectId: number) {
  return {
    queryKey: ['workbench', projectId, 'mother-trees'] as const,
    queryFn: ({ signal }: { signal: AbortSignal }) => listMotherTrees(projectId, signal),
  };
}

export function workbenchGraphBuildId(project?: ProjectLearning, trees?: ProjectMotherTreeSummary[], preferConversation = false) {
  const projectBuild = project?.knowledge?.builder?.build_id;
  if (preferConversation && projectBuild) return projectBuild;
  const current = trees?.find(tree => tree.id === projectBuild);
  return trees?.find(tree =>
    (!current || tree.id === current.id || tree.created_at > current.created_at) &&
    (tree.status === 'STREAMING'
      || (tree.requirements.streaming_cold_start === true && isBuildingMotherTree(tree))))?.id
    ?? projectBuild ?? trees?.find(tree => tree.status === 'COMPLETED')?.id;
}

export const isBuildingMotherTree = ({ status }: ProjectMotherTreeSummary) =>
  status === 'PENDING' || status === 'RUNNING' || status === 'STREAMING';

export const isStoppedMotherTree = ({ status }: ProjectMotherTreeSummary) =>
  status === 'FAILED' || status === 'PAUSED' || status === 'CANCELLED';

function graftFeedback(result: GraftMotherTreeResponse) {
  return [
    t('为 {0} 个已有细点补充证据', { 0: result.matched_atoms_count }),
    t('新增 {0} 个细点', { 0: result.grafted_atoms_count }),
    t('新增 {0} 个学习块', { 0: result.grafted_blocks_count }),
  ].join(' · ');
}

export function useWorkbenchMotherTrees(projectId: number) {
  const client = useQueryClient();
  const userId = useAuthStore(state => state.user?.id);
  const query = useMemo(() => workbenchMotherTreesQuery(projectId), [projectId]);
  const key = query.queryKey;
  const list = useQuery({ ...query, enabled: projectId > 0 });
  const hasActiveBuilds = list.data?.some(isBuildingMotherTree) ?? false;
  const [pollError, setPollError] = useState(false);
  const pollTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    if (!hasActiveBuilds) return;
    const controller = new AbortController();
    const poll = async () => {
      const active = client.getQueryData<ProjectMotherTreeSummary[]>(key)?.filter(isBuildingMotherTree);
      if (!active?.length) return;
      const requested = new Map(active.map(row => [row.id, row] as const));
      const results = await Promise.allSettled(active.map(row => getMotherTreeStatus(row.id, controller.signal)));
      if (controller.signal.aborted) return;
      const updates = new Map(results.flatMap(result => result.status === 'fulfilled' ? [[result.value.id, result.value] as const] : []));
      client.setQueryData<ProjectMotherTreeSummary[]>(key, rows => rows?.map(row =>
        requested.get(row.id) === row ? updates.get(row.id) ?? row : row));
      if ([...updates.values()].some(row =>
        row.status !== requested.get(row.id)?.status && (row.status === 'STREAMING' || row.status === 'COMPLETED'))) {
        void client.invalidateQueries({ queryKey: learningKey(userId, projectId) }, { cancelRefetch: false });
      }
      setPollError(results.some(result => result.status === 'rejected'));
      pollTimer.current = setTimeout(poll, POLL_DELAY);
    };
    pollTimer.current = setTimeout(poll, POLL_DELAY);
    return () => {
      controller.abort();
      if (pollTimer.current !== null) clearTimeout(pollTimer.current);
      pollTimer.current = null;
    };
  }, [client, hasActiveBuilds, key, projectId, userId]);

  const updateTree = async (tree: ProjectMotherTreeSummary) => {
    await client.cancelQueries({ queryKey: key, exact: true });
    client.setQueryData<ProjectMotherTreeSummary[]>(key, rows => rows?.some(row => row.id === tree.id)
      ? rows.map(row => row.id === tree.id ? tree : row)
      : [tree, ...(rows ?? [])]);
  };
  const reportError = (cause: unknown, fallback: string) => toast.error(normalizeApiError(cause, t(fallback)).message);
  const create = useMutation({
    mutationFn: (payload: CreateMotherTreePayload) => createMotherTree(payload),
    onSuccess: updateTree,
    onError: cause => reportError(cause, '知识母树创建失败，请重试。'),
  });
  const resume = useMutation({
    mutationFn: (buildId: string) => resumeMotherTree(buildId),
    onSuccess: updateTree,
    onError: cause => reportError(cause, '知识母树续建失败，请重试。'),
  });
  const cancel = useMutation({
    mutationFn: cancelKnowledgeBuild,
    onSuccess: updateTree,
    onError: cause => reportError(cause, '知识母树取消失败，请重试。'),
  });
  const graft = useMutation({
    mutationFn: ({ buildId, newSourceIds }: { buildId: string; newSourceIds: string[] }) =>
      graftMotherTree(buildId, { source_ids: newSourceIds }),
    onSuccess: async (result) => {
      await client.cancelQueries({ queryKey: key, exact: true });
      client.setQueryData<ProjectMotherTreeSummary[]>(key, rows => rows?.map(row => row.id === result.build_id
        ? { ...row, source_ids: [...new Set([...row.source_ids, ...result.updated_source_ids])] }
        : row));
      toast.success(graftFeedback(result));
      await Promise.all([
        client.invalidateQueries({ queryKey: key, exact: true }),
        client.invalidateQueries({ queryKey: queryKeys.knowledgeBuilder.list(userId) }),
        client.invalidateQueries({ queryKey: queryKeys.knowledgeBuilder.detail(result.build_id) }),
        client.invalidateQueries({ queryKey: queryKeys.knowledgeBuilder.status(result.build_id) }),
        client.invalidateQueries({ queryKey: ['knowledge-tree-sources', userId, result.build_id] }),
        client.invalidateQueries({ queryKey: ['knowledge-block-resources', userId, result.build_id] }),
        client.invalidateQueries({ queryKey: ['knowledge-block-resources-full', userId, result.build_id] }),
        client.invalidateQueries({ queryKey: ['knowledge-atom-micro-lesson', userId, result.build_id] }),
      ]);
    },
    onError: cause => reportError(cause, '知识母树增量更新失败，请重试。'),
  });

  return { list, hasActiveBuilds, pollError, create, resume, cancel, graft };
}
