import { Component, type ComponentType, type ReactNode } from 'react';
import { AssetSortStage } from './AssetSortStage';
import { BalanceSimStage } from './BalanceSimStage';
import { ScenarioDuelStage } from './ScenarioDuelStage';
import { SpotTheTrapStage } from './SpotTheTrapStage';
import type { StageItem, StageKind, StageProps } from './types';
import './stages.css';

function cleanPoint(value: unknown): value is string {
  return typeof value === 'string' && !/^[-‐‑‒–—―−－…\s]*$/u.test(value);
}

function StageFallback({ fallbackSummary, fallbackPoints, onStageComplete }: StageProps) {
  const points = Array.isArray(fallbackPoints) ? fallbackPoints.filter(cleanPoint) : [];
  return (
    <section className="stage-scene">
      <div className="stage-fallback">
        <h2 className="stage-headline">本幕要点</h2>
        {cleanPoint(fallbackSummary) ? <p className="stage-lead">{fallbackSummary}</p>
          : !points.length && <p className="stage-lead">你可以继续学习下一幕。</p>}
        {points.length > 0 && <ul>{points.map((point, index) => <li key={index}>{point}</li>)}</ul>}
      </div>
      <div className="stage-action-dock">
        <button type="button" className="stage-primary accent" onClick={() => onStageComplete({ kind: 'degraded' })}>
          继续学习 →
        </button>
      </div>
    </section>
  );
}

export class StageErrorBoundary extends Component<{ fallback: ReactNode; children: ReactNode }, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  render() {
    return this.state.failed ? this.props.fallback : this.props.children;
  }
}

function stageRenderer<Kind extends StageKind>(
  kind: Kind, Renderer: ComponentType<StageProps<Extract<StageItem, { kind: Kind }>>>,
): ComponentType<StageProps> {
  return function RegisteredStage({ stage, ...props }: StageProps) {
    if (stage.kind !== kind) throw new Error('Stage renderer does not match the script');
    return <Renderer stage={stage as Extract<StageItem, { kind: Kind }>} {...props} />;
  };
}

// eslint-disable-next-line react-refresh/only-export-components -- the registry is a public plugin contract.
export const STAGE_REGISTRY: Record<StageKind, ComponentType<StageProps>> = {
  scenario_duel: stageRenderer('scenario_duel', ScenarioDuelStage),
  balance_sim: stageRenderer('balance_sim', BalanceSimStage),
  spot_the_trap: stageRenderer('spot_the_trap', SpotTheTrapStage),
  asset_sort: stageRenderer('asset_sort', AssetSortStage),
  custom_sandbox: StageFallback,
};

function canRender(stage: StageItem) {
  switch (stage.kind) {
    case 'scenario_duel':
      return cleanPoint(stage.prompt) &&
        Array.isArray(stage.options) && stage.options.length === 2 &&
        Array.isArray(stage.reason_gate?.options) && stage.reason_gate.options.length > 1 &&
        cleanPoint(stage.reveal?.summary) &&
        cleanPoint(stage.reveal.left_title) && cleanPoint(stage.reveal.right_title) &&
        Array.isArray(stage.reveal?.compare_rows) && stage.reveal.compare_rows.length > 0 &&
        stage.reveal.compare_rows.every(row => row && cleanPoint(row.dim) && cleanPoint(row.left) &&
          cleanPoint(row.right) && row.left.trim() !== row.right.trim());
    case 'balance_sim':
      return Array.isArray(stage.presets) && stage.presets.length === 3 && stage.presets.every(preset => preset &&
        cleanPoint(preset.label) && cleanPoint(preset.headline) && cleanPoint(preset.hoard_text) &&
        cleanPoint(preset.dominant_text) && cleanPoint(preset.loss_text));
    case 'spot_the_trap': {
      const segments = stage.trap_passage?.segments;
      if (!Array.isArray(segments)) return false;
      const bugs = segments.filter(segment => segment?.is_bug === true);
      return Array.isArray(stage.transfer_check?.options) && stage.transfer_check.options.length > 1 &&
        bugs.length === 1 && bugs[0].clickable !== false && cleanPoint(bugs[0].fix_note) &&
        segments.every(segment => segment && cleanPoint(segment.text));
    }
    case 'asset_sort':
      return cleanPoint(stage.prompt) && Array.isArray(stage.buckets) && stage.buckets.length > 1 &&
        stage.buckets.every(bucket => bucket && cleanPoint(bucket.title) && cleanPoint(bucket.sub)) &&
        Array.isArray(stage.items) && stage.items.length > 0 &&
        stage.items.every(item => item && cleanPoint(item.label) && cleanPoint(item.wrong_hint) &&
          stage.buckets.some(bucket => bucket.id === item.target_bucket_id));
    case 'custom_sandbox':
      return true;
  }
}

export function StageRegistry(props: StageProps) {
  const { stage, stageNumber } = props;
  const Renderer = stage && Object.hasOwn(STAGE_REGISTRY, stage.kind) && canRender(stage) ? STAGE_REGISTRY[stage.kind] : StageFallback;
  return (
    <StageErrorBoundary key={`${stageNumber}:${stage?.kind}`} fallback={<StageFallback {...props} />}>
      <Renderer {...props} />
    </StageErrorBoundary>
  );
}
