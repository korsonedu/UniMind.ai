import type { LearningTask } from '@/components/LearningTasksPanel';
import type { VisualData } from '@/pages/xiaoyu/visuals';
import type { StageItem } from '@/components/stages/types';
export type BuildArchetype =
  | 'auto'
  | 'institution_mechanism_theory'
  | 'formula_derivation_chain'
  | 'taskflow_diagnostic_tree'
  | 'case_synthesis_deduction';

export const BUILD_ARCHETYPE_LABELS: Record<BuildArchetype, string> = {
  auto: '自动识别结构范式（推荐）',
  institution_mechanism_theory: '制度 · 机制 · 理论辨析型',
  formula_derivation_chain: '公式 · 推导 · 定量演绎型',
  taskflow_diagnostic_tree: '流程 · 排障 · 实务作业型',
  case_synthesis_deduction: '案例 · 要件 · 综合推演型',
};

export function isBuildArchetype(value: unknown): value is BuildArchetype {
  return typeof value === 'string' && Object.hasOwn(BUILD_ARCHETYPE_LABELS, value);
}

export type BuildStatus = 'PENDING' | 'RUNNING' | 'STREAMING' | 'COMPLETED' | 'FAILED' | 'PAUSED' | 'CANCELLED';
export type MaterializationStatus = 'skeleton' | 'generating' | 'ready' | 'failed';
export type IntentMode = 'quick_concept' | 'hands_on' | 'deep_exam';
export type BaselineLevel = 'beginner' | 'intermediate' | 'advanced';
export type LearnerSignalEvent = 'quick_check_first_try_pass' | 'need_intuition' | 'fast_forward' | 'misconception';

export interface KnowledgeBuildAnchors {
  intent_mode?: IntentMode;
  baseline_level?: BaselineLevel;
  custom_note?: string;
}

export interface LearnerSignal extends KnowledgeBuildAnchors {
  effective_depth?: BaselineLevel;
  fast_forward_blocks?: string[];
  intuition_requests?: number;
  misconception_tags?: string[];
  [key: string]: unknown;
}

export interface LearnerSignalReport {
  block_code: string;
  event: LearnerSignalEvent;
  detail?: string | Record<string, unknown>;
}

export const BUILD_STAGE_LABELS = new Map([
  ['dispatch', '正在识别学科结构'],
  ['streaming_seed', '正在勾画图谱…'],
  ['streaming_entry', '正在生成入口知识块…'],
  ['blocks_and_graph', '正在规划知识块与块间关系'],
  ['block_internals', '正在生成块内知识点与学习步骤'],
  ['streaming_blocks', '知识块生长中'],
  ['publication', '正在发布知识图谱'],
  ['completed', '发布完成'],
]);

export const BUILD_STOP_LABELS = new Map([
  ['worker_time_window', '本轮执行时间已到，构建已暂停'],
  ['user_cancelled', '构建已取消'],
]);

export type MotherTreeBuildTrack = 'auto' | 'fast' | 'full' | 'ungrounded' | 'canonical';
export type MotherTreeGroundingMode = 'source_grounded' | 'ungrounded' | 'canonical_import';

export interface BuildStats {
  atom_count?: number;
  atom_edge_count?: number;
  block_count?: number;
  module_count?: number;
  layer_count?: number;
  step_count?: number;
  interface_count?: number;
  [key: string]: unknown;
}

export interface BuildSummary {
  requirements: Record<string, unknown>;
  id: string;
  subject: string;
  status: BuildStatus;
  can_resume: boolean;
  current_stage: string;
  archetype: string;
  dispatch_profile: Record<string, unknown>;
  build_track: MotherTreeBuildTrack;
  grounding_mode: MotherTreeGroundingMode;
  project_id: number | null;
  parent_build_id: string | null;
  source_ids: string[];
  version: number;
  stats: BuildStats;
  planned_blocks?: number;
  completed_blocks?: number;
  learner_signal?: LearnerSignal;
  priority_block_codes?: string[];
  last_progress_at?: string | null;
  stop_reason?: string;
  error_message: string;
  created_at: string;
  updated_at: string;
  completed_at: string | null;
}

export interface TreeModule {
  id: number;
  parent: number | null;
  code: string;
  title: string;
  path: string;
  depth: number;
  order: number;
}

export type AtomDifficultyTier = 'L1' | 'L2' | 'L3';

