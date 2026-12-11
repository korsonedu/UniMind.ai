export type InlineTerm = {
  term: string;
  definition: string;
  good_example?: string;
  bad_example?: string;
};

export type CanvasLayout = 'node_edge' | 'slots';
export type CanvasState = 'focus' | 'swap' | 'sorted';
export type CanvasItem = { id: string; label: string; tone?: CanvasState; occupied?: boolean };
export type CanvasEdge = { id: string; source_id: string; target_id: string };
export type NodeEdgeData = { nodes: CanvasItem[]; edges: CanvasEdge[] };
export type CanvasPointer = { item_id: string; label: string };
export type CanvasHighlight = { item_id: string; state: CanvasState };

type StageTerms = { inline_terms?: InlineTerm[] };

export type ScenarioDuelScript = StageTerms & {
  kind: 'scenario_duel';
  prompt: string;
  subtitle?: string;
  options: { id: string; icon: string; title: string; desc: string; is_optimal: boolean }[];
  canvas_data?: NodeEdgeData;
  reveal_highlight_ids?: string[];
  reason_gate: {
    question: string;
    options: { id: string; label: string; is_correct: boolean; misconception_tag?: string }[];
  };
  reveal: {
    summary: string;
    inline_terms: InlineTerm[];
    compare_rows: { dim: string; left: string; right: string }[];
    left_title: string;
    right_title: string;
    folded_narration?: string;
  };
};

export type BalanceEngineParams = {
  gresham_ratio: { official_ratio: number; market_ratio: number };
  linear_tradeoff: { slope: number; intercept: number; input: number };
  multiplier_flow: { reserve_ratio: number; excess_reserve_ratio: number; cash_ratio: number };
  discrete_states: { metrics: { label: string; value: number }[] };
};

export type BalanceEngine = keyof BalanceEngineParams;

type BalancePreset<T> = {
  label: string;
  params: T;
  headline: string;
  hoard_text: string;
  dominant_text: string;
  loss_text: string;
};

type FormulaBalanceEngine = Exclude<BalanceEngine, 'discrete_states'>;
type BalanceSimBase = StageTerms & {
  kind: 'balance_sim';
  title: string;
  subtitle: string;
  initial_preset?: number;
};

export type FormulaBalanceSimScript = BalanceSimBase & {
  [Engine in FormulaBalanceEngine]: {
    preset_engine: Engine;
    official_label: string;
    presets: BalancePreset<BalanceEngineParams[Engine]>[];
  };
}[FormulaBalanceEngine];

export type DiscreteBalanceSimScript = BalanceSimBase & {
  preset_engine: 'discrete_states';
  official_label?: string;
  presets: {
    label: string;
    params: BalanceEngineParams['discrete_states'];
    feedback: string;
    nodes?: CanvasItem[];
    edges?: CanvasEdge[];
  }[];
};

export type BalanceSimScript = FormulaBalanceSimScript | DiscreteBalanceSimScript;

export type SpotTheTrapScript = StageTerms & {
  kind: 'spot_the_trap';
  title?: string;
  transfer_check: {
    prompt: string;
    options: { id: string; label: string; is_correct: boolean; feedback: string }[];
  };
  trap_passage: { segments: { id: string; text: string; is_bug: boolean; fix_note?: string; clickable?: boolean }[] };
};

export type AssetSortScript = StageTerms & {
  kind: 'asset_sort';
  prompt: string;
  subtitle?: string;
  buckets: { id: string; title: string; sub: string }[];
  items: { id: string; label: string; target_bucket_id: string; wrong_hint: string }[];
};

export type CustomSandboxScript = { kind: 'custom_sandbox' };
export type DiagramAnatomyScript = StageTerms & {
  kind: 'diagram_anatomy';
  title: string;
  lead: string;
  parts: { id: string; label: string; highlight_ids: string[]; analogy: string }[];
} & (
  | { layout: 'node_edge'; canvas_data: NodeEdgeData }
  | { layout: 'slots'; canvas_data: { slots: CanvasItem[] } }
);

