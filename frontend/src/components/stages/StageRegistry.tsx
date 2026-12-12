import { Component, type ComponentType, type ReactNode } from 'react';
import { t } from '@/i18n';
import { AssetSortStage } from './AssetSortStage';
import { BalanceSimStage } from './BalanceSimStage';
import { DecisionProbeStage } from './DecisionProbeStage';
import { DiagramAnatomyStage } from './DiagramAnatomyStage';
import { FadedDerivationStage } from './FadedDerivationStage';
import { FeynmanSkeletonStage } from './FeynmanSkeletonStage';
import { ScenarioDuelStage } from './ScenarioDuelStage';
import { SlotBuilderStage } from './SlotBuilderStage';
import { StepTraceStage } from './StepTraceStage';
import { SpotTheTrapStage } from './SpotTheTrapStage';
import { StageSubmitButton, StageSubmitScope } from './StageSubmitButton';
import type { StageChoice, StageItem, StageKind, StageProps } from './types';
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
        {cleanPoint(fallbackSummary) && <p className="stage-lead">{fallbackSummary}</p>}
        {points.length > 0 && <ul>{points.map((point, index) => <li key={index}>{point}</li>)}</ul>}
      </div>
      <div className="stage-action-dock">
        <StageSubmitButton className="stage-primary accent" onClick={() => onStageComplete({ kind: 'degraded' })}>
          继续学习 →
        </StageSubmitButton>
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
  diagram_anatomy: stageRenderer('diagram_anatomy', DiagramAnatomyStage),
  slot_builder: stageRenderer('slot_builder', SlotBuilderStage),
  step_trace: stageRenderer('step_trace', StepTraceStage),
  faded_derivation: stageRenderer('faded_derivation', FadedDerivationStage),
  decision_probe: stageRenderer('decision_probe', DecisionProbeStage),
  feynman_skeleton: stageRenderer('feynman_skeleton', FeynmanSkeletonStage),
  custom_sandbox: StageFallback,
};

function canRenderChoices(options: StageChoice[]) {
  return Array.isArray(options) && options.length >= 2 && options.filter(option => option?.is_correct).length === 1;
}

function canRender(stage: StageItem) {
  switch (stage.kind) {
    case 'scenario_duel':
      return cleanPoint(stage.prompt) &&
        Array.isArray(stage.options) && stage.options.length >= 2 && stage.options.length <= 4 &&
        Array.isArray(stage.reason_gate?.options) && stage.reason_gate.options.length > 1 &&
        cleanPoint(stage.reveal?.summary) &&
        cleanPoint(stage.reveal.left_title) && cleanPoint(stage.reveal.right_title) &&
        Array.isArray(stage.reveal?.compare_rows) && stage.reveal.compare_rows.length > 0 &&
        stage.reveal.compare_rows.every(row => row && cleanPoint(row.dim) && cleanPoint(row.left) &&
          cleanPoint(row.right) && row.left.trim() !== row.right.trim());
    case 'balance_sim':
      if (!Array.isArray(stage.presets) || stage.presets.length !== 3) return false;
      if (stage.preset_engine === 'discrete_states') {
        return stage.presets.every(preset => preset && cleanPoint(preset.label) && cleanPoint(preset.feedback) &&
          Array.isArray(preset.params?.metrics) && preset.params.metrics.length === 3 &&
          preset.params.metrics.every(metric => metric && cleanPoint(metric.label) && Number.isFinite(metric.value)));
      }
      return stage.presets.every(preset => preset &&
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
    case 'diagram_anatomy':
      return Array.isArray(stage.parts) && stage.parts.length >= 2;
    case 'slot_builder':
      return Array.isArray(stage.slots) && Array.isArray(stage.target_ids) && stage.target_ids.length > 0;
    case 'step_trace':
      return Array.isArray(stage.frames) && stage.frames.length >= 2;
    case 'faded_derivation':
      return Array.isArray(stage.steps) && stage.steps.filter(step => step?.is_gap).length === 1 &&
        canRenderChoices(stage.gap_options);
    case 'decision_probe':
      return Array.isArray(stage.clues) && stage.clues.length >= 2 && canRenderChoices(stage.options);
    case 'feynman_skeleton':
      return Array.isArray(stage.blocks) && stage.blocks.filter(block => block?.is_required).length >= 2 &&
        stage.blocks.some(block => block?.is_required === false);
    case 'custom_sandbox':
      return true;
  }
}

export function StageRegistry(props: StageProps) {
  const { stage, stageNumber, hasClosingMirror } = props;
  const Renderer = stage && Object.hasOwn(STAGE_REGISTRY, stage.kind) && canRender(stage) ? STAGE_REGISTRY[stage.kind] : StageFallback;
  const scene = (
    <StageErrorBoundary key={`${stageNumber}:${stage?.kind}`} fallback={<StageFallback {...props} />}>
      <Renderer {...props} />
    </StageErrorBoundary>
  );
  if (!hasClosingMirror) return scene;

  const kind = Renderer === StageFallback ? undefined : stage.kind;
  const label = kind === 'spot_the_trap' ? '完成检验，查看我的认知对比 →'
    : kind === 'asset_sort' ? '完成归类，查看我的认知对比 →' : '查看我的认知对比 →';
  return <StageSubmitScope action={{ label: t(label), submitted: false }}>{scene}</StageSubmitScope>;
}