export interface AtomDifficultyInfo {
  tier: AtomDifficultyTier;
  label: string;
  shortLabel: string;
}

export interface BlockDifficultySummary {
  L1: number;
  L2: number;
  L3: number;
}

export interface EnsureBlockProjectResponse {
  project_id: number;
  conversation_id: string | null;
  bot_id: number | null;
  project_name: string;
  status: 'active' | 'preparing' | 'paused' | 'completed';
  block_id: number;
  atom_id: number | null;
}

export interface TreeAtomPoint {
  id: number;
  module: number;
  code: string;
  name: string;
  goal_statement: string;
  parent_path: string;
  goal_type: string;
  granularity_minutes: number;
  cognitive_level: string;
  difficulty_tier?: AtomDifficultyTier;
  difficulty_label?: string;
  key_elements: string[];
  prerequisites_hint: string[];
  common_misconceptions: string[];
  branch_condition: string;
  order: number;
  kind: string;
  overview_role: 'intro' | 'synthesis' | 'concrete';
  point_question: string;
  parent_question: string;
  covered_concepts: string[];
  source_support_count: number;
  core_level: string;
  coverage_tier: string;
}

export interface TreeAtomEdge {
  id: number;
  from_atom: number;
  to_atom: number;
  edge_strength: 'strong' | 'weak' | 'contrast' | 'bidirectional';
  relation_label: string;
  rationale: string;
  confidence: number;
  similarity: number;
}

export interface BlockIntraLine {
  from_atom_code: string;
  to_atom_code: string;
  kind: 'progression' | 'contrast';
  reason: string;
}

export interface BlockStepAtom {
  atom: number;
  membership_type: 'core' | 'extension';
  position: number;
}

export interface BlockStep {
  id: number;
  step_index: number;
  step_title: string;
  step_role: string;
  branch_condition: string;
  intra_lines: BlockIntraLine[];
  step_atoms: BlockStepAtom[];
}

export interface BlockNodeShape {
  entry?: boolean;
  overview?: boolean;
  merge?: boolean;
  start?: boolean;
  end?: boolean;
  [key: string]: boolean | undefined;
}

export interface LearningBlock {
  resources?: BlockResourceItem[];
  difficulty_summary?: BlockDifficultySummary;
  id: number;
  code: string;
  short_title: string;
  narrative_summary: string;
  core_question: string;
  structure_type: string;
  intra_lines: BlockIntraLine[];
  layer: number;
  contraction_group: string;
  is_entry_block: boolean;
  node_shape: BlockNodeShape;
  order: number;
  materialization_status?: MaterializationStatus;
  materialization_error?: string;
  priority?: number;
  has_source_alignment?: boolean;
  steps: BlockStep[];
}

export interface BlockRetention {
  retention: number;
  state: 'fresh' | 'fading' | 'rusty';
  stability_days: number;
  last_reviewed_at: string;
}

export type BlockRetentionMap = Record<number, BlockRetention>;

export interface BuildRetention {
  blocks: BlockRetentionMap;
  due_block_ids: number[];
  assessment_due_block_ids?: number[];
  streak_days: number;
}

type GraphRechargeQuestionContent = {
  block_id: number;
  block_title: string;
  prompt: string;
  choices: string[];
};

export type GraphRechargeQuestion = GraphRechargeQuestionContent & (
  | { review_id?: never; correct_index: number; explanation: string; choice_feedback?: string[] }
  | { review_id: number; correct_index?: never; explanation?: never; choice_feedback?: never }
);

export interface GraphRechargePrepareResult {
  questions: GraphRechargeQuestion[];
  unavailable_block_ids?: number[];
}

export interface GraphRechargeCompleteResult extends BlockRetention {
  block_id: number;
  next_review_days: number;
  streak_days: number;
  passed?: true;
  explanation?: string;
}

export type GraphRechargeAnswerResult = GraphRechargeCompleteResult | { passed: false; feedback: string };

export interface BlockEdge {
  id: number;
  from_block: number;
  to_block: number;
  edge_kind: 'unidirectional' | 'bidirectional';
  directness_score: number;
  hard_constraint_count: number;
  hard_net: number;
  similarity: number;
  is_retained: boolean;
  exclusion_reason: string;
  rationale: string;
}

