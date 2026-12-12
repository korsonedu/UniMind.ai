import { useId, useLayoutEffect, useRef, type ReactNode } from 'react';
import { Flask } from '@phosphor-icons/react';
import { t, useLocale } from '@/i18n';
import { useStartAtomMicroLesson } from '@/hooks/useAtomMicroLesson';
import { hasAtomMicroLessonScaffold } from '@/lib/knowledgeBuilderApi';
import type { StageSignalPayload } from '@/lib/stageSignals';
import type { LearningBlock, TreeAtomPoint } from '@/types/knowledgeBuilder';
import { MicroLessonUpgrade } from '../MicroLessonUpgrade';
import { StageSubmitScope } from './StageSubmitButton';
import { StageRegistry } from './StageRegistry';
import { BeforeAfterMirrorStage } from './BeforeAfterMirrorStage';
import { InlineTermScope } from './InlineTerms';
import { StageReview } from './StageReview';
import type { StageItem, StagePitfall, StageResult } from './types';
import type { StageFlow } from './useProjectBlockStages';
import './stages.css';
import './StageFocus.css';

type CompletionSignal = Extract<StageSignalPayload, { action: 'complete' }>;

function completionSignal(
  stageIndex: number, stageId: string | undefined, result: StageResult, lastScene: boolean,
): CompletionSignal | undefined {
  const stage = { action: 'complete' as const, stage_index: stageIndex, ...(stageId && { stage_id: stageId }) };
  switch (result.kind) {
    case 'scenario_duel':
      return {
        ...stage,
        choices: { prediction_id: result.predictionId, reason_id: result.reasonId },
      };
    case 'balance_sim':
      return { ...stage, choices: { preset_index: result.presetIndex } };
    case 'spot_the_trap':
      return {
        ...stage,
        choices: { transfer_option_id: result.transferAnswerId, trap_segment_id: result.caughtSegmentId },
      };
    case 'asset_sort':
      return { ...stage, choices: { placements: result.placements } };
    case 'faded_derivation':
    case 'decision_probe':
      return { ...stage, choices: { answer_id: result.answerId } };
    case 'feynman_skeleton':
      return { ...stage, choices: { block_ids: result.blockIds } };
    case 'diagram_anatomy':
    case 'slot_builder':
    case 'step_trace':
      return lastScene ? { ...stage, choices: {} } : undefined;
  }
}

