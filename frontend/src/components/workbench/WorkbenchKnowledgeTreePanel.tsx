import { useEffect, useId, useMemo, useRef, useState } from 'react';
import { ArrowUpRight, TreeStructure } from '@phosphor-icons/react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { toast } from 'sonner';
import { t } from '@/i18n';
import { normalizeApiError } from '@/lib/apiError';
import { createMotherTree, getMotherTreeStatus, graftMotherTree, listMotherTrees, resumeMotherTree } from '@/lib/motherTreeApi';
import { learningUrl } from '@/lib/projectLearning';
import { queryKeys } from '@/lib/queryKeys';
import { selectedReadySources } from '@/lib/workbenchApi';
import { useAuthStore } from '@/store/useAuthStore';
import type { CreateMotherTreePayload, GraftMotherTreeResponse, MotherTreeTrackPreference, ProjectMotherTreeSummary } from '@/types/motherTree';
import type { ProjectSourceSummary } from '@/types/workbench';

const POLL_DELAY = 2500;
const trackChoices = [
  { value: 'auto', label: '自动（推荐）' },
  { value: 'fast', label: '快速通道' },
  { value: 'full', label: '完整母树' },
] as const;
const trackLabels = {
  auto: '自动',
  fast: '快速通道',
  full: '完整母树',
  ungrounded: '通用主题',
  canonical: '标准母树',
} as const;
const stageLabels: Record<string, string> = {
  archetype_dispatch: '正在准备构建',
  outline_and_atoms: '资料目录归并、细点抽取与溯源',
  atom_edges: '前置关系裁决',
  kernel_clustering: '多信号核聚块与修补',
  interblock_graph: '块间关系编排',
  intrablock_steps_and_interfaces: '学习步骤与块间接口编排',
  publication: '正在发布',
  completed: '发布完成',
};

const isBuilding = ({ status }: ProjectMotherTreeSummary) => status === 'PENDING' || status === 'RUNNING';

function graftFeedback(result: GraftMotherTreeResponse) {
  return [
    t('为 {0} 个已有细点补充证据', { 0: result.matched_atoms_count }),
    t('新增 {0} 个细点', { 0: result.grafted_atoms_count }),
    t('新增 {0} 个学习块', { 0: result.grafted_blocks_count }),
  ].join(' · ');
}

