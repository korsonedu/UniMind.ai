import { isInterestLearning } from '@/lib/learningPolicy';
import { Fragment, useEffect, useId, useMemo, useRef, useState, type ReactNode } from 'react';
import { learningKey } from '@/lib/projectLearning';
import { postStageSignal, type StageSignalContext } from '@/lib/stageSignals';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { t, useLocale } from '@/i18n';
import { getBlockStudySourceScope } from '@/lib/blockStudyResources';
import { compactStepTitle, getBlockStudySteps, nextIncompleteStudyStep, preferredStudyEntry } from '@/lib/blockStudySteps';
import { launchDotArc } from '@/lib/motion';
import { atomMicroLessonQueryKey, getBlockResources, reportLearnerSignal, zenMicroLessonStyle } from '@/lib/knowledgeBuilderApi';
import type { AdaptedBlock } from '@/lib/knowledgeBuilderLayout';
import { useAuthStore } from '@/store/useAuthStore';
import type { AtomMicroLessonResponse, KnowledgeTreeBuildDetail, LearnerLevel, LearningBlock } from '@/types/knowledgeBuilder';
import { ProjectBlockLesson, type QuickCheckAttempt } from './ProjectBlockLesson';
import '@/styles/project-block-onboarding.css';

type Props = {
  tree: KnowledgeTreeBuildDetail;
  block: LearningBlock;
  projectId: number;
  canSend: boolean;
  onSend: (text: string) => void;
  conversation: ReactNode;
  expression?: ReactNode;
  expressionPanel?: ReactNode;
  onOpenAssessment: (skippedLearning: boolean) => void;
  activeStepIndex: number;
  completedStepIndices: ReadonlySet<number>;
  skippedStepIndices: ReadonlySet<number>;
  mastery: boolean;
  onStepChange: (index: number, options?: { complete?: number; skip?: number; finish?: boolean }) => void;
  onBack: () => void;
  nextBlock?: AdaptedBlock;
  onOpenNextBlock?: () => void;
  selectedAtoms: Readonly<Record<number, number>>;
  onSelectAtom: (stepId: number, atomId: number) => void;
  learnerLevel?: LearnerLevel;
  requireScaffold?: boolean;
  onNeedScaffold?: () => void;
};

function ExploreStep({ context, last, onContinue, buttonRef }: {
  context: StageSignalContext;
  last: boolean;
  onContinue: () => void;
  buttonRef: React.RefObject<HTMLButtonElement | null>;
}) {
  const userId = useAuthStore(state => state.user?.id);
  const client = useQueryClient();
  const saving = useRef(false);
  const save = useMutation({
    mutationFn: () => postStageSignal(context, { action: 'explore' }),
    onSuccess: () => { void client.invalidateQueries({ queryKey: learningKey(userId, context.projectId) }); },
    onSettled: () => { saving.current = false; },
  });
  return <>
    {save.isError && <span role="alert">{t('探索进度未保存，请重试。')}</span>}
    <button ref={buttonRef} type="button" className="um-agent-button um-agent-button-primary um-zen-primary"
      aria-keyshortcuts="Space Enter" disabled={save.isPending} onClick={() => {
        if (saving.current) return;
        saving.current = true;
        save.mutate(undefined, { onSuccess: onContinue });
      }}>
      {t(save.isPending ? '正在保存学习记录…' : save.isError ? '重试' : last ? '查看本块小结 →' : '继续探索 →')}
    </button>
  </>;
}

function findPositionedContainer(fromEl: Element | null, toEl: Element | null): HTMLElement | null {
  if (!fromEl || !toEl || typeof document === 'undefined') return null;
  let node: HTMLElement | null = fromEl.parentElement;
  while (node && node !== document.body) {
    if (node.contains(toEl)) {
      const pos = typeof window !== 'undefined' && typeof window.getComputedStyle === 'function'
        ? window.getComputedStyle(node).position
        : 'static';
      if (pos !== 'static') return node;
    }
    node = node.parentElement;
  }
  return document.body;
}