export interface CrossBlockInterface {
  id: number;
  block_edge: number | null;
  from_block: number | null;
  to_block: number | null;
  from_atom: number;
  to_atom: number;
  target_step: number | null;
  target_step_index: number | null;
  interface_role: string;
  bridge_explanation: string;
}

export interface KnowledgeTreeBuildDetail extends BuildSummary {
  can_adjust?: boolean;
  region_pref?: 'cn' | 'intl';
  modules: TreeModule[];
  atoms: TreeAtomPoint[];
  atom_edges: TreeAtomEdge[];
  blocks: LearningBlock[];
  block_edges: BlockEdge[];
  interfaces: CrossBlockInterface[];
}

export type IntakeMode = 'card' | 'chat';
export interface IntakeCardOption { value: string; label: string; description: string }
export interface IntakeCard {
  id: string; dimension: 'goal' | 'scope' | 'depth' | 'prior_knowledge'; title: string; question: string;
  multi_select: boolean; options: IntakeCardOption[]; allow_custom: boolean;
}
export interface DiagnosticProbeQuestion {
  id: string; question_id: number | null; kp_id: number | null; topic: string; stem: string;
  options: { key: string; label: string }[]; correct_answer: string; explanation: string;
  source: 'question_bank' | 'ai_probe'; signed_payload: string;
}
export interface CatalogModule { code: string; name: string; level: string }
export interface CatalogEdge { source: string; target: string; edge_type: string }
export interface CatalogMatchSummary {
  matched_subject: string | null; existing_modules: CatalogModule[]; module_count: number; kp_count: number; edge_count: number;
  existing_edges: CatalogEdge[];
  assessed_kp_count: number; avg_mastery: number; mastered_topics: string[]; weak_topics: string[]; needs_diagnostic: boolean;
}
export interface BaselineSummary {
  answered_count: number; correct_count: number; accuracy: number; known_topics: string[]; gap_topics: string[];
  self_report: string; entry_strategy: string; assessed_kp_count: number; avg_mastery: number;
  mastered_topics: string[]; weak_topics: string[];
  results: { id: string; selected_answer: string; correct: boolean; correct_answer: string; explanation: string }[];
}
export interface BuildScaleBudget {
  preset: 'compact' | 'standard';
  min_top_level_modules: number; max_top_level_modules: number;
  min_blocks: number; max_blocks: number;
}
export interface RequirementsDraft extends Record<string, unknown> {
  learning_goal: string; recommended_archetype: BuildArchetype; scope_inclusions: string[]; scope_exclusions: string[];
  depth_preference: string; learner_background: string; baseline_summary: BaselineSummary;
  suggested_entry_topics: string[]; seed_modules: CatalogModule[]; seed_edges: CatalogEdge[];
  scale_budget?: BuildScaleBudget;
}
export interface IntakeRequestPayload {
  subject: string; mode: IntakeMode; project_id?: number; source_ids?: string[];
  messages?: { role: 'user' | 'assistant'; content: string }[];
  card_answers?: Record<string, { selected: string[]; custom: string }>; self_report?: string;
  diagnostic_questions?: DiagnosticProbeQuestion[]; diagnostic_answers?: Record<string, string>;
}
export interface IntakeResponsePayload {
  subject: string; mode: IntakeMode; catalog_match: CatalogMatchSummary; needs_diagnostic: boolean;
  cards: IntakeCard[]; diagnostic_questions: DiagnosticProbeQuestion[]; assistant_reply: string;
  requirements_draft: RequirementsDraft; ready_to_build: boolean;
}

export type BlockQuizMode = 'objective' | 'challenge';
export type AssetTrack = 'spine' | 'spotlight' | 'wiki';
export type AssetSourceKind = 'course' | 'library' | 'web' | 'bilibili' | 'github' | 'wikipedia' | 'youtube';
export type PedagogicalRole = '' | 'series_episode' | 'concept_intuition' | 'core_derivation' | 'worked_example' | 'wiki_reference';

export interface PublicAssetSegment {
  index: number;
  title: string;
  url: string;
  locator: string;
  summary: string;
}

export interface PublicAssetCatalogItem {
  id: number;
  subject: string;
  title: string;
  url: string;
  source_kind: AssetSourceKind;
  asset_track: AssetTrack;
  pedagogical_role: string;
  region_scope: 'cn' | 'intl' | 'global';
  description: string;
  topic_keywords: string[];
  segments: PublicAssetSegment[];
  created_at: string;
}