export function WorkbenchKnowledgeTreePanel({ projectId, projectTitle, selected }: {
  projectId: number;
  projectTitle?: string;
  selected: ProjectSourceSummary[];
}) {
  const id = useId();
  const client = useQueryClient();
  const userId = useAuthStore(state => state.user?.id);
  const key = useMemo(() => ['workbench', projectId, 'mother-trees'] as const, [projectId]);
  const list = useQuery({ queryKey: key, queryFn: ({ signal }) => listMotherTrees(projectId, signal) });
  const ready = selectedReadySources(selected);
  const sourceIds = ready.map(source => source.id);
  const words = ready.reduce((total, source) => total + source.word_count, 0);
  const units = ready.reduce((total, source) => total + source.unit_count, 0);
  const recommendedTrack = ready.length <= 2 && words <= 25_000 ? 'fast' : 'full';
  const [draft, setDraft] = useState<string | null>(null);
  const [track, setTrack] = useState<MotherTreeTrackPreference>('auto');
  const subject = draft ?? (projectTitle?.trim() || ready[0]?.title.trim() || '').slice(0, 200);
  const hasActiveBuilds = list.data?.some(isBuilding) ?? false;
  const [pollError, setPollError] = useState(false);
  const pollTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    if (!hasActiveBuilds) return;
    const controller = new AbortController();
    const poll = async () => {
      const active = client.getQueryData<ProjectMotherTreeSummary[]>(key)?.filter(isBuilding);
      if (!active?.length) return;
      const results = await Promise.allSettled(active.map(row => getMotherTreeStatus(row.id, controller.signal)));
      if (controller.signal.aborted) return;
      const updates = new Map(results.flatMap(result => result.status === 'fulfilled' ? [[result.value.id, result.value] as const] : []));
      client.setQueryData<ProjectMotherTreeSummary[]>(key, rows => rows?.map(row => updates.get(row.id) ?? row));
      setPollError(results.some(result => result.status === 'rejected'));
      pollTimer.current = setTimeout(poll, POLL_DELAY);
    };
    pollTimer.current = setTimeout(poll, POLL_DELAY);
    return () => {
      controller.abort();
      if (pollTimer.current !== null) clearTimeout(pollTimer.current);
      pollTimer.current = null;
    };
  }, [client, hasActiveBuilds, key]);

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

  return <section className="um-wb-mother-tree" aria-labelledby={`${id}-heading`}>
    <h3 id={`${id}-heading`}><TreeStructure size={18} weight="duotone" aria-hidden="true" />{t('知识母树')}</h3>
    <form onSubmit={event => {
      event.preventDefault();
      if (subject.trim() && !create.isPending) {
        create.mutate({ subject: subject.trim(), project_id: projectId, source_ids: sourceIds, build_track: track });
      }
    }}>
      <label htmlFor={`${id}-subject`}>{t('母树主题')}</label>
      <input id={`${id}-subject`} className="um-wb-studio-input" maxLength={200} value={subject}
        onChange={event => setDraft(event.target.value)} />
      <fieldset className="um-wb-mother-tree-tracks">
        <legend className="sr-only">{t('构建通道')}</legend>
        {trackChoices.map(({ value, label }) => <label key={value}>
          <input type="radio" name={`${id}-track`} value={value} checked={track === value} onChange={() => setTrack(value)} />
          <span>{t(label)}</span>
        </label>)}
      </fieldset>
      {ready.length ? <p className="um-wb-muted">
        {t('已选 {0} 份资料 · {1} 字', { 0: ready.length, 1: words.toLocaleString() })}
        {units > 0 && t(' · {0} 个内容单元', { 0: units })}
        <br />{t(recommendedTrack === 'fast' ? '推荐快速通道（约 15–30 秒）' : '推荐完整母树（六阶段深度构建）')}
      </p> : <p className="um-wb-muted">{t('勾选左侧资料即可基于资料构树；也可不选资料直接生成通用主题树')}</p>}
      <button className="um-agent-button um-agent-button-primary" type="submit" disabled={!subject.trim() || create.isPending}>
        {t(create.isPending ? '正在创建…' : '构建知识母树')}
      </button>
    </form>
    {list.isPending && <p className="um-wb-muted" role="status">{t('正在读取知识母树…')}</p>}
    {list.isError && <button className="um-agent-button" type="button" onClick={() => void list.refetch()}>
      {t('知识母树读取失败，重试')}
    </button>}
    {pollError && hasActiveBuilds && <p className="um-wb-muted" role="status">{t('暂时无法更新构建进度，正在等待下次查询。')}</p>}
    {!!list.data?.length && <ul className="um-wb-mother-tree-list">
      {list.data.map(tree => {
        const grafting = graft.isPending && graft.variables.buildId === tree.id;
        const resuming = resume.isPending && resume.variables === tree.id;
        const newSourceIds = tree.status === 'COMPLETED'
          ? sourceIds.filter(sourceId => !tree.source_ids.includes(sourceId))
          : [];
        return <li className="um-wb-mother-tree-card" key={tree.id}>
          <strong>{tree.subject}</strong>
          <div className="um-wb-mother-tree-badges">
            {tree.grounding_mode === 'source_grounded' && <span>{t('资料驱动')}</span>}
            <span>{t(trackLabels[tree.build_track])}</span>
          </div>
          {isBuilding(tree) && <p className="um-wb-studio-status" role="status">
            {t(tree.status === 'PENDING' ? '等待构建' : stageLabels[tree.current_stage] ?? '正在构建…')}
          </p>}
          {tree.status === 'FAILED' && <div className="um-wb-note-editor">
            <p className="um-wb-error" role="alert">{tree.error_message || t('知识母树构建失败')}</p>
            {tree.can_resume && <button className="um-agent-button" type="button"
              disabled={resume.isPending} onClick={() => resume.mutate(tree.id)}>
              {t(resuming ? '正在续建…' : '断点续建')}
            </button>}
          </div>}
          {tree.status === 'COMPLETED' && <>
            <p className="um-wb-muted">{[
              tree.stats.block_count !== undefined && t('{0} 个块', { 0: tree.stats.block_count }),
              tree.stats.atom_count !== undefined && t('{0} 个细点', { 0: tree.stats.atom_count }),
              t('已纳入 {0} 份资料', { 0: tree.source_ids.length }),
            ].filter(Boolean).join(' · ')}</p>
            <div className="um-wb-studio-tools">
              <Link className="um-agent-button" to={learningUrl(`/xiaoyu/knowledge-builder/${encodeURIComponent(tree.id)}`, projectId)}>
                {t('打开图谱')}<ArrowUpRight size={14} aria-hidden="true" />
              </Link>
              {!!newSourceIds.length && <button className="um-agent-button um-wb-mother-tree-graft" type="button"
                disabled={graft.isPending} onClick={() => graft.mutate({ buildId: tree.id, newSourceIds })}>
                {grafting ? t('正在增量更新…') : t('检测到 {0} 份新资料 · 增量嫁接更新', { 0: newSourceIds.length })}
              </button>}
            </div>
          </>}
        </li>;
      })}
    </ul>}
  </section>;
}
