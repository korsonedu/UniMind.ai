import { t, useLocale } from '@/i18n';
import { useEffect, useMemo, useState } from 'react';
import { Link, Navigate, useNavigate, useParams, useSearchParams } from 'react-router-dom';
import { useMutation, useMutationState, useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowClockwise, Path, Plus, Spinner, TreeStructure } from '@phosphor-icons/react';
import { useAuthStore } from '@/store/useAuthStore';
import { queryKeys } from '@/lib/queryKeys';
import {
  cancelKnowledgeBuild,
  createKnowledgeBuild,
  getKnowledgeBuildStatus,
  listKnowledgeBuilds,
  prioritizeBlock,
  resumeKnowledgeBuild,
} from '@/lib/knowledgeBuilderApi';
import {
  BUILD_STAGE_LABELS, BUILD_STOP_LABELS,
  type BaselineLevel, type BuildStatus, type BuildSummary, type IntentMode, type KnowledgeTreeBuildDetail,
} from '@/types/knowledgeBuilder';
import { KnowledgeBuildProgress } from '@/components/KnowledgeBuildProgress';
import { KnowledgeColdStartAnchors } from '@/components/ProjectKnowledgeIntake';
import { ProjectBlockGrowthStatus } from '@/components/ProjectBlockChatHeader';
import { KnowledgeGraphAdjust } from '@/components/ProjectKnowledgeGraph';
import { useXiaoYuChat } from '@/pages/xiaoyu/xiaoYuChatContext';
import api from '@/lib/api';
import { normalizeApiError } from '@/lib/apiError';
import { getProjectGraphState, useGraphReview, useProjectKnowledgeBuild } from '@/lib/projectKnowledgeGraph';
import { learningKey, learningUrl, useProjectLearning, type ProjectLearning } from '@/lib/projectLearning';
import { KnowledgeBuilderGraph } from '@/components/KnowledgeBuilderGraph';
import { BlockStudyDialog } from '@/components/BlockStudyDialog';
import { TreePublicAssetModal } from '@/components/TreePublicAssetModal';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { AppleSelect } from '@/components/ui/apple-select';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import '../styles/knowledge-builder.css';

const STATUS_LABEL: Record<BuildStatus, string> = {
  PENDING: '等待中',
  RUNNING: '构建中',
  STREAMING: '知识块生长中',
  COMPLETED: '已完成',
  FAILED: '失败',
  PAUSED: '已暂停',
  CANCELLED: '已取消',
};

const isBuilding = (status?: BuildStatus) => status === 'PENDING' || status === 'RUNNING' || status === 'STREAMING';
const priorityMutationKey = ['standalone-graph-prioritize'];

function extractApiError(error: unknown): string {
  if (typeof error === 'object' && error !== null && 'response' in error) {
    const resp = (error as { response?: { data?: Record<string, unknown> } }).response;
    const data = resp?.data;
    if (data && typeof data.detail === 'string') return data.detail;
    if (data && Array.isArray(data.subject) && typeof data.subject[0] === 'string') {
      return data.subject[0];
    }
    if (data && typeof data.error === 'string') return data.error;
  }
  if (error instanceof Error && error.message) return error.message;
  return t('请求失败，请稍后重试。');
}

