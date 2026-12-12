import { useState } from 'react';
import { NodeEdgeCanvas } from './canvases/NodeEdgeCanvas';
import { SlotStripCanvas } from './canvases/SlotStripCanvas';
import { GoldenActions, GoldenStage } from './GoldenStage';
import { InlineTerms } from './InlineTerms';
import type { SlotBuilderScript, StageProps } from './types';

export function SlotBuilderStage({
  stage, stageNumber, initialResult, onBack, onStageComplete,
}: StageProps<SlotBuilderScript>) {
  const previous = initialResult?.kind === 'slot_builder' ? initialResult : undefined;
  const [inWarmup, setInWarmup] = useState(Boolean(stage.warmup && !previous));
  const initialIds = [...stage.locked_ids, ...(stage.initial_ids ?? [])];
  const [occupied, setOccupied] = useState(() => new Set(
    previous?.occupiedIds ?? (inWarmup ? stage.locked_ids : initialIds),
  ));
  const warmup = inWarmup ? stage.warmup : undefined;
  const phase = warmup ?? stage;
  const occupiedSlots = stage.slots.filter(slot => occupied.has(slot.id));
  const complete = occupied.size === phase.target_ids.length && phase.target_ids.every(id => occupied.has(id));
  const wrong = !warmup && !complete && occupied.size >= phase.target_ids.length;

  function advance() {
    if (warmup) {
      setInWarmup(false);
      setOccupied(new Set(initialIds));
      return;
    }
    onStageComplete({ kind: 'slot_builder', occupiedIds: occupiedSlots.map(slot => slot.id) });
  }

  function toggleSlot(id: string) {
    if (stage.locked_ids.includes(id)) return;
    setOccupied(previous => {
      const next = new Set(previous);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  const items = stage.slots.map(({ id, label }) => ({ id, label }));
  const canvasProps = {
    ariaLabel: '拼装位置',
    activeIds: occupiedSlots.map(slot => slot.id),
    lockedIds: stage.locked_ids,
    onToggle: toggleSlot,
  };
  const terms = stage.inline_terms?.filter(term => term.term !== stage.reveal_term && term.term !== warmup?.reveal_term);

  return (
    <GoldenStage stageNumber={stageNumber} label="动手拼装台" title={phase.prompt} terms={terms}>
      <div className="golden-panel">
        <div className="golden-task">
          <span>点击位置，点亮或取消选择</span>
          <strong>已选 {occupied.size} / {phase.target_ids.length}</strong>
        </div>
        {stage.layout === 'node_edge' ? (
          <NodeEdgeCanvas nodes={items} edges={stage.slots.flatMap(slot =>
            slot.parent_id ? [{ id: `parent:${slot.id}`, source_id: slot.parent_id, target_id: slot.id }] : [],
          )} {...canvasProps} />
        ) : <SlotStripCanvas items={items} {...canvasProps} />}
        {occupiedSlots.length > 0 && (
          <p className="golden-caption golden-builder-caption">已选位置 {occupiedSlots.map(slot => slot.label).join('、')}</p>
        )}
        {complete ? (
          <div className="golden-feedback" data-tone="ok" role="status">
            <strong>拼装完成 · {phase.reveal_term}</strong>
            <p><InlineTerms text={phase.reveal_note} terms={stage.inline_terms} /></p>
          </div>
        ) : wrong ? <p className="golden-feedback" data-tone="warn" role="status">{stage.wrong_hint}</p> : null}
      </div>
      <GoldenActions onBack={onBack} disabled={!complete} localNextLabel={warmup ? '继续拼下一种 →' : undefined} onNext={advance} />
    </GoldenStage>
  );
}
