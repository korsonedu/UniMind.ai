import { useState } from 'react';
import { GoldenActions, GoldenChoices, GoldenStage } from './GoldenStage';
import type { DecisionProbeScript, StageChoice, StageProps } from './types';

export function DecisionProbeStage({
  stage, stageNumber, initialResult, onBack, onStageComplete, onMisconceptionHit,
}: StageProps<DecisionProbeScript>) {
  const [answer, setAnswer] = useState(() =>
    initialResult?.kind === 'decision_probe'
      ? stage.options.find(option => option.id === initialResult.answerId)
      : undefined,
  );
  const [openClues, setOpenClues] = useState(() => new Set([0]));

  function pickAnswer(option: StageChoice) {
    setAnswer(option);
    if (!option.is_correct) {
      onMisconceptionHit({ id: option.id, title: option.misconception_tag ?? option.label, detail: option.feedback });
    }
  }

  return (
    <GoldenStage stageNumber={stageNumber} label="线索诊断台" title={stage.title} lead={stage.lead} terms={stage.inline_terms}>
      <div className="golden-panel">
        <div className="golden-clues">
          {stage.clues.map((clue, index) => {
            const open = openClues.has(index);
            return (
              <button type="button" className="golden-clue" key={index} aria-expanded={open}
                disabled={open} onClick={() => setOpenClues(previous => new Set([...previous, index]))}>
                <strong>{clue.title}</strong>
                <span>{open ? clue.body : '点击翻开线索'}</span>
              </button>
            );
          })}
        </div>
        <GoldenChoices options={stage.options} selected={answer} onPick={pickAnswer} />
        {answer && <p className="golden-feedback" data-tone={answer.is_correct ? 'ok' : 'warn'} role="status">{answer.feedback}</p>}
      </div>
      <GoldenActions onBack={onBack} disabled={!answer?.is_correct} onNext={() => {
        if (answer?.is_correct) onStageComplete({ kind: 'decision_probe', answerId: answer.id });
      }} />
    </GoldenStage>
  );
}