export interface WikiCandidateItem {
  title: string;
  url: string;
  summary: string;
  source_kind: 'wikipedia';
  asset_track: 'wiki';
  pedagogical_role: string;
  locator: string;
  region_scope: 'cn' | 'intl' | 'global';
}

export interface TreePublicAssetsResponse {
  region_pref: 'cn' | 'intl';
  catalog_assets: PublicAssetCatalogItem[];
  albums: { id: number; name: string; description: string; course_count: number }[];
  wiki_candidates: WikiCandidateItem[];
  mounted_summary: { spine_count: number; spotlight_count: number; wiki_count: number };
}

export interface TreePublicAssetImportPayload {
  url?: string;
  title?: string;
  asset_track?: AssetTrack;
  pedagogical_role?: string;
  outline_text?: string;
  public_asset_id?: number;
  album_id?: number;
  target_block_id?: number;
  target_atom_id?: number;
}

export interface BlockResourceItem {
  id: number; block: number; step: number | null; atom: number | null;
  source_kind: AssetSourceKind; title: string; url: string; excerpt: string;
  course_id: number | null; library_resource_id: number | null; created_at: string;
  asset_track?: AssetTrack; pedagogical_role?: string; locator?: string;
  region_scope?: 'cn' | 'intl' | 'global'; public_asset?: number | null;
  origin?: 'auto' | 'manual';
  match_method?: string;
  match_score?: number;
  upvotes?: number;
  downvotes?: number;
  user_vote?: 1 | -1 | 0;
}
export interface BlockResourceVotePayload {
  action: 'vote';
  resource_id: number;
  vote: 1 | -1 | 0;
  dismiss?: boolean;
}
export interface TreeAutoDiscoverResponse {
  mounted_count: number;
  discovered_assets_count?: number;
  reused_concept_count?: number;
  asset_track: AssetTrack;
  mounted_summary?: { spine_count: number; spotlight_count: number; wiki_count: number };
  resources: BlockResourceItem[];
}
export interface BlockResourcePayload {
  url?: string; course_id?: number; library_resource_id?: number;
  step_id?: number | null; atom_id?: number | null; save_to_library?: boolean;
  asset_track?: AssetTrack; pedagogical_role?: string; locator?: string;
  public_asset_id?: number;
}
export interface BlockResourceUpdatePayload {
  resource_id: number; block_id?: number; step_id?: number | null; atom_id?: number | null;
  asset_track?: AssetTrack; pedagogical_role?: string; locator?: string;
}
export interface BlockResourcesResponse {
  region_pref?: 'cn' | 'intl';
  resources: BlockResourceItem[];
  source_alignments?: SourceAlignmentItem[];
  internal_candidates: (BlockResourcePayload & { source_kind: 'course' | 'library'; title: string; url: string; excerpt: string })[];
  web_candidates: { title: string; url: string; summary: string }[];
  wiki_candidates?: WikiCandidateItem[];
  catalog_candidates?: PublicAssetCatalogItem[];
}
export interface BlockAssessment {
  id: number; block_id: number; mode: BlockQuizMode; complete: boolean; passed: boolean; accuracy: number | null;
  review_due_at?: string | null;
  items: { task_id: string; atom_id: number; atom_name: string; membership_type: 'core' | 'extension'; q_type: 'objective' | 'subjective'; task: LearningTask }[];
}
export interface BlockAssessmentResponse {
  assessment: BlockAssessment | null;
  preparation: { status: 'pending' | 'completed' | 'failed'; error: string } | null;
  pitfalls?: { id: number; title: string; body: string }[];
}


export type TreeSourceKind =
  | 'pdf' | 'pptx' | 'docx' | 'markdown' | 'text' | 'web_url'
  | 'uploaded_media' | 'course' | 'external_video' | 'bilibili_series' | 'course_album' | 'web_repo';
export type AlignmentRole = 'primary_textbook' | 'official_syllabus' | 'video_lecture' | 'worked_example';
export type MicroLessonStyle = 'balanced' | 'intuition' | 'exam' | 'visual';
export type LearnerLevel = 'novice' | 'review';

export interface SourceTocNode {
  node_id: string;
  parent_id: string | null;
  title: string;
  locator: string;
  summary: string;
  char_count: number;
  url?: string;
  children?: SourceTocNode[];
}

