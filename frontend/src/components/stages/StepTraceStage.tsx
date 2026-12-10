import { useState } from 'react';
import { NodeEdgeCanvas } from './canvases/NodeEdgeCanvas';
import { SlotStripCanvas } from './canvases/SlotStripCanvas';
import { GoldenActions, GoldenStage } from './GoldenStage';
import type { StageProps, StepTraceScript } from './types';

export function StepTraceStage({ stage, stageNumber, initialResult, onBack, onStageComplete }: StageProps<StepTraceScript>) {
  const lastFrame = stage.frames.length - 1;
  const [frameIndex, setFrameIndex] = useState(initialResult?.kind === 'step_trace' ? initialResult.frameIndex : 0);
  const [reachedEnd, setReachedEnd] = useState(frameIndex === lastFrame);
  const frame = stage.frames[frameIndex];

  function advance() {
    const next = frameIndex === lastFrame ? 0 : frameIndex + 1;
    setFrameIndex(next);
    if (next === lastFrame) setReachedEnd(true);
  }

  const items = frame.items.map(item => ({
    ...item,
    tone: frame.highlights.find(highlight => highlight.item_id === item.id)?.state ?? item.tone,
  }));

  return (
    <GoldenStage stageNumber={stageNumber} label="单步推进器" title={stage.title} lead={stage.lead} terms={stage.inline_terms}>
      <div className="golden-panel">
        {stage.layout === 'node_edge'
          ? <NodeEdgeCanvas nodes={items} edges={frame.edges ?? []} pointers={frame.pointers} ariaLabel={stage.title}
              highlights={(frame.edges ?? []).filter(edge => frame.highlights.some(highlight => highlight.item_id === edge.id))
                .map(edge => edge.id)} />
          : <SlotStripCanvas items={items} pointers={frame.pointers} ariaLabel={stage.title} />}
        <p key={frameIndex} className="golden-feedback" role="status">{frame.caption}</p>
        <div className="golden-step-controls">
          <button type="button" className="golden-ghost" disabled={frameIndex === 0}
            onClick={() => setFrameIndex(index => index - 1)}>← 上一步</button>
          <span className="golden-caption">步骤 {frameIndex + 1} / {stage.frames.length}</span>
          <button type="button" className="golden-primary" onClick={advance}>
            {frameIndex === lastFrame ? '↺ 重新演示' : '推进下一步 →'}
          </button>
        </div>
      </div>
      <GoldenActions onBack={onBack} disabled={!reachedEnd}
        onNext={() => onStageComplete({ kind: 'step_trace', frameIndex: lastFrame })} />
    </GoldenStage>
  );
}