export type SlotBuilderScript = StageTerms & {
  kind: 'slot_builder';
  layout: CanvasLayout;
  prompt: string;
  slots: { id: string; label: string; parent_id?: string }[];
  locked_ids: string[];
  initial_ids?: string[];
  target_ids: string[];
  warmup?: { prompt: string; target_ids: string[]; reveal_term: string; reveal_note: string };
  reveal_term: string;
  reveal_note: string;
  wrong_hint: string;
};

export type StepTraceScript = StageTerms & {
  kind: 'step_trace';
  layout: CanvasLayout;
  title: string;
  lead: string;
  frames: {
    items: CanvasItem[];
    edges?: CanvasEdge[];
    pointers: CanvasPointer[];
    highlights: CanvasHighlight[];
    caption: string;
  }[];
};

export type StageChoice = { id: string; label: string; is_correct: boolean; feedback: string; misconception_tag?: string };

export type FadedDerivationScript = StageTerms & {
  kind: 'faded_derivation';
  title: string;
  lead: string;
  steps: { label: string; expr: string; is_gap?: boolean }[];
  gap_options: StageChoice[];
};

export type DecisionProbeScript = StageTerms & {
  kind: 'decision_probe';
  title: string;
  lead: string;
  clues: { title: string; body: string }[];
  options: StageChoice[];
};

export type FeynmanSkeletonScript = StageTerms & {
  kind: 'feynman_skeleton';
  title: string;
  lead: string;
  blocks: { id: string; text: string; is_required: boolean; decoy_reason?: string }[];
  model_answer_note: string;
};

export type StageItem = { stage_id?: string } & (
  | ScenarioDuelScript | BalanceSimScript | SpotTheTrapScript | AssetSortScript | CustomSandboxScript
  | DiagramAnatomyScript | SlotBuilderScript | StepTraceScript
  | FadedDerivationScript | DecisionProbeScript | FeynmanSkeletonScript
);
export type StageKind = StageItem['kind'];

export type ScenarioDuelResult = {
  kind: 'scenario_duel';
  predictionId: string;
  predictionLabel: string;
  predictionOptimal: boolean;
  reasonId: string;
  reasonLabel: string;
  reasonCorrect: boolean;
};

export type BalanceSimResult = {
  kind: 'balance_sim';
  presetIndex: number;
  presetLabel: string;
};

export type SpotTheTrapResult = {
  kind: 'spot_the_trap';
  transferAnswerId: string;
  transferAnswerLabel: string;
  transferAttempts: number;
  caughtSegmentId: string;
  caughtSegmentText: string;
  trapAttempts: number;
};

export type AssetSortResult = {
  kind: 'asset_sort';
  placements: Record<string, string>;
  firstPlacement?: { itemId: string; itemLabel: string; bucketId: string; bucketTitle: string; correct: boolean };
};

export type StageResult =
  | ScenarioDuelResult | BalanceSimResult | SpotTheTrapResult | AssetSortResult
  | { kind: 'diagram_anatomy'; seenPartIds: string[]; activePartId: string }
  | { kind: 'slot_builder'; occupiedIds: string[] }
  | { kind: 'step_trace'; frameIndex: number }
  | { kind: 'faded_derivation'; answerId: string }
  | { kind: 'decision_probe'; answerId: string }
  | { kind: 'feynman_skeleton'; blockIds: string[] }
  | { kind: 'degraded' };

export type StagePitfall = { id: string; title: string; detail: string };
export type DuelDraft = { predictionId: string; reasonId?: string };

export type StageProps<Script extends StageItem = StageItem> = {
  stage: Script;
  stageNumber: number;
  nextStageKind?: StageKind;
  hasClosingMirror?: boolean;
  initialResult?: StageResult;
  duelDraft?: DuelDraft;
  onDuelDraftChange?: (draft: DuelDraft) => void;
  fallbackSummary?: string;
  fallbackPoints?: string[];
  onAsk?: (question: string) => void;
  onBack?: () => void;
  onStageComplete: (result: StageResult) => void;
  onMisconceptionHit: (pitfall: StagePitfall) => void;
};
