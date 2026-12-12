import { useId, useState } from 'react';
import { InlineTerms } from './InlineTerms';
import { StageSubmitButton } from './StageSubmitButton';
import type { StageProps } from './types';
import './SpotTheTrapStage.css';

type TrapStage = Extract<StageProps['stage'], { kind: 'spot_the_trap' }>;
type TransferOption = TrapStage['transfer_check']['options'][number];
type TrapSegment = TrapStage['trap_passage']['segments'][number];

export function SpotTheTrapStage({
  stage, stageNumber, nextStageKind, initialResult, onStageComplete, onMisconceptionHit,
}: StageProps<TrapStage>) {
  const transferQuestionId = useId();
  const trapQuestionId = useId();
  const prior = initialResult?.kind === 'spot_the_trap' ? initialResult : undefined;
  const [transfer, setTransfer] = useState<{ answer?: TransferOption; attempts: number }>(() => {
    const answer = stage.transfer_check.options.find(option => option.id === prior?.transferAnswerId);
    return { answer, attempts: prior?.transferAttempts ?? 0 };
  });
  const [trap, setTrap] = useState<{ answer?: TrapSegment; attempts: number; wrongIds: Set<string> }>(() => {
    const answer = stage.trap_passage.segments.find(segment => segment.id === prior?.caughtSegmentId);
    return { answer, attempts: prior?.trapAttempts ?? 0, wrongIds: new Set() };
  });
  const transferAnswer = transfer.answer;
  const trapAnswer = trap.answer;
  const transferPassed = transferAnswer?.is_correct === true;
  const trapPassed = trapAnswer?.is_bug === true;
  const finishLabel = nextStageKind ? '完成检验，进入下一幕 →' : '完成检验 →';

  function pickTrap(segment: TrapSegment) {
    if (trapPassed) return;
    setTrap(previous => ({
      answer: segment,
      attempts: previous.attempts + 1,
      wrongIds: segment.is_bug ? previous.wrongIds : new Set([...previous.wrongIds, segment.id]),
    }));
    if (segment.is_bug && segment.fix_note) {
      onMisconceptionHit({
        id: segment.id,
        title: '抓虫排雷',
        detail: segment.fix_note,
      });
    }
  }

  function complete() {
    if (!transferAnswer?.is_correct || !trapAnswer?.is_bug) return;
    onStageComplete({
      kind: 'spot_the_trap',
      transferAnswerId: transferAnswer.id,
      transferAnswerLabel: transferAnswer.label,
      transferAttempts: transfer.attempts,
      caughtSegmentId: trapAnswer.id,
      caughtSegmentText: trapAnswer.text,
      trapAttempts: trap.attempts,
    });
  }

  return (
    <section className="stage-scene">
      <p className="stage-kicker">
        <span className="stage-kicker-pill">第 {stageNumber} 幕 · 真掌握检验</span>
        换壳迁移 + 15 秒当老师抓虫
      </p>
      <h2 className="stage-headline">{stage.title ?? '换个情景，再找出笔记里的错误'}</h2>

      <section className="stage-reason neutral" aria-labelledby={transferQuestionId}>
        <h3 className="stage-reason-question" id={transferQuestionId}>
          1. 换壳迁移：<InlineTerms text={stage.transfer_check.prompt} terms={stage.inline_terms} showUnmatched />
        </h3>
        <div className="stage-reason-options">
          {stage.transfer_check.options.map((option, index) => {
            const picked = transferAnswer?.id === option.id;
            const result = picked ? (option.is_correct ? ' right' : ' wrong') : '';
            return (
              <button
                key={option.id}
                type="button"
                className={`stage-reason-option${result}`}
                aria-pressed={picked}
                disabled={transferPassed}
                onClick={() => setTransfer(previous => ({ answer: option, attempts: previous.attempts + 1 }))}
              >
                <span className="stage-option-key">{String.fromCharCode(65 + index)}.</span>
                <span>{option.label}</span>
              </button>
            );
          })}
        </div>
        <p className={`stage-transfer-feedback${transferPassed ? ' success' : ''}`} role="status">
          {transferAnswer?.feedback}
        </p>
      </section>

      <section aria-labelledby={trapQuestionId}>
        <h3 className="stage-trap-instruction" id={trapQuestionId}>
          2. 抓虫排雷：下面这段复盘笔记藏了 <strong>1 句致命错误</strong>，直接点击那句话把它揪出来！
        </h3>
        <p className="stage-trap-note">
          {stage.trap_passage.segments.map(segment => {
            if (segment.clickable === false) return <span key={segment.id}>{segment.text}</span>;
            const picked = segment.id === trapAnswer?.id || trap.wrongIds.has(segment.id);
            const result = picked ? (segment.is_bug ? ' caught' : ' wrong-pick') : '';
            return (
              <span
                key={segment.id}
                className={`stage-trap-segment${result}`}
                role="button"
                tabIndex={trapPassed ? -1 : 0}
                aria-disabled={trapPassed}
                aria-pressed={picked}
                onClick={() => pickTrap(segment)}
                onKeyDown={event => {
                  if (event.key !== 'Enter' && event.key !== ' ') return;
                  event.preventDefault();
                  if (!event.repeat) pickTrap(segment);
                }}
              >
                {segment.text}
              </span>
            );
          })}
        </p>
        <p className={`stage-trap-feedback${trapPassed ? ' success' : ''}`} role="status">
          {trapPassed ? (
            <>🎯 <strong>精准揪出 Bug！</strong>{trapAnswer.fix_note}</>
          ) : trapAnswer ? '这句是对的哦，再看看哪一句有错误？' : null}
        </p>
      </section>

      <div className="stage-action-dock">
        <StageSubmitButton className="stage-primary emerald" disabled={!transferPassed || !trapPassed} onClick={complete}>
          {finishLabel}
        </StageSubmitButton>
      </div>
    </section>
  );
}
