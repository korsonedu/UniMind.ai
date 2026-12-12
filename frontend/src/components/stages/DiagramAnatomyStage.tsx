import { useState } from 'react';
import { NodeEdgeCanvas } from './canvases/NodeEdgeCanvas';
import { SlotStripCanvas } from './canvases/SlotStripCanvas';
import { GoldenActions, GoldenStage } from './GoldenStage';
import type { DiagramAnatomyScript, StageProps } from './types';

export function DiagramAnatomyStage({
  stage, stageNumber, initialResult, onBack, onStageComplete,
}: StageProps<DiagramAnatomyScript>) {
  const previous = initialResult?.kind === 'diagram_anatomy' ? initialResult : undefined;
  const [activeId, setActiveId] = useState(previous?.activePartId ?? stage.parts[0].id);
  const [seen, setSeen] = useState(() => new Set(previous?.seenPartIds ?? [activeId]));
  const active = stage.parts.find(part => part.id === activeId) ?? stage.parts[0];

  function selectPart(id: string) {
    setActiveId(id);
    setSeen(previous => new Set([...previous, id]));
  }

  const partByItem = new Map(stage.parts.flatMap(part => part.highlight_ids.map(id => [id, part.id] as const)));
  // A shared example keeps the current explanation when several parts highlight it.
  for (const id of active.highlight_ids) partByItem.set(id, active.id);

  const items = stage.layout === 'node_edge' ? stage.canvas_data.nodes : stage.canvas_data.slots;
  const canvasProps = {
    ariaLabel: stage.title,
    highlights: active.highlight_ids,
    lockedIds: items.filter(item => !partByItem.has(item.id)).map(item => item.id),
    onToggle: (id: string) => selectPart(partByItem.get(id)!),
  };

  return (
    <GoldenStage stageNumber={stageNumber} label="零件拆解台" title={stage.title} lead={stage.lead} terms={stage.inline_terms}>
      <div className="golden-panel golden-split">
        {stage.layout === 'node_edge'
          ? <NodeEdgeCanvas {...stage.canvas_data} {...canvasProps} />
          : <SlotStripCanvas items={stage.canvas_data.slots} {...canvasProps} />}
        <div>
          <div aria-live="polite">
            <strong className="golden-part-title">{active.label}</strong>
            <p className="golden-part-analogy">{active.analogy}</p>
          </div>
          <div className="golden-pills" role="group" aria-label="零件标签">
            {stage.parts.map(part => (
              <button type="button" className="golden-pill" key={part.id} aria-pressed={active.id === part.id}
                data-seen={seen.has(part.id)} onClick={() => selectPart(part.id)}>
                {seen.has(part.id) && active.id !== part.id && <span aria-hidden="true">✓ </span>}{part.label}
              </button>
            ))}
          </div>
        </div>
      </div>
      <GoldenActions onBack={onBack} status={`已认识 ${seen.size} / ${stage.parts.length} 个零件`}
        onNext={() => onStageComplete({ kind: 'diagram_anatomy', seenPartIds: [...seen], activePartId: active.id })} />
    </GoldenStage>
  );
}
