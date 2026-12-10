import { useLayoutEffect, useRef, useState } from 'react';
import { t, useLocale } from '@/i18n';
import type { StageSignalPayload } from '@/lib/stageSignals';
import type { LearningBlock, TreeAtomPoint } from '@/types/knowledgeBuilder';
import { StageRegistry } from './StageRegistry';
import { BeforeAfterMirrorStage } from './BeforeAfterMirrorStage';
import { StageReview } from './StageReview';
import type { StageItem, StagePitfall, StageResult } from './types';
import type { StageFlow } from './useProjectBlockStages';
import './stages.css';
import './StageFocus.css';

function completionSignal(stageIndex: number, result: StageResult): StageSignalPayload | undefined {
  switch (result.kind) {
    case 'scenario_duel':
      return {
        action: 'complete', stage_index: stageIndex,
        choices: { prediction_id: result.predictionId, reason_id: result.reasonId },
      };
    case 'balance_sim':
      return { action: 'complete', stage_index: stageIndex, choices: { preset_index: result.presetIndex } };
    case 'spot_the_trap':
      return {
        action: 'complete', stage_index: stageIndex,
        choices: { transfer_option_id: result.transferAnswerId, trap_segment_id: result.caughtSegmentId },
      };
    case 'asset_sort':
      return { action: 'complete', stage_index: stageIndex, choices: { placements: result.placements } };
  }
}

export function ProjectBlockStageFlow({
  flow, block, atom, onAsk, onFinish, onBack, onContinuePractice, onReviewStart, onOpenAssessment, entries, onSelectAtom,
}: {
  flow: StageFlow;
  block: LearningBlock;
  atom: TreeAtomPoint;
  onAsk?: (question: string) => void;
  onFinish: () => void;
  onBack: () => void;
  onContinuePractice?: () => void;
  onReviewStart?: () => void;
  onOpenAssessment: () => void;
  entries: ReadonlyArray<{ atom: TreeAtomPoint }>;
  onSelectAtom: (atomId: number) => void;
}) {
  useLocale();
  const shell = useRef<HTMLElement>(null);
  const mounted = useRef(true);
  const [pending, setPending] = useState(0);
  const [failed, setFailed] = useState<StageSignalPayload[]>([]);
  const active = flow.progress.index;
  const showingMirror = flow.showMirror && active === flow.stages.length;
  const reviewQuestion = flow.reviewQuestion;
  const stageEvidence = Object.values(flow.run.results);

  useLayoutEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);

  useLayoutEffect(() => {
    const container = shell.current?.closest('.um-agent-scroll');
    if (container instanceof HTMLElement) container.scrollTop = 0;
    shell.current?.focus({ preventScroll: true });
  }, [active, reviewQuestion]);

  async function send(signal: StageSignalPayload) {
    setPending(count => count + 1);
    try {
      return await flow.submit(signal);
    } catch {
      if (mounted.current) setFailed(events => [...events, signal]);
      return undefined;
    } finally {
      if (mounted.current) setPending(count => count - 1);
    }
  }

  function recordPitfall(index: number, stage: StageItem, pitfall: StagePitfall) {
    if (stage.kind !== 'scenario_duel' && stage.kind !== 'spot_the_trap') return;
    void send({
      action: 'pitfall', stage_index: index, source: stage.kind === 'scenario_duel' ? 'reason' : 'trap',
      item_id: pitfall.id,
    });
  }

  async function finishStage(index: number, result: StageResult) {
    const terminal = !flow.showMirror && index === flow.stages.length - 1;
    const recorded = flow.run.results[index] ?? result;
    const signal = completionSignal(index, recorded);
    flow.stepCompleted(index, recorded);
    const state = signal ? await send(signal) : undefined;
    if (terminal && mounted.current && (state?.review_due_at || state?.review_status === 'mastered')) onFinish();
  }

  async function retrySave() {
    const events = failed;
    setFailed([]);
    for (const event of events) await send(event);
  }

  const terminal = !flow.showMirror && active === flow.stages.length - 1 && active in flow.run.results;
  const reviewSaved = !!flow.reviewDueAt || flow.reviewStatus === 'mastered';
  const finishButton = reviewSaved ? onFinish : onBack;

  return <section className="lesson-stages" aria-label={t('本块学习流')} tabIndex={-1} ref={shell}>
    <div className="stage-wrap">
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
            {flow.stages.slice(0, flow.progress.visitedThrough + 1).map((stage, index) => (
              <div key={index} hidden={index !== active}>
                <StageRegistry stage={stage} stageNumber={index + 1} nextStageKind={flow.stages[index + 1]?.kind}
                  initialResult={flow.run.results[index]} hasClosingMirror={flow.showMirror && index === flow.stages.length - 1}
                  duelDraft={flow.run.duelDrafts[index]}
                  onDuelDraftChange={draft => flow.saveDuelDraft(index, draft)}
                  fallbackSummary={flow.lesson.hook_summary || atom.goal_statement}
                  fallbackPoints={atom.key_elements}
                  onBack={index > 0 ? () => flow.progress.onChange(index - 1) : undefined}
                  onAsk={onAsk && (question => onAsk(t('【学习上下文】\n知识块：{block}\n知识点：{atom}\n互动舞台：第 {act} 幕\n\n【我的问题】\n{question}', {
                    block: `${block.code} · ${block.short_title}`, atom: atom.name, act: index + 1, question,
                  })))}
                  onStageComplete={result => void finishStage(index, result)}
                  onMisconceptionHit={pitfall => recordPitfall(index, stage, pitfall)} />
              </div>
            ))}
            {showingMirror && <BeforeAfterMirrorStage
              results={stageEvidence} reviewDueAt={flow.reviewDueAt} isSaving={pending > 0}
              reviewStatus={flow.reviewStatus} continuesToNextStep={reviewSaved && !!onContinuePractice}
              blockCode={block.code} onFinish={finishButton} />}
            {(showingMirror || terminal) && !reviewSaved && pending === 0 && !failed.length &&
              <div className="stage-action-dock">
                <button type="button" className="stage-ghost" onClick={onOpenAssessment}>{t('开始本块通关检测')}</button>
                {onContinuePractice
                  ? <button type="button" className="stage-ghost" onClick={onContinuePractice}>{t('继续学习下一步 →')}</button>
                  : terminal && <button type="button" className="stage-ghost" onClick={onBack}>{t('返回知识图谱')}</button>}
              </div>}
            {terminal && reviewSaved && !pending && <div className="stage-action-dock">
              <button type="button" className="stage-primary emerald" onClick={onFinish}>{t('保存并继续 →')}</button>
            </div>}
            {failed.length > 0 && <p role="alert" className="stage-flow-status">
              {t('学习记录暂时无法保存。')}{' '}
              <button type="button" className="stage-ghost" disabled={pending > 0}
                onClick={() => void retrySave()}>{t('重试')}</button>
            </p>}
          </>}
    </div>
  </section>;
}
