import { useState } from 'react';
import { GoldenActions, GoldenStage } from './GoldenStage';
import type { FeynmanSkeletonScript, StageProps } from './types';

export function FeynmanSkeletonStage({
  stage, stageNumber, initialResult, onBack, onStageComplete, onMisconceptionHit,
}: StageProps<FeynmanSkeletonScript>) {
  const [pickedIds, setPickedIds] = useState(() =>
    initialResult?.kind === 'feynman_skeleton' ? initialResult.blockIds : [],
  );
  const [decoyIds, setDecoyIds] = useState(() => new Set<string>());
  const [decoyFeedback, setDecoyFeedback] = useState<string>();
  const requiredCount = stage.blocks.filter(block => block.is_required).length;
  const done = pickedIds.length === requiredCount;

  function pickBlock(block: FeynmanSkeletonScript['blocks'][number]) {
    if (block.is_required) {
      setPickedIds(previous => [...previous, block.id]);
      setDecoyFeedback(undefined);
      return;
    }
    const detail = block.decoy_reason ?? '这一块与当前论证无关。';
    setDecoyIds(previous => new Set([...previous, block.id]));
    setDecoyFeedback(detail);
    onMisconceptionHit({ id: block.id, title: block.text, detail });
  }

  return (
    <GoldenStage stageNumber={stageNumber} label="费曼骨架台" title={stage.title} lead={stage.lead} terms={stage.inline_terms}>
      <div className="golden-panel">
        {pickedIds.length > 0 ? (
          <ol className="golden-skeleton" aria-label="答题骨架">
            {pickedIds.map(id => (
              <li key={id} className="golden-block" data-state="picked">{stage.blocks.find(block => block.id === id)?.text}</li>
            ))}
          </ol>
        ) : (
          <div className="golden-skeleton">
            <p className="golden-caption">点选积木，拼出答题骨架（0 / {requiredCount}）</p>
          </div>
        )}
        <div className="golden-blocks" role="group" aria-label="论证积木">
          {stage.blocks.map(block => {
            const picked = pickedIds.includes(block.id);
            const decoy = decoyIds.has(block.id);
            return (
              <button type="button" key={block.id} className="golden-block" aria-pressed={picked}
                data-state={picked ? 'picked' : decoy ? 'decoy' : undefined} disabled={picked || decoy}
                onClick={() => pickBlock(block)}>
                {block.text}
              </button>
            );
          })}
        </div>
        {decoyFeedback && <p className="golden-feedback" data-tone="warn" role="status">{decoyFeedback}</p>}
        {done && <p className="golden-feedback" data-tone="ok" role="status">{stage.model_answer_note}</p>}
      </div>
      <GoldenActions onBack={onBack} disabled={!done} onNext={() => onStageComplete({ kind: 'feynman_skeleton', blockIds: pickedIds })} />
    </GoldenStage>
  );
}