export interface SourceAlignmentItem {
  id: number;
  source_document: string;
  project_source_id: string;
  source_chunk_id: number | null;
  heading_path: string;
  source_title: string;
  source_kind: TreeSourceKind;
  block: number;
  block_title: string;
  atom: number | null;
  atom_name: string;
  source_node_id: string;
  section_title: string;
  locator: string;
  source_url: string;
  excerpt_quote: string;
  full_excerpt: string;
  alignment_role: AlignmentRole;
  match_reason: string;
  confidence: number;
  is_verified: boolean;
  created_at: string;
  updated_at: string;
}

export interface TreeSourceItem {
  id: string;
  project_source_id: string;
  build: string;
  source_kind: TreeSourceKind;
  source_type: Exclude<TreeSourceKind, 'markdown'>;
  title: string;
  url: string;
  file_key: string;
  is_primary: boolean;
  parse_status: 'pending' | 'processing' | 'ready' | 'failed';
  parse_error: string;
  toc_tree: SourceTocNode[];
  node_count: number;
  alignment_count: number;
  aligned_block_count: number;
  aligned_atom_count: number;
  alignments: SourceAlignmentItem[];
  created_at: string;
  updated_at: string;
}

export interface SourceCoverageSummary {
  total_block_count: number;
  aligned_block_count: number;
  total_atom_count: number;
  aligned_atom_count: number;
  alignment_count: number;
}

export interface TreeSourcesListResponse {
  sources: TreeSourceItem[];
  coverage: SourceCoverageSummary;
  albums: { id: number; name: string; description: string }[];
}

export type CreateTreeSourcePayload = {
  is_primary?: boolean;
  auto_align?: boolean;
} & ({
  project_source_id: string;
  source_kind?: never;
  file?: never;
} | {
  project_source_id?: never;
  source_kind: Exclude<TreeSourceKind, 'uploaded_media' | 'course' | 'external_video'>;
  title?: string;
  url?: string;
  content?: string;
  outline_text?: string;
  album_id?: number;
  file?: File;
});

export interface TreeSourceAlignResponse {
  source: TreeSourceItem;
  used_ai: boolean;
  created_count: number;
  coverage: SourceCoverageSummary;
  build_coverage: SourceCoverageSummary;
  alignments: SourceAlignmentItem[];
}

export interface MicroLessonCitation {
  alignment_id: number;
  source_id: string;
  project_source_id: string;
  source_chunk_id: number | null;
  heading_path: string;
  title: string;
  source_kind: TreeSourceKind;
  section_title: string;
  locator: string;
  quote: string;
  full_excerpt?: string;
  url: string;
  alignment_role: AlignmentRole;
  match_reason?: string;
  is_verified?: boolean;
}

export interface MicroLessonQuickCheck {
  question: string;
  options: { key: string; label: string }[];
  answer: string;
  explanation: string;
  option_feedback?: Record<string, string>;
}

export interface MicroLessonKeyTerm {
  term: string;
  explanation: string;
}

export interface MicroLessonScenarioDecision {
  prompt: string;
  options: { label: string; feedback: string; is_optimal: boolean }[];
}

export interface AtomMicroLessonResponse {
  exists: boolean;
  id?: number;
  build: string;
  atom: number;
  version?: number;
  difficulty_tier: AtomDifficultyTier;
  difficulty_label: string;
  style?: MicroLessonStyle;
  learner_level?: LearnerLevel;
  is_source_grounded: boolean;
  grounded_source_ids?: number[];
  hook_summary?: string;
  pitfalls?: string[];
  narration_script?: string;
  key_terms?: MicroLessonKeyTerm[];
  scenario_decision?: MicroLessonScenarioDecision | null;
  visuals?: VisualData[];
  quick_check?: MicroLessonQuickCheck | null;
  schema_version?: 'v2' | 2;
  stages?: StageItem[];
  teaching_plan?: {
    knowledge_logic: { type: string; elements: string[]; relation: string };
    stage_plan: {
      kind: Exclude<StageItem['kind'], 'custom_sandbox'>;
      action: string;
      goal: string;
      experiment: string;
    }[];
  };
  experiments_available?: boolean;
  prefer_micro_lesson_view?: boolean;
  upgrade_available?: boolean;
  stale_reason?: string;
  citations: MicroLessonCitation[];
  status?: 'ready' | 'generating' | 'failed';
  error_message?: string;
  failure_reason?: string;
  created_at?: string;
  updated_at?: string;
}
