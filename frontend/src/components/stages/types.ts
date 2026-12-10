export type ScenarioDuelScript = {
  kind: 'scenario_duel';
  prompt: string;
  subtitle?: string;
  options: { id: string; icon: string; title: string; desc: string; is_optimal: boolean }[];
  reason_gate: {
    question: string;
    options: { id: string; label: string; is_correct: boolean; misconception_tag?: string }[];
  };
  reveal: {
    summary: string;
    inline_terms: { term: string; definition: string }[];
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

export type BalanceSimScript = {
  kind: 'balance_sim';
  title: string;
  subtitle: string;
  official_label: string;
  initial_preset?: number;
} & {
  [Engine in BalanceEngine]: {
    preset_engine: Engine;
    presets: BalancePreset<BalanceEngineParams[Engine]>[];
  };
}[BalanceEngine];

export type SpotTheTrapScript = {
  kind: 'spot_the_trap';
  title?: string;
  transfer_check: {
    prompt: string;
    options: { id: string; label: string; is_correct: boolean; feedback: string }[];
  };
  trap_passage: { segments: { id: string; text: string; is_bug: boolean; fix_note?: string; clickable?: boolean }[] };
};

export type AssetSortScript = {
  kind: 'asset_sort';
  prompt: string;
  subtitle?: string;
  buckets: { id: string; title: string; sub: string }[];
  items: { id: string; label: string; target_bucket_id: string; wrong_hint: string }[];
};

export type CustomSandboxScript = { kind: 'custom_sandbox' };
export type StageItem = ScenarioDuelScript | BalanceSimScript | SpotTheTrapScript | AssetSortScript | CustomSandboxScript;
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

export type StageResult = ScenarioDuelResult | BalanceSimResult | SpotTheTrapResult | AssetSortResult | { kind: 'degraded' };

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