export default function KnowledgeBuilder() {
  useLocale();
  const { buildId: paramBuildId } = useParams<{ buildId?: string }>();
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const projectTab = searchParams.get('tab') === 'project';
  const { chat, openingProject } = useXiaoYuChat();
  const [studyBlockId, setStudyBlockId] = useState<number | null>(null);
  const [studyAtomId, setStudyAtomId] = useState<number | null>(null);
  const [publicAssetsBuildId, setPublicAssetsBuildId] = useState<string | null>(null);
  const queryClient = useQueryClient();
  const userId = useAuthStore(s => s.user?.id);

  const projectQuery = useProjectLearning(chat.projectId);
  const [planning, setPlanning] = useState(false);
  const [planningError, setPlanningError] = useState('');
  const [createOpen, setCreateOpen] = useState(searchParams.get('create') === '1');
  const [newSubject, setNewSubject] = useState(searchParams.get('subject') || '');
  const [intent, setIntent] = useState<IntentMode>('quick_concept');
  const [baseline, setBaseline] = useState<BaselineLevel>('beginner');
  const [customNote, setCustomNote] = useState('');
  const [formError, setFormError] = useState<string | null>(null);

  const listQuery = useQuery({
    queryKey: queryKeys.knowledgeBuilder.list(userId),
    queryFn: ({ signal }) => listKnowledgeBuilds(signal),
  });

  const builds = useMemo(() => listQuery.data ?? [], [listQuery.data]);

  const defaultBuildId = useMemo(() => {
    const completed = builds.find(b => b.status === 'COMPLETED');
    return completed?.id ?? builds[0]?.id ?? null;
  }, [builds]);

  useEffect(() => {
    if (!projectTab && !paramBuildId && defaultBuildId) {
      navigate({ pathname: `/xiaoyu/knowledge-builder/${encodeURIComponent(defaultBuildId)}`, search: searchParams.toString() }, { replace: true });
    }
  }, [paramBuildId, defaultBuildId, navigate, projectTab, searchParams]);

  const activeBuildId = paramBuildId ?? defaultBuildId;
  const [selection, setSelection] = useState<{ buildId: string | null; blocks: Set<number> }>(() => ({
    buildId: activeBuildId,
    blocks: new Set(),
  }));
  if (selection.buildId !== activeBuildId) {
    setSelection({ buildId: activeBuildId, blocks: new Set() });
  }
  const selectedBlocks = selection.blocks;

  const selectedFromList = useMemo(
    () => (activeBuildId ? builds.find(b => b.id === activeBuildId) ?? null : null),
    [activeBuildId, builds]
  );

  const updateBuildStatus = async (build: BuildSummary) => {
    const statusKey = queryKeys.knowledgeBuilder.status(build.id);
    await queryClient.cancelQueries({ queryKey: statusKey });
    queryClient.setQueryData(statusKey, build);
    queryClient.setQueryData<KnowledgeTreeBuildDetail>(queryKeys.knowledgeBuilder.detail(build.id),
      tree => tree && { ...tree, ...build });
    void queryClient.invalidateQueries({ queryKey: queryKeys.knowledgeBuilder.list(userId) });
  };
  const resumeMutation = useMutation({ mutationFn: resumeKnowledgeBuild, onSuccess: updateBuildStatus });
  const cancelMutation = useMutation({ mutationFn: cancelKnowledgeBuild, onSuccess: updateBuildStatus });

  const shouldPollStatus = Boolean(
    activeBuildId &&
      (resumeMutation.variables === activeBuildId ||
        !selectedFromList ||
        (isBuilding(selectedFromList.status) && selectedFromList.requirements.streaming_cold_start !== true))
  );

  const statusQuery = useQuery({
    queryKey: queryKeys.knowledgeBuilder.status(activeBuildId ?? ''),
    queryFn: ({ signal }) => getKnowledgeBuildStatus(activeBuildId!, signal),
    enabled: shouldPollStatus,
    refetchInterval: query => {
      const status = query.state.data?.status ?? selectedFromList?.status;
      return isBuilding(status) ? 3000 : false;
    },
  });

  const summary = statusQuery.data ?? selectedFromList;
  const streamingBuild = summary?.requirements.streaming_cold_start === true;
  const detailEnabled = Boolean(activeBuildId && (summary?.status === 'COMPLETED' ||
    summary?.status === 'STREAMING' || (streamingBuild && isBuilding(summary?.status))));
  const detailQuery = useProjectKnowledgeBuild(detailEnabled ? activeBuildId ?? undefined : undefined);
  const review = useGraphReview(userId, projectTab ? undefined : detailQuery.data);
  const effectiveSummary = (detailEnabled ? detailQuery.data : undefined) ?? summary;
  const currentStageLabel = BUILD_STAGE_LABELS.get(effectiveSummary?.current_stage ?? '');

  useEffect(() => {
    if (!activeBuildId) return;
    if (effectiveSummary?.status === 'COMPLETED' && selectedFromList?.status !== 'COMPLETED') {
      void queryClient.invalidateQueries({ queryKey: queryKeys.knowledgeBuilder.list(userId) });
      void queryClient.invalidateQueries({ queryKey: queryKeys.knowledgeBuilder.detail(activeBuildId) });
    }
  }, [activeBuildId, effectiveSummary?.status, queryClient, selectedFromList?.status, userId]);

  const priorityMutation = useMutation({
    mutationKey: priorityMutationKey,
    mutationFn: ({ buildId, blockId }: { buildId: string; blockId: number }) => prioritizeBlock(buildId, blockId),
    onSettled: (_data, _error, { buildId }) =>
      queryClient.invalidateQueries({ queryKey: queryKeys.knowledgeBuilder.detail(buildId) }),
  });
  const pendingPriorityIds = useMutationState({
    filters: { mutationKey: priorityMutationKey, status: 'pending' },
    select: mutation => mutation.state.variables as { buildId: string; blockId: number },
  });

  const createMutation = useMutation({
    mutationFn: createKnowledgeBuild,
    onSuccess: created => {
      setCreateOpen(false);
      setNewSubject('');
      setIntent('quick_concept');
      setBaseline('beginner');
      setCustomNote('');
      setFormError(null);
      queryClient.setQueryData(queryKeys.knowledgeBuilder.status(created.id), created);
      void queryClient.invalidateQueries({ queryKey: queryKeys.knowledgeBuilder.list(userId) });
      const params = new URLSearchParams(searchParams); params.delete('create'); params.delete('subject');
      navigate({ pathname: `/xiaoyu/knowledge-builder/${encodeURIComponent(created.id)}`, search: params.toString() });
    },
    onError: err => {
      setFormError(extractApiError(err));
    },
  });

  const submitBuild = () => {
    const subject = newSubject.trim();
    if (!subject || createMutation.isPending) return;
    setFormError(null);
    createMutation.mutate({
      subject,
      intent_mode: intent,
      baseline_level: baseline,
      ...(customNote.trim() ? { custom_note: customNote.trim() } : {}),
    });
  };

  const resumeError = resumeMutation.variables === effectiveSummary?.id && resumeMutation.isError
    ? <p role="alert">{extractApiError(resumeMutation.error)}</p> : null;
  const cancelError = cancelMutation.variables === effectiveSummary?.id && cancelMutation.isError
    ? <p role="alert">{extractApiError(cancelMutation.error)}</p> : null;
  const resumeButton = effectiveSummary?.can_resume ? (
    <Button
      type="button"
      disabled={resumeMutation.isPending || cancelMutation.isPending}
      onClick={() => resumeMutation.mutate(effectiveSummary.id)}
    >
      {t('继续构建')}
    </Button>
  ) : null;
  const cancelButton = effectiveSummary ? (
    <Button type="button" variant="outline" disabled={cancelMutation.isPending || resumeMutation.isPending}
      onClick={() => cancelMutation.mutate(effectiveSummary.id)}>
      {t('取消构建')}
    </Button>
  ) : null;

  const buildPicker = (
    <div className="kb-subject-picker">
      <AppleSelect
        ariaLabel={t('选择知识结构图谱')}
        className="kb-subject-select"
        value={activeBuildId ?? ''}
        options={
          builds.length === 0 && effectiveSummary
            ? [
                {
                  value: effectiveSummary.id,
                  label: effectiveSummary.subject,
                  badge: effectiveSummary.status !== 'COMPLETED' ? t(STATUS_LABEL[effectiveSummary.status]) : undefined,
                },
              ]
            : builds.map(b => ({
                value: b.id,
                label: b.subject,
                badge: b.status !== 'COMPLETED' ? t(STATUS_LABEL[b.status]) : undefined,
              }))
        }
        footerActions={[
          {
            label: t('新建学科…'),
            icon: <Plus size={14} weight="bold" />,
            onSelect: () => {
              setFormError(null);
              setCreateOpen(true);
            },
          },
          ...(detailQuery.data
            ? [
                {
                  label: t('📚 主线资料与切片对齐…'),
                  onSelect: () => setPublicAssetsBuildId(detailQuery.data!.id),
                },
              ]
            : []),
        ]}
        onValueChange={nextId => {
          if (nextId) {
            navigate({ pathname: `/xiaoyu/knowledge-builder/${encodeURIComponent(nextId)}`, search: searchParams.toString() });
          }
        }}
      />
    </div>
  );

  const createLabel = t('新建学科');
  const createButton = (
    <button
      type="button"
      className="kb-create-btn"
      aria-label={createLabel}
      title={createLabel}
      onClick={() => {
        setFormError(null);
        setCreateOpen(true);
      }}
    >
      <Plus size={14} weight="bold" aria-hidden="true" />
      <span>{createLabel}</span>
    </button>
  );

  const createModal = (
    <Dialog open={createOpen} onOpenChange={setCreateOpen}>
      <DialogContent className="sm:max-w-[900px] max-h-[90dvh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle>{t('新建知识结构图谱')}</DialogTitle>
          <DialogDescription>
            {t('选好学习目标和已有基础，即可开始。')}
          </DialogDescription>
        </DialogHeader>

        <form className="space-y-4" onSubmit={event => { event.preventDefault(); submitBuild(); }}>
          <div className="space-y-1.5">
            <label htmlFor="kb-new-subject" className="text-sm font-medium text-foreground">
              {t('学科 / 科目名称')}
            </label>
            <Input
              id="kb-new-subject"
              disabled={createMutation.isPending}
              value={newSubject}
              onChange={e => setNewSubject(e.target.value)}
              placeholder={t('例如：公司理财 · 资本结构 / 基金从业《私募股权》')}
              maxLength={200}
              autoFocus
            />
          </div>

          <KnowledgeColdStartAnchors intent={intent} baseline={baseline} onIntentChange={setIntent}
            onBaselineChange={setBaseline} disabled={createMutation.isPending} />
          <div className="space-y-1.5">
            <label htmlFor="kb-new-note" className="text-sm font-medium text-foreground">
              {t('补充范围')}
            </label>
            <Input id="kb-new-note" value={customNote} onChange={event => setCustomNote(event.target.value)}
              maxLength={200} disabled={createMutation.isPending}
              placeholder={t('可选：补充具体范围，如“只看第 3–5 章”')} />
          </div>

          {formError && (
            <p className="text-sm text-destructive" role="alert">
              {formError}
            </p>
          )}

          <Button type="submit" disabled={createMutation.isPending || !newSubject.trim()}>
            {t('3 秒开局 →')}
          </Button>
        </form>
      </DialogContent>
    </Dialog>
  );

  const subjectViewLabel = t('学科知识结构图谱');
  const projectViewLabel = t('小宇项目知识路径');
  const workspaceTabs = (
    <nav className="kb-workspace-tabs" aria-label={t('知识结构视图')} role="tablist">
      <button
        type="button"
        role="tab"
        aria-label={subjectViewLabel}
        aria-selected={!projectTab}
        title={subjectViewLabel}
        onClick={() => setSearchParams(previous => {
          const next = new URLSearchParams(previous);
          next.delete('tab');
          return next;
        })}
      >
        <TreeStructure size={16} aria-hidden="true" />
        <span>{subjectViewLabel}</span>
      </button>
      <button
        type="button"
        role="tab"
        aria-label={projectViewLabel}
        aria-selected={projectTab}
        title={projectViewLabel}
        onClick={() => setSearchParams(previous => {
          const next = new URLSearchParams(previous);
          next.set('tab', 'project');
          return next;
        })}
      >
        <Path size={16} aria-hidden="true" />
        <span>{projectViewLabel}</span>
      </button>
    </nav>
  );

  if (projectTab) {
    const params = new URLSearchParams(searchParams);
    params.delete('tab');
    params.set('learning_view', 'knowledge');
    return <Navigate to={`/xiaoyu?${params}`} replace />;
  }

  const complete = effectiveSummary?.status === 'COMPLETED';
  if (detailQuery.data && (complete || (isBuilding(effectiveSummary?.status) && detailQuery.data.blocks.length > 0))) {
    const project = projectQuery.data;
    const matchesPath = project?.knowledge?.builder?.build_id === detailQuery.data.id;
    return (
      <div className="kb-unified-workspace">
        <KnowledgeBuilderGraph
          key={detailQuery.data.id}
          tree={detailQuery.data}
          headerLeftSlot={<div className="kb-page-heading">{workspaceTabs}{buildPicker}</div>}
          headerRightSlot={<>
            <ProjectBlockGrowthStatus tree={detailQuery.data} />
            <KnowledgeGraphAdjust key={detailQuery.data.id} tree={detailQuery.data} onRebuilt={id => {
              navigate({ pathname: `/xiaoyu/knowledge-builder/${encodeURIComponent(id)}`, search: searchParams.toString() });
            }} onBegin={() => {
              setSelection({ buildId: activeBuildId, blocks: new Set() });
            }} />
            {createButton}
          </>}
          onPrioritizeBlock={id => priorityMutation.mutate({ buildId: detailQuery.data.id, blockId: id })}
          pendingPriorityBlockIds={new Set(pendingPriorityIds.filter(item => item.buildId === detailQuery.data.id).map(item => item.blockId))}
          blockProgress={matchesPath ? getProjectGraphState(project?.knowledge, undefined).blockProgress : undefined}
          stageProgress={matchesPath || project?.project_id === detailQuery.data.project_id ? project?.stage_progress : undefined}
          {...review}
          selectedBlockIds={complete ? selectedBlocks : undefined}
          onToggleBlockSelection={complete ? id => setSelection(current => {
            const blocks = new Set(current.blocks);
            if (blocks.has(id)) blocks.delete(id);
            else blocks.add(id);
            return { buildId: activeBuildId, blocks };
          }) : undefined}
          onStudyBlock={(blockId, atomId = null) => {
            setStudyBlockId(blockId);
            setStudyAtomId(atomId ?? null);
          }}
        />
        {priorityMutation.isError && priorityMutation.variables?.buildId === detailQuery.data.id && (
          <p className="kb-status" role="alert">{t('知识块暂时无法优先生成，请重试。')}</p>
        )}
        {complete && selectedBlocks.size > 0 && (
          <div className="kb-selection-dock" role="region" aria-label={t('已选知识块操作')}>
            <span aria-live="polite">{t('已选择 {0} 个目标学习块', { 0: selectedBlocks.size })}</span>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              disabled={planning}
              onClick={() => setSelection({ buildId: activeBuildId, blocks: new Set() })}
            >
              {t('清空')}
            </Button>
            <Button
              type="button"
              size="sm"
              disabled={openingProject || planning || !projectQuery.data?.planning_enabled}
              onClick={async () => {
                if (!chat.projectId || !projectQuery.data) return;
                setPlanning(true);
                setPlanningError('');
                try {
                  const { data } = await api.post<ProjectLearning>(`/ai/projects/${chat.projectId}/learning/knowledge/`, {
                    action: 'from_build',
                    build_id: detailQuery.data.id,
                    block_ids: [...selectedBlocks],
                    revision: projectQuery.data.revision,
                    depth: 'apply',
                  });
                  await queryClient.invalidateQueries({ queryKey: learningKey(userId, chat.projectId) });
                  await queryClient.invalidateQueries({ queryKey: ['learning-knowledge-maps', userId, chat.projectId] });
                  navigate(learningUrl('/xiaoyu?learning_view=proposal', data.project_id, chat.conversationId || undefined));
                } catch (error) {
                  setPlanningError(normalizeApiError(error, t('学习路径暂时无法准备，请重试。')).message);
                  void projectQuery.refetch();
                } finally {
                  setPlanning(false);
                }
              }}
            >
              {planning ? t('正在准备学习路径…') : t('带回小宇确认学习路径')}
            </Button>
            {!projectQuery.data?.planning_enabled && (
              <Link to="/xiaoyu?new=project&planning=1" className="text-xs underline">
                {t('需先新建规划项目')}
              </Link>
            )}
            {planningError && <span role="alert" className="text-xs text-destructive">{planningError}</span>}
          </div>
        )}
        {detailQuery.data.blocks.filter(block => block.id === studyBlockId).map(block => <BlockStudyDialog
          key={`${detailQuery.data.id}:${block.id}`} tree={detailQuery.data} block={block}
          project={projectQuery.data}
          initialAtomId={studyAtomId}
          onClose={() => {
            setStudyBlockId(null);
            setStudyAtomId(null);
          }}
          onChanged={() => {
            void queryClient.invalidateQueries({ queryKey: queryKeys.knowledgeBuilder.detail(detailQuery.data.id) });
            void queryClient.invalidateQueries({ queryKey: queryKeys.knowledgeBuilder.retention(userId, detailQuery.data.id) });
            void queryClient.invalidateQueries({ queryKey: ['knowledge-tree-public-assets', userId, detailQuery.data.id] });
          }}
        />)}
        {publicAssetsBuildId === detailQuery.data.id && <TreePublicAssetModal
          key={detailQuery.data.id}
          tree={detailQuery.data}
          onClose={() => setPublicAssetsBuildId(null)}
          onChanged={() => {
            void queryClient.invalidateQueries({ queryKey: queryKeys.knowledgeBuilder.detail(detailQuery.data.id) });
            void queryClient.invalidateQueries({ queryKey: ['knowledge-block-resources', userId, detailQuery.data.id] });
          }}
        />}
        {createModal}
      </div>
    );
  }

  return (
    <div className="kb-unified-workspace">{workspaceTabs}<div className="kb-workspace">
      <header className="kb-header">
        <div className="kb-brand">
          {builds.length > 0 || effectiveSummary ? buildPicker : <strong>{t('学科知识结构图谱')}</strong>}
          {effectiveSummary && (
            <p className="kb-status">
              {t('状态：')}{t(STATUS_LABEL[effectiveSummary.status])}
              {currentStageLabel ? ` · ${t(currentStageLabel)}` : ''}
            </p>
          )}
        </div>
        <div className="kb-nav">{createButton}</div>
      </header>

      <div className="kb-viewport">
        {listQuery.isLoading || (activeBuildId && !effectiveSummary && statusQuery.isLoading) ? (
          <div className="kb-state-card">
            <Spinner size={28} className="animate-spin mx-auto mb-3 opacity-80" />
            <h2>{t('正在载入知识结构列表…')}</h2>
            <p>{t('正在同步已构建完成的学科知识块与依赖关系。')}</p>
          </div>
        ) : listQuery.isError ? (
          <div className="kb-state-card">
            <h2>{t('无法获取知识结构列表')}</h2>
            <p>{extractApiError(listQuery.error)}</p>
            <Button type="button" onClick={() => void listQuery.refetch()}>
              <ArrowClockwise size={15} className="mr-1.5" />
              {t('重试')}
            </Button>
          </div>
        ) : !activeBuildId || !effectiveSummary ? (
          <div className="kb-state-card">
            <h2>{t('还没有可用的学科知识结构')}</h2>
            <p>{t('新建学科后，可为所选主题构建包含知识点和前置关系的图谱。')}</p>
            <Button type="button" onClick={() => setCreateOpen(true)}>
              <Plus size={15} className="mr-1.5" />
              {t('立即新建学科')}
            </Button>
          </div>
        ) : isBuilding(effectiveSummary.status) && !detailQuery.isError ? (
          <div className="kb-state-card">
            <Spinner size={28} className="animate-spin mx-auto mb-3 opacity-80" />
            <h2>{t('正在构建《{0}》', { 0: effectiveSummary.subject })}</h2>
            <p>
              {streamingBuild
                ? t(currentStageLabel ?? '正在勾画图谱…')
                : t('当前阶段：{0}（每 3 秒自动刷新进度）', {
                  0: t(currentStageLabel ?? (effectiveSummary.status === 'PENDING' ? '等待后台任务启动' : '正在构建知识图谱…')),
                })}
            </p>
            <KnowledgeBuildProgress build={effectiveSummary} />
            <Button type="button" variant="outline" onClick={() => void (detailEnabled ? detailQuery : statusQuery).refetch()}>
              <ArrowClockwise size={15} className="mr-1.5" />
              {t('立即刷新状态')}
            </Button>
            {resumeError}
            {resumeButton}
            {cancelError}
            {cancelButton}
          </div>
        ) : effectiveSummary.status === 'PAUSED' || effectiveSummary.status === 'CANCELLED' ? (
          <div className="kb-state-card">
            <h2>{t(BUILD_STOP_LABELS.get(effectiveSummary.stop_reason ?? '')
              ?? (effectiveSummary.status === 'PAUSED' ? '构建已暂停' : '构建已取消'))}</h2>
            {effectiveSummary.error_message && <p>{effectiveSummary.error_message}</p>}
            <KnowledgeBuildProgress build={effectiveSummary} />
            {resumeError}
            {resumeButton}
            {cancelError}
            {effectiveSummary.status === 'PAUSED' && cancelButton}
          </div>
        ) : effectiveSummary.status === 'FAILED' ? (
          <div className="kb-state-card">
            <h2>{t('《{0}》构建失败', { 0: effectiveSummary.subject })}</h2>
            <p>{effectiveSummary.error_message || t('后台构建流水线未能正常完成，请重新发起构建。')}</p>
            <KnowledgeBuildProgress build={effectiveSummary} />
            {resumeError}
            {resumeButton ?? (
              <Button
                type="button"
                onClick={() => {
                  setNewSubject(effectiveSummary.subject);
                  setFormError(null);
                  setCreateOpen(true);
                }}
              >
                {t('重新构建该科目')}
              </Button>
            )}
          </div>
        ) : detailQuery.isError ? (
          <div className="kb-state-card">
            <h2>{t('加载图谱详情失败')}</h2>
            <p>{extractApiError(detailQuery.error)}</p>
            <Button type="button" onClick={() => void detailQuery.refetch()}>
              <ArrowClockwise size={15} className="mr-1.5" />
              {t('重新加载')}
            </Button>
          </div>
        ) : (
          <div className="kb-state-card">
            <Spinner size={28} className="animate-spin mx-auto mb-3 opacity-80" />
            <h2>{t('正在展开《{0}》结构图…', { 0: effectiveSummary.subject })}</h2>
            <p>{t('正在获取学习块、步骤与跨块接口点数据。')}</p>
          </div>
        )}
      </div>

      {createModal}
    </div></div>
  );
}
