import { useEffect, useRef, useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { ArrowLeft, ArrowsOutSimple, NotePencil, Paperclip } from '@phosphor-icons/react';
import { Button } from '@/components/ui/button';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';
import { t, useLocale } from '@/i18n';
import { compactStepTitle } from '@/lib/blockStudySteps';
import { prioritizeBlock } from '@/lib/knowledgeBuilderApi';
import type { AdaptedBlock, BlockLearningState } from '@/lib/knowledgeBuilderLayout';
import type { LearningActivityReference, ProjectLearning } from '@/lib/projectLearning';
import { queryKeys } from '@/lib/queryKeys';
import { useAuthStore } from '@/store/useAuthStore';
import type { KnowledgeTreeBuildDetail } from '@/types/knowledgeBuilder';
import { BlockStudyDialog } from './BlockStudyDialog';
import { FullscreenBlock } from './KnowledgeBuilderGraph';
import '@/styles/knowledge-builder.css';
import '@/styles/project-block-onboarding.css';

export function ProjectBlockChatHeader({
  tree, block, project, progress, learningActivity, connectBlockChat, activeStepIndex,
  completedStepIndices, skippedStepIndices, mastery, onStepChange, onBack, onOpenSources, onOpenNotes,
}: {
  tree: KnowledgeTreeBuildDetail;
  block: AdaptedBlock;
  project: ProjectLearning;
  progress?: BlockLearningState;
  learningActivity: LearningActivityReference;
  connectBlockChat: () => Promise<boolean>;
  activeStepIndex: number;
  completedStepIndices: ReadonlySet<number>;
  skippedStepIndices: ReadonlySet<number>;
  mastery: boolean;
  onStepChange: (index: number) => void;
  onBack: () => void;
  onOpenSources: () => void;
  onOpenNotes: () => void;
  nextBlock?: AdaptedBlock;
  onOpenNextBlock?: () => void;
}) {
  useLocale();
  const userId = useAuthStore(state => state.user?.id);
  const queryClient = useQueryClient();
  const [fullscreen, setFullscreen] = useState(false);
  const [study, setStudy] = useState<{ atomId?: number | null }>();
  const [resourcesOpen, setResourcesOpen] = useState(false);
  const generation = useMutation({
    mutationFn: (blockId: number) => prioritizeBlock(tree.id, blockId),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: queryKeys.knowledgeBuilder.detail(tree.id) }),
  });
  const fullscreenButton = useRef<HTMLButtonElement>(null);
  const title = `${block.code} · ${t(block.shortTitle)}`;
  const completedSteps = progress?.completedSteps ?? 0;
  const studyBlock = tree.blocks.find(item => item.id === block.id);
  const sourceAligned = studyBlock?.has_source_alignment;
  const wasAligned = useRef(sourceAligned);
  useEffect(() => {
    if (sourceAligned && !wasAligned.current) {
      void queryClient.invalidateQueries({ queryKey: ['knowledge-block-resources', userId, tree.id, block.id] });
      void queryClient.invalidateQueries({ queryKey: ['knowledge-atom-micro-lesson', userId, tree.id] });
    }
    wasAligned.current = sourceAligned;
  }, [block.id, queryClient, sourceAligned, tree.id, userId]);
  const streaming = tree.status === 'STREAMING';
  const showGrowth = streaming || (tree.status === 'COMPLETED' && tree.requirements.streaming_cold_start === true);
  const growthLabel = streaming
    ? t('🌱 后台生长中 {completed}/{planned} 块', {
      completed: tree.completed_blocks ?? tree.blocks.filter(item => item.materialization_status === 'ready').length,
      planned: tree.planned_blocks ?? tree.blocks.length,
    })
    : t('✨ 全图谱已就绪');
  const stepCount = block.steps.length;
  function closeFullscreen() {
    setFullscreen(false);
    requestAnimationFrame(() => fullscreenButton.current?.focus());
  }

  function openResource(open: () => void) {
    setResourcesOpen(false);
    open();
  }

  return <header className="um-zen-header">
    <div className="um-zen-header-left">
      <button type="button" className="um-agent-button" onClick={onBack}
        aria-label={t('返回知识图谱')} title={t('返回知识图谱')}>
        <ArrowLeft size={16} aria-hidden="true" /><span>{t('返回知识图谱')}</span>
      </button>
      <h1 className="um-zen-header-title" title={title}>{title}</h1>
    </div>
    <div className="um-zen-ribbon">
      {stepCount > 0 && <>
        <ol className="um-zen-ribbon-steps" role="list" aria-label={t('本块学习步骤')}>
          {block.steps.map((step, index) => {
            const active = !mastery && index === activeStepIndex;
            const skipped = skippedStepIndices.has(index);
            const completed = completedStepIndices.has(index);
            const progressState = completed ? 'done' : skipped ? 'skipped' : 'pending';
            const stepLabel = t('第 {0} 步', { 0: step.stepIndex });
            const stepTitle = compactStepTitle(t(step.title)) || stepLabel;
            const status = completed ? t('已完成') : skipped ? t('已快进') : '';
            return <li key={step.id}>
              <button type="button" className="um-zen-segment" title={stepTitle}
                aria-label={[stepLabel, stepTitle === stepLabel ? '' : stepTitle, status].filter(Boolean).join(' · ')}
                aria-current={active ? 'step' : undefined}
                data-state={active ? 'active' : progressState}
                data-progress={progressState}
                onClick={() => onStepChange(index)} />
            </li>;
          })}
        </ol>
        <span className="um-zen-ribbon-count">{mastery ? stepCount : Math.min(activeStepIndex + 1, stepCount)} / {stepCount}</span>
      </>}
    </div>
    <div className="um-zen-header-right">
      {showGrowth && <Popover>
        <PopoverTrigger asChild>
          <button type="button" className="um-agent-button rounded-full border border-border text-muted-foreground">
            {growthLabel}
          </button>
        </PopoverTrigger>
        <PopoverContent align="end" aria-label={t('后台图谱实时生长状态')} className="max-w-[calc(100vw-2rem)] rounded-xl p-3">
          <p className="mb-2 text-xs font-semibold">{t('后台图谱实时生长状态')}</p>
          <ul className="grid max-h-72 gap-2 overflow-auto text-xs" aria-label={t('后台图谱实时生长状态')}>
            {tree.blocks.map(item => {
              const ready = item.materialization_status === 'ready';
              const failed = item.materialization_status === 'failed';
              return <li key={item.id} className="flex items-center justify-between gap-2">
                <span>{item.code} · {item.short_title}</span>
                {failed ? <button type="button" className="shrink-0 underline underline-offset-2"
                  aria-label={`${item.code} · ${t('重试生成本块')}`}
                  disabled={generation.isPending} onClick={() => generation.mutate(item.id)}>
                  {t('重试生成本块')}
                </button> : <span className={ready ? 'shrink-0 text-emerald-700 dark:text-emerald-300' : 'shrink-0 text-muted-foreground'}>
                  {t(ready ? '✓ 就绪' : '生长中…')}
                </span>}
              </li>;
            })}
          </ul>
          {generation.isError && <p className="mt-2 text-xs text-destructive" role="alert">{t('优先生成请求失败，请重试。')}</p>}
        </PopoverContent>
      </Popover>}
      <button type="button" className="um-agent-button um-zen-header-fullscreen"
        ref={fullscreenButton} aria-label={t('全屏查看本块步骤图')} title={t('全屏查看本块步骤图')}
        onClick={() => setFullscreen(true)}>
        <ArrowsOutSimple size={16} aria-hidden="true" />
      </button>
      <Popover open={resourcesOpen} onOpenChange={setResourcesOpen}>
        <PopoverTrigger asChild>
          <button type="button" className="um-agent-button" aria-label={t('资料与笔记')} title={t('资料与笔记')}>
            <Paperclip size={16} aria-hidden="true" /><span>{t('资料与笔记')}</span>
          </button>
        </PopoverTrigger>
        <PopoverContent align="end" className="grid w-max min-w-28 gap-1 p-1" aria-label={t('资料与笔记')}>
          <Button variant="ghost" size="sm" className="justify-start" onClick={() => openResource(onOpenSources)}>
            <Paperclip size={16} aria-hidden="true" />{t('资料源')}
          </Button>
          <Button variant="ghost" size="sm" className="justify-start" onClick={() => openResource(onOpenNotes)}>
            <NotePencil size={16} aria-hidden="true" />{t('笔记')}
          </Button>
        </PopoverContent>
      </Popover>
    </div>
    {fullscreen && <FullscreenBlock block={block} tree={tree} onClose={closeFullscreen}
      stepProgress={{ completedSteps }}
      onStudyBlock={(_, atomId) => { setFullscreen(false); setStudy({ atomId }); }} />}
    {study && studyBlock && <BlockStudyDialog tree={tree} block={studyBlock} project={project} inProjectWorkspace
      learningActivity={learningActivity} connectBlockChat={connectBlockChat}
      initialAtomId={study?.atomId} onClose={() => {
        setStudy(undefined);
        requestAnimationFrame(() => fullscreenButton.current?.focus());
      }} onChanged={() => {
        void queryClient.invalidateQueries({ queryKey: queryKeys.knowledgeBuilder.detail(tree.id) });
        void queryClient.invalidateQueries({ queryKey: ['knowledge-tree-public-assets', userId, tree.id] });
      }} />}
  </header>;
}