export function ProjectBlockOnboarding({
  tree, block, projectId, canSend, onSend, conversation, expression, expressionPanel, onOpenAssessment,
  activeStepIndex, completedStepIndices, skippedStepIndices, mastery, onStepChange,
  onBack, nextBlock, onOpenNextBlock, selectedAtoms, onSelectAtom, learnerLevel, requireScaffold, onNeedScaffold,
}: Props) {
  useLocale();
  const id = useId();
  const userId = useAuthStore(state => state.user?.id);
  const queryClient = useQueryClient();
  const interest = isInterestLearning(tree);
  const style = zenMicroLessonStyle(tree);
  const groups = useMemo(() => getBlockStudySteps(block, tree.atoms), [block, tree.atoms]);
  const [visitedSteps, setVisitedSteps] = useState(() => new Set([activeStepIndex]));
  const [checkAttempts, setCheckAttempts] = useState<Record<string, QuickCheckAttempt>>({});
  const advanceButton = useRef<HTMLButtonElement>(null);

  if (!mastery && !visitedSteps.has(activeStepIndex)) {
    setVisitedSteps(new Set([...visitedSteps, activeStepIndex]));
  }

  const resources = useQuery({
    queryKey: ['knowledge-block-resources', userId, tree.id, block.id],
    queryFn: () => getBlockResources(tree.id, block.id, undefined, { includeCandidates: false }),
  });

  useEffect(() => {
    function handleKeyDown(event: KeyboardEvent) {
      if (event.defaultPrevented || event.repeat || event.isComposing || event.altKey || event.ctrlKey || event.metaKey) return;
      if (event.key !== 'Enter' && event.key !== ' ' && event.code !== 'Space') return;
      if (event.target instanceof Element &&
        event.target.closest('input, textarea, select, [contenteditable], button, a[href], [role="button"], [role="tab"], [role="option"]')) return;
      if (document.querySelector('dialog[open], [role="dialog"][data-state="open"], [role="dialog"][aria-modal="true"]')) return;
      if (!advanceButton.current) return;
      event.preventDefault();
      advanceButton.current.click();
    }
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, []);

  const isOutstanding = (index: number) => !completedStepIndices.has(index) && !skippedStepIndices.has(index);
  const advance = (index: number, sourceEl?: HTMLElement | null) => {
    const fromEl = sourceEl ?? advanceButton.current;
    if (fromEl && typeof document !== 'undefined') {
      const scope = fromEl.closest('.um-wb-chat') ?? document;
      const targetEl = scope.querySelector('[data-zen-progress-target="true"]')
        ?? document.querySelector('[data-zen-progress-target="true"]');
      if (targetEl) {
        launchDotArc(fromEl, targetEl, findPositionedContainer(fromEl, targetEl));
      }
    }
    const next = nextIncompleteStudyStep(groups.length, index, completedStepIndices, skippedStepIndices);
    onStepChange(next === -1 ? index : next, { complete: index, finish: next === -1 });
  };
  if (!groups.length) return <section className="um-zen-stream" aria-label={t('本块学习流')}>
    <article className="um-zen-scene">
      <h2 className="um-zen-scene-title">{t(block.short_title)}</h2>
      <p>{t('本块暂无学习步骤')}</p>
    </article>
    {conversation}
  </section>;

  const scenes = groups.map(({ step, entries }, index) => {
      const active = !mastery && activeStepIndex === index;
      const skipped = skippedStepIndices.has(index) && !active;
      if (!active && !skipped && !visitedSteps.has(index) && !completedStepIndices.has(index)) return null;

      const entry = entries.find(item => item.atom.id === selectedAtoms[step.id]) ?? preferredStudyEntry(entries);
      const atom = entry?.atom;
      const attemptKey = `${step.id}:${atom?.id}`;
      const title = compactStepTitle(t(step.step_title)) || t(atom?.name) || t('第 {stepIndex} 幕', { stepIndex: step.step_index });
      const alignedCount = active
        ? getBlockStudySourceScope(resources.data?.source_alignments ?? [], atom?.id, true).alignments.length
        : 0;
      const canSkipNext = index + 2 < groups.length && isOutstanding(index + 1) && isOutstanding(index + 2);
      const canFinish = !groups.some((_, candidate) => candidate !== index && isOutstanding(candidate));
      const advanceAction = (primary: boolean, quickCheckCorrect = false) => <button ref={advanceButton} type="button"
        className={`um-agent-button ${primary ? 'um-agent-button-primary um-zen-primary' : 'um-zen-secondary'}`}
        aria-keyshortcuts="Space Enter" onClick={event => advance(index, event.currentTarget)}>
        {canFinish ? t('完成本块，生成认知卡片 →') : t(quickCheckCorrect ? '进入下一幕 →' : '秒懂，下一幕 →')}
      </button>;

      return <article key={step.id} aria-labelledby={`${id}-${step.id}`}
        className={`um-zen-scene${active ? '' : ' past'}`} data-active={active || undefined}>
        <header className="um-zen-scene-heading">
          <div className="um-zen-scene-eyebrow">
            <span>{t('第 {stepIndex} 幕', { stepIndex: step.step_index })}</span>
            {active && (resources.isPending
              ? <span className="um-zen-resource" role="status">{t('正在读取资料切片…')}</span>
              : resources.isError && !resources.data
                ? <span className="um-zen-resource" role="alert">{t('资料切片暂时无法读取。')}{' '}
                  <button type="button" onClick={() => void resources.refetch()}>{t('重试')}</button>
                </span>
                : alignedCount > 0
                  ? <span className="um-zen-resource">{t('📌 已对齐 {count} 处资料', { count: alignedCount })}</span>
                  : null)}
            {skipped && <span>{t('已跳过')}</span>}
          </div>
          <h2 id={`${id}-${step.id}`} className="um-zen-scene-title">{title}</h2>
        </header>
        {skipped
          ? <button type="button" className="um-agent-button um-zen-secondary" onClick={() => onStepChange(index)}>
            {t('查看这一幕')}
          </button>
          : <>
            {entries.length > 1 && <div className="um-zen-entries" role="group" aria-label={t('本步知识点')}>
              {entries.map(item => <button type="button" className="um-agent-button um-zen-entry" key={item.atom.id}
                aria-pressed={atom?.id === item.atom.id} onClick={() => {
                  onSelectAtom(step.id, item.atom.id);
                  if (!active) onStepChange(index);
                }}>
                {t(item.atom.name)}
              </button>)}
            </div>}
            {atom ? <ProjectBlockLesson key={`${atom.id}:${learnerLevel ?? ''}`} tree={tree} block={block} projectId={projectId} step={step} atom={atom} style={style}
              canSend={canSend} onSend={onSend} active={active} learnerLevel={learnerLevel} requireScaffold={active && requireScaffold}
              checkAttempt={checkAttempts[attemptKey]}
              onCheckAttempt={attempt => setCheckAttempts(current => ({ ...current, [attemptKey]: attempt }))}
              renderActions={({ lessonVersion, hasQuickCheck, quickCheckCorrect, firstTryCorrect, ready }) => active && <>
                {canSkipNext && firstTryCorrect && <div className="um-zen-fast-forward">
                  <p>{t('一次答对，可以先跳过下一幕。')}</p>
                  <div className="um-zen-fast-forward-actions">
                    <button type="button" className="um-agent-button um-zen-primary" onClick={() => {
                      if (tree.requirements.streaming_cold_start === true) {
                        void reportLearnerSignal(tree.id, {
                          block_code: block.code,
                          event: 'fast_forward',
                          detail: { atom_code: atom.code, step_index: step.step_index },
                        }).catch(() => {});
                      }
                      onStepChange(index + 2, { complete: index, skip: index + 1 });
                    }}>{t('⚡ 直接快进跳过下一步')}</button>
                    <button type="button" className="um-agent-button um-zen-secondary" onClick={event => advance(index, event.currentTarget)}>
                      {t('按顺序继续')}
                    </button>
                  </div>
                </div>}
                <div className="um-zen-action-dock">
                  {interest && ready && lessonVersion !== undefined ?
                    <ExploreStep key={lessonVersion} buttonRef={advanceButton} last={canFinish}
                      context={{ projectId, blockId: block.id, buildId: tree.id, atomId: atom.id, lessonVersion }}
                      onContinue={() => advance(index)} />
                    : !interest && advanceAction(ready && (!hasQuickCheck || quickCheckCorrect), quickCheckCorrect)}
                  <button type="button" className="um-agent-button um-zen-secondary"
                    disabled={!canSend && !(learnerLevel === 'review' && onNeedScaffold)} onClick={() => {
                    if (learnerLevel === 'review' && onNeedScaffold) {
                      onNeedScaffold();
                      return;
                    }
                    if (tree.requirements.streaming_cold_start === true) {
                      void reportLearnerSignal(tree.id, {
                        block_code: block.code,
                        event: 'need_intuition',
                        detail: { atom_code: atom.code, step_index: step.step_index },
                      }).catch(() => {});
                    }
                    onSend(t('请把本幕的「{concept}」用大白话重新讲一遍，再举一个具体例子。', { concept: atom.name }));
                  }}>
                    {t('有点晕，换种大白话讲')}
                  </button>
                  {!interest && <button type="button" className="um-agent-button um-zen-shortcut" onClick={() => onOpenAssessment(true)}>
                    {t('我有基础，直接做本块检测')}
                  </button>}
                </div>
              </>} />
              : <>
                <p>{t('本幕暂无知识点')}</p>
                {active && <div className="um-zen-action-dock">{advanceAction(true)}</div>}
              </>}
            {!active && <button type="button" className="um-agent-button um-zen-secondary" onClick={() => onStepChange(index)}>
              {t('查看这一幕')}
            </button>}
          </>}
      </article>;
  });

  const currentScene = mastery
    ? <article key="mastery" className="um-zen-scene um-zen-mastery" data-active
      aria-labelledby={`${id}-mastery`}>
      <h2 id={`${id}-mastery`} className="um-zen-scene-title">{t(interest ? '本块小结' : '本块认知卡片')}</h2>
      <ul className="um-zen-mastery-points">
        {groups.map(({ step, entries }) => {
          const atom = (entries.find(item => item.atom.id === selectedAtoms[step.id]) ?? preferredStudyEntry(entries))?.atom;
          if (!atom) return null;
          const lesson = queryClient.getQueryData<AtomMicroLessonResponse>(atomMicroLessonQueryKey(userId, tree.id, atom.id, learnerLevel, style));
          const takeaway = lesson?.hook_summary?.trim() || atom.goal_statement?.trim() || atom.key_elements?.[0];
          return <li className="um-zen-mastery-point" key={step.id}>
            <strong>{compactStepTitle(t(step.step_title)) || t(atom.name)}</strong>
            {takeaway && <p>{t(takeaway)}</p>}
          </li>;
        })}
      </ul>
      <div className="um-zen-action-dock">
        {interest && nextBlock && onOpenNextBlock && <button type="button"
          className="um-agent-button um-agent-button-primary um-zen-primary" onClick={onOpenNextBlock}>
          {t('继续探索：{code} · {title} →', { code: nextBlock.code, title: t(nextBlock.shortTitle) })}
        </button>}
        {!interest && <button type="button" className="um-agent-button um-agent-button-primary um-zen-primary"
          onClick={() => onOpenAssessment(false)}>{t('⚡ 开始本块通关检测')}</button>}
        {expression}
        <button type="button" className={interest && !nextBlock ? 'um-agent-button um-agent-button-primary um-zen-primary'
          : 'um-agent-button um-zen-secondary'} onClick={onBack}>{t(interest ? '返回图谱继续探索' : '✨ 返回图谱看进度')}</button>
        {!interest && nextBlock && onOpenNextBlock && <button type="button" className="um-agent-button um-zen-secondary" onClick={onOpenNextBlock}>
          {t('下一块：{code} · {title} →', { code: nextBlock.code, title: t(nextBlock.shortTitle) })}
        </button>}
      </div>
    </article>
    : scenes[activeStepIndex];
  const pastScenes = interest && mastery ? [] : mastery ? scenes : scenes.filter((_, index) => index !== activeStepIndex);
  return <section className="um-zen-stream" aria-label={t('本块学习流')}>
    {[expressionPanel ? <Fragment key="explanation">{expressionPanel}</Fragment> : currentScene,
      <Fragment key="conversation">{conversation}</Fragment>, ...(expressionPanel ? [] : pastScenes)]}
  </section>;
}
