import { useState } from 'react';
import { GoldenActions, GoldenChoices, GoldenStage } from './GoldenStage';
import type { FadedDerivationScript, StageChoice, StageProps } from './types';

export function FadedDerivationStage({
  stage, stageNumber, initialResult, onBack, onStageComplete, onMisconceptionHit,
}: StageProps<FadedDerivationScript>) {
  const [answer, setAnswer] = useState(() =>
    initialResult?.kind === 'faded_derivation'
      ? stage.gap_options.find(option => option.id === initialResult.answerId)
      : undefined,
  );
  const gapIndex = stage.steps.findIndex(step => step.is_gap);
  const solved = answer?.is_correct === true;

  function pickAnswer(option: StageChoice) {
    setAnswer(option);
    if (!option.is_correct) {
      onMisconceptionHit({ id: option.id, title: option.misconception_tag ?? option.label, detail: option.feedback });
    }
  }

  return (
    <GoldenStage stageNumber={stageNumber} label="阶梯推导台" title={stage.title} lead={stage.lead} terms={stage.inline_terms}>
      <div className="golden-panel">
        <ol className="golden-derivation">
          {stage.steps.map((step, index) => {
            const isGap = index === gapIndex;
            const locked = !solved && index > gapIndex;
            const state = isGap && !solved ? 'gap' : locked ? 'locked' : index >= gapIndex ? 'solved' : undefined;
            return (
              <li key={index} data-state={state}>
                <strong>{step.label}</strong>
                <span>{state === 'gap' ? '请在下方补全' : locked ? '补全空缺后解锁' : step.expr}</span>
              </li>
            );
          })}
        </ol>
        <GoldenChoices options={stage.gap_options} selected={answer} onPick={pickAnswer} />
        {answer && <p className="golden-feedback" data-tone={solved ? 'ok' : 'warn'} role="status">{answer.feedback}</p>}
      </div>
      <GoldenActions onBack={onBack} disabled={!solved} onNext={() => {
        if (answer?.is_correct) onStageComplete({ kind: 'faded_derivation', answerId: answer.id });
      }} />
    </GoldenStage>
  );
}