export function ProjectBlockStageFlow({
  flow, block, atom, onAsk, onFinish, onBack, hasNextStep, onReviewStart, onOpenAssessment, entries, onSelectAtom, onNeedScaffold, upgrade,
  expression, expressionPanel,
}: {
  flow: StageFlow;
  block: LearningBlock;
  atom: TreeAtomPoint;
  onAsk?: (question: string) => void;
  expression?: ReactNode;
  expressionPanel?: ReactNode;
  onFinish: () => void;
  onBack: () => void;
  hasNextStep?: boolean;
  onReviewStart?: () => void;
  onOpenAssessment: (skippedLearning: boolean) => void;
  entries: ReadonlyArray<{ atom: TreeAtomPoint }>;
  onSelectAtom: (atomId: number) => void;
  onNeedScaffold?: (reason: 'terms' | 'confused') => void;
  upgrade?: { pending: boolean; failed: boolean; refresh: () => void };
}) {
  useLocale();
  const shell = useRef<HTMLElement>(null);
  const active = flow.progress.index;
  const experimentDescription = useId();
  const plan = flow.lesson.teaching_plan?.stage_plan[active];
  const termOpens = useRef<{ index: number; terms: Set<string> }>(null);
  const showingMirror = flow.showMirror && active === flow.stages.length;
  const reviewQuestion = flow.reviewQuestion;
  const stageEvidence = Object.values(flow.run.results);
  useStartAtomMicroLesson(flow.signalContext ?? {}, !flow.closedBook, flow.interest);

  useLayoutEffect(() => {
    termOpens.current = null;
  }, [active, flow.learnerLevel]);

  useLayoutEffect(() => {
    const container = shell.current?.closest('.um-agent-scroll');
    if (container instanceof HTMLElement) container.scrollTop = 0;
    if (!document.querySelector('.stage-term-card[data-state="open"]')) shell.current?.focus({ preventScroll: true });
  }, [active, flow.learnerLevel, reviewQuestion]);

  function openTerm(index: number, term: string) {
    if (flow.learnerLevel !== 'review' || index !== active) return;
    if (termOpens.current?.index !== index) termOpens.current = { index, terms: new Set() };
    termOpens.current.terms.add(term);
    if (termOpens.current.terms.size !== 2) return;
    if (flow.lesson.learner_level === 'review' || !hasAtomMicroLessonScaffold(flow.lesson)) {
      // Opening the novice track can replace this scene. Let the learner finish reading the card.
      return () => onNeedScaffold?.('terms');
    }
    onNeedScaffold?.('terms');
  }

  function recordPitfall(index: number, stage: StageItem, pitfall: StagePitfall) {
    const source = stage.kind === 'scenario_duel' ? 'reason'
      : stage.kind === 'spot_the_trap' ? 'trap'
      : stage.kind === 'faded_derivation' || stage.kind === 'decision_probe' ? 'answer'
      : stage.kind === 'feynman_skeleton' ? 'decoy' : undefined;
    if (source) void flow.saveSignal({
      action: 'pitfall', stage_index: index, stage_id: stage.stage_id, source, item_id: pitfall.id,
    });
  }

  // A saved attempt advances this run even when it did not earn a scheduled review.
  const advanceAfterSave = useRef(false);
  const terminal = !flow.showMirror && active === flow.stages.length - 1 && active in flow.run.results;
  const autoAdvance = !!hasNextStep || flow.interest;
  const saveBlocked = flow.isSaving || flow.saveFailed;
  useLayoutEffect(() => {
    if (!terminal || !autoAdvance || flow.closedBook) advanceAfterSave.current = false;
    if (!advanceAfterSave.current || saveBlocked) return;
    advanceAfterSave.current = false;
    onFinish();
  }, [terminal, autoAdvance, flow.closedBook, saveBlocked, onFinish]);

  function finishStage(index: number, result: StageResult) {
    if (index !== active) return;
    const lastScene = index === flow.stages.length - 1;
    if (terminal || advanceAfterSave.current) return;
    advanceAfterSave.current = lastScene && !flow.showMirror && autoAdvance;
    const previous = flow.run.results[index];
    if (previous?.kind === result.kind) {
      flow.stepCompleted(index, previous);
      return;
    }
    const signal = completionSignal(index, flow.stages[index]?.stage_id, result, lastScene);
    if (signal) void flow.saveSignal(signal);
    flow.stepCompleted(index, result);
  }

  return <section className="lesson-stages" aria-label={t('本块学习流')} tabIndex={-1} ref={shell}>
    {!flow.closedBook && expressionPanel}
    <div className="stage-wrap" hidden={!flow.closedBook && !!expressionPanel}>
      {upgrade && (flow.lesson.upgrade_available || upgrade.pending || upgrade.failed || flow.lesson.error_message)
        && <MicroLessonUpgrade reason={flow.lesson.stale_reason} pending={upgrade.pending}
          failed={upgrade.failed || !!flow.lesson.error_message} errorMessage={flow.lesson.error_message} onUpgrade={upgrade.refresh} />}
      {reviewQuestion ? <StageReview question={reviewQuestion} onBack={onBack}
        onAnswer={answer => {
          onReviewStart?.();
          return flow.submit({ action: 'answer_review', ...answer });
        }} />
        : flow.closedBook ? <p role="status">{t('正在读取复习安排…')}</p>
          : <>
            {entries.length > 1 && <select aria-label={t('本步知识点')} className="stage-flow-atom-picker" value={atom.id}
              onChange={event => onSelectAtom(Number(event.target.value))}>
              {entries.map(entry => <option key={entry.atom.id} value={entry.atom.id}>{t(entry.atom.name)}</option>)}
            </select>}
            {flow.stages.slice(0, flow.run.visitedThrough + 1).map((stage, index) => (
              <div key={index} hidden={index !== active}>
                <StageSubmitScope action={!flow.showMirror && index === flow.stages.length - 1 ? {
                  label: flow.interest ? t(hasNextStep ? '继续探索 →' : '查看本块小结 →')
                    : hasNextStep ? t('继续学习下一步 →') : stage.kind === 'asset_sort' ? t('完成归类 →') : t('完成本幕 →'),
                  submitted: index in flow.run.results,
                } : undefined}>
                  <InlineTermScope onOpen={term => openTerm(index, term)}>
                    <StageRegistry stage={stage} stageNumber={index + 1} nextStageKind={flow.stages[index + 1]?.kind}
                      initialResult={flow.run.results[index]} hasClosingMirror={flow.showMirror && index === flow.stages.length - 1}
                      duelDraft={flow.run.duelDrafts[index]}
                      onDuelDraftChange={draft => flow.saveDuelDraft(index, draft)}
                      fallbackSummary={flow.lesson.hook_summary || atom.goal_statement}
                      fallbackPoints={atom.key_elements}
                      onBack={index > 0 && !flow.progress.skipped?.has(index - 1) ? () => flow.progress.onChange(index - 1) : undefined}
                      onAsk={flow.learnerLevel !== 'review' && onAsk ? (question => onAsk(t('【学习上下文】\n知识块：{block}\n知识点：{atom}\n互动舞台：第 {act} 幕\n\n【我的问题】\n{question}', {
                        block: `${block.code} · ${block.short_title}`, atom: atom.name, act: index + 1, question,
                      }))) : undefined}
                      onStageComplete={result => finishStage(index, result)}
                      onMisconceptionHit={pitfall => recordPitfall(index, stage, pitfall)} />
                  </InlineTermScope>
                </StageSubmitScope>
              </div>
            ))}
            {flow.lesson.experiments_available && plan?.experiment.trim() && plan.kind === flow.stages[active]?.kind && (
              <div className="stage-action-dock">
                <button type="button" className="stage-ghost inline-flex items-center gap-2" aria-describedby={experimentDescription}
                  disabled={!onAsk || upgrade?.pending}
                  onClick={() => onAsk?.(t('我想动手试试，请为这幕微课制作交互实验。\n\n【本幕资料】\n知识点「{atom}」\n本幕目标「{goal}」\n动手任务「{experiment}」', {
                    atom: atom.name, goal: plan.goal, experiment: plan.experiment,
                  }))}>
                  <Flask size={16} aria-hidden="true" />{t('动手试试')}
                </button>
                <span id={experimentDescription} className="min-w-0 flex-[1_1_14rem] text-sm text-muted-foreground [overflow-wrap:anywhere]">
                  {plan.experiment}
                </span>
              </div>
            )}
            {flow.learnerLevel === 'review' && !showingMirror && !terminal && onNeedScaffold && <div className="stage-action-dock">
              <button type="button" className="stage-ghost" onClick={() => onNeedScaffold('confused')}>{t('有点晕')}</button>
            </div>}
            {!flow.interest && active === 0 && !terminal && <div className="stage-action-dock">
              <button type="button" className="stage-ghost" disabled={saveBlocked} onClick={() => onOpenAssessment(true)}>
                {t('我有基础，直接做本块检测')}
              </button>
            </div>}
            {showingMirror && <BeforeAfterMirrorStage
              expression={!autoAdvance && !saveBlocked && expression}
              interest={flow.interest} results={stageEvidence} reviewDueAt={flow.reviewDueAt} isSaving={flow.isSaving} saveFailed={flow.saveFailed}
              reviewStatus={flow.reviewStatus} continuesToNextStep={hasNextStep}
              blockCode={block.code} onFinish={onFinish} onBack={onBack}
              onOpenAssessment={!flow.interest && !hasNextStep ? () => onOpenAssessment(false) : undefined} />}
            {terminal && flow.isSaving && <p className="stage-flow-status" role="status">{t('正在保存学习记录…')}</p>}
            {terminal && !autoAdvance && <div className="stage-action-dock">
              <button type="button" className="stage-primary emerald" disabled={saveBlocked}
                onClick={() => onOpenAssessment(false)}>{t('开始本块通关检测')}</button>
              {!saveBlocked && expression}
              <button type="button" className="stage-ghost" onClick={onBack}>{t('返回知识图谱')}</button>
            </div>}
            {terminal && autoAdvance && !saveBlocked && <div className="stage-action-dock">
              <button type="button" className="stage-primary emerald" onClick={onFinish}>
                {t(flow.interest ? hasNextStep ? '继续探索 →' : '查看本块小结 →' : '继续学习下一步 →')}
              </button>
            </div>}
            {flow.saveFailed && <p role="alert" className="stage-flow-status">
              {t('学习记录暂时无法保存。')}{' '}
              <button type="button" className="stage-ghost" disabled={flow.isSaving}
                onClick={flow.retrySave}>{t('重试')}</button>
            </p>}
          </>}
    </div>
  </section>;
}
