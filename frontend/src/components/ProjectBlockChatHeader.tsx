import { useIsMobile } from '@/lib/useIsMobile';
import { useEffect, useRef, useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { ArrowLeft, ArrowsOutSimple, CircleNotch, Paperclip, SidebarSimple } from '@phosphor-icons/react';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';
import { SegmentedControl } from '@/components/ui/segmented-control';
import { t, useLocale } from '@/i18n';
import { compactStepTitle } from '@/lib/blockStudySteps';
import { prioritizeBlock } from '@/lib/knowledgeBuilderApi';
import type { AdaptedBlock, BlockLearningState } from '@/lib/knowledgeBuilderLayout';
import { queryKeys } from '@/lib/queryKeys';
import type { ArchivedStagePitfall } from '@/lib/stageSignals';
import { useAuthStore } from '@/store/useAuthStore';
import type { KnowledgeTreeBuildDetail, LearnerLevel } from '@/types/knowledgeBuilder';
import { FullscreenBlock } from './KnowledgeBuilderGraph';
import { StagePitfallArchive } from './stages/StagePitfallArchive';
import type { StageProgress } from './stages/useProjectBlockStages';
import '@/styles/knowledge-builder.css';
import '@/styles/project-block-onboarding.css';

export function ProjectBlockChatHeader({
  tree, block, progress, activeStepIndex,
  completedStepIndices, skippedStepIndices, mastery, onStepChange, onBack,
  onOpenAtom, onToggleNavigation, navigationOpen, onToggleResources, resourcesOpen,
  stageProgress, stagePitfalls, closedBook, assessment, learnerLevel,
}: {
  tree: KnowledgeTreeBuildDetail;
  block: AdaptedBlock;
  progress?: BlockLearningState;
  activeStepIndex: number;
  completedStepIndices: ReadonlySet<number>;
  skippedStepIndices: ReadonlySet<number>;
  mastery: boolean;
  onStepChange: (index: number) => void;
  onBack: () => void;
  onOpenAtom: (atomId?: number | null) => void;
  onToggleNavigation: () => void;
  navigationOpen: boolean;
  onToggleResources: () => void;
  resourcesOpen: boolean;
  stageProgress?: StageProgress;
  stagePitfalls?: readonly ArchivedStagePitfall[];
  closedBook?: boolean;
  learnerLevel?: { level: LearnerLevel; selectLevel: (level: LearnerLevel) => void };
  assessment?: {
    index: number;
    total: number;
    onBack: () => void;
    pitfalls: readonly ArchivedStagePitfall[];
  };
}) {
  useLocale();
  const userId = useAuthStore(state => state.user?.id);
  const queryClient = useQueryClient();
  const [fullscreen, setFullscreen] = useState(false);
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
  const stepCount = block.steps.length;
  function closeFullscreen() {
    setFullscreen(false);
    requestAnimationFrame(() => fullscreenButton.current?.focus());
  }

  const assessmentTitle = t('⚡ {code} 通关检测', { code: block.code });
  const isMobile = useIsMobile();
  return <header className="um-zen-header" data-mode={assessment ? 'assessment' : 'learn'}>
    <div className="um-zen-header-left">
      {!assessment && !closedBook && <button id="um-focus-navigation-toggle" type="button" className="um-agent-button um-zen-header-icon"
        aria-label={t('打开侧栏')} title={t('打开侧栏')} aria-expanded={navigationOpen} onClick={onToggleNavigation}>
        <SidebarSimple size={17} aria-hidden="true" />
      </button>}
      <button type="button" className="um-agent-button" onClick={assessment?.onBack ?? onBack}
        aria-label={t(assessment ? '返回本块学习' : isMobile ? '返回章节列表' : '返回知识图谱')} title={t(assessment ? '返回本块学习' : isMobile ? '返回章节列表' : '返回知识图谱')}>
        <ArrowLeft size={16} aria-hidden="true" /><span>{t(assessment ? '返回本块学习' : isMobile ? '章节列表' : '图谱')}</span>
      </button>
    </div>
    <div className="um-zen-header-center">
      <h1 className="um-zen-header-title" title={assessment ? assessmentTitle : title}>{assessment ? assessmentTitle : title}</h1>
      {assessment ? assessment.total > 0 && <div className="um-zen-ribbon" data-zen-progress-target="true" role="progressbar"
        aria-label={t('检测题目进度')} aria-valuemin={1} aria-valuemax={assessment.total}
        aria-valuenow={Math.min(assessment.index + 1, assessment.total)}>
        <ol className="um-zen-ribbon-steps" aria-hidden="true">
          {Array.from({ length: assessment.total }, (_, index) => <li key={index}>
            <span className="um-zen-segment"
              data-state={index < assessment.index ? 'done' : index === assessment.index ? 'active' : 'pending'} />
          </li>)}
        </ol>
        <span className="um-zen-ribbon-count">{Math.min(assessment.index + 1, assessment.total)} / {assessment.total}</span>
      </div> : !closedBook && (stageProgress ? <div className="um-zen-ribbon" data-zen-progress-target="true">
        <ol className="um-zen-ribbon-steps" role="list" aria-label={t('互动舞台进度')}>
          {Array.from({ length: stageProgress.total }, (_, index) => {
            const active = index === stageProgress.index;
            return <li key={index}>
              <button type="button" className="um-zen-segment"
                aria-label={t('第 {stepIndex} 幕', { stepIndex: index + 1 })}
                aria-current={active ? 'step' : undefined} disabled={index > stageProgress.visitedThrough || stageProgress.skipped?.has(index)}
                data-state={active ? 'active' : stageProgress.completed.has(index) ? 'done' : stageProgress.skipped?.has(index) ? 'skipped' : 'pending'}
                onClick={() => stageProgress.onChange(index)} />
            </li>;
          })}
        </ol>
        <span className="um-zen-ribbon-count">{stageProgress.index + 1} / {stageProgress.total}</span>
      </div> : stepCount > 0 && <div className="um-zen-ribbon" data-zen-progress-target="true">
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
      </div>)}
    </div>
    {(assessment || !closedBook) && <div className="um-zen-header-right">
      {!assessment && learnerLevel && <SegmentedControl<LearnerLevel>
        className="um-zen-level-switch"
        buttonClassName="!bg-transparent !shadow-none px-2.5 py-1 text-xs"
        roleMode="group"
        ariaLabel={t('学习基础')}
        value={learnerLevel.level}
        onChange={learnerLevel.selectLevel}
        options={[
          { value: 'novice', label: t('零基础') },
          { value: 'review', label: t('有基础') },
        ]}
      />}
      {(assessment || stagePitfalls !== undefined) &&
        <StagePitfallArchive pitfalls={assessment?.pitfalls ?? stagePitfalls ?? []} />}
      {!assessment && <button id="um-notes-toggle" type="button" className="um-agent-button um-zen-header-icon"
        aria-label={t('资料与笔记')} title={t('资料与笔记')} aria-expanded={resourcesOpen}
        aria-controls="um-right-panel" onClick={onToggleResources}>
        <Paperclip size={16} aria-hidden="true" />
      </button>}
      {!assessment && stageProgress === undefined && <button type="button" className="um-agent-button um-zen-header-icon"
        ref={fullscreenButton} aria-label={t('全屏查看本块步骤图')} title={t('全屏查看本块步骤图')}
        onClick={() => setFullscreen(true)}>
        <ArrowsOutSimple size={16} aria-hidden="true" />
      </button>}
    </div>}
    {!assessment && fullscreen && <FullscreenBlock block={block} tree={tree} onClose={closeFullscreen}
      stepProgress={{ completedSteps }}
      onStudyBlock={(_, atomId) => { closeFullscreen(); onOpenAtom(atomId); }} />}
  </header>;
}

export function ProjectBlockGrowthStatus({ tree }: { tree: KnowledgeTreeBuildDetail }) {
  useLocale();
  const queryClient = useQueryClient();
  const generation = useMutation({
    mutationFn: (blockId: number) => prioritizeBlock(tree.id, blockId),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: queryKeys.knowledgeBuilder.detail(tree.id) }),
  });

  if (tree.status !== 'STREAMING') return null;
  const growthLabel = t('生成中 {completed}/{planned}', {
    completed: tree.completed_blocks ?? tree.blocks.filter(item => (item.materialization_status ?? 'ready') === 'ready').length,
    planned: tree.planned_blocks ?? tree.blocks.length,
  });

  return <Popover>
    <PopoverTrigger asChild>
      <button type="button" aria-label={growthLabel} title={growthLabel}
        className="um-project-graph-growth inline-flex min-h-8 items-center gap-1.5 whitespace-nowrap text-xs tabular-nums text-muted-foreground hover:text-foreground">
        <CircleNotch size={16} aria-hidden="true" className="motion-safe:animate-spin" />
        <span aria-live="polite">{growthLabel}</span>
      </button>
    </PopoverTrigger>
    <PopoverContent align="start" aria-label={t('图谱生成进度')} className="z-[var(--z-tooltip)] max-w-[calc(100vw-2rem)] rounded-xl p-3">
      <p className="mb-2 text-xs font-semibold">{t('图谱生成进度')}</p>
      <ul className="grid max-h-72 gap-2 overflow-auto text-xs" aria-label={t('图谱生成进度')}>
        {tree.blocks.map(item => {
          const ready = (item.materialization_status ?? 'ready') === 'ready';
          const failed = item.materialization_status === 'failed';
          return <li key={item.id} className="flex items-center justify-between gap-2">
            <span>{item.code} · {item.short_title}</span>
            {failed ? <button type="button" className="shrink-0 underline underline-offset-2"
              aria-label={`${item.code} · ${t('重试生成本块')}`}
              disabled={generation.isPending} onClick={() => generation.mutate(item.id)}>
              {t('重试生成本块')}
            </button> : <span className={ready ? 'shrink-0 text-emerald-700 dark:text-emerald-300' : 'shrink-0 text-muted-foreground'}>
              {t(ready ? '已就绪' : '生成中…')}
            </span>}
          </li>;
        })}
      </ul>
      {generation.isError && <p className="mt-2 text-xs text-destructive" role="alert">{t('优先生成请求失败，请重试。')}</p>}
    </PopoverContent>
  </Popover>;
}
