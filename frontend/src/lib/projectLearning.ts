import { useLocale, type Locale } from '@/i18n';
import type { AtomDifficultyTier, KnowledgeTreeBuildDetail } from '@/types/knowledgeBuilder';
import type { PracticePayload } from '@/pages/xiaoyu/visuals/PracticeQuizCard';
import { useQuery } from '@tanstack/react-query';
import api from '@/lib/api';
import { useAuthStore } from '@/store/useAuthStore';

export interface LearningBelief { mean: number; interval: [number, number]; effective_count: number; independent_count: number; stale_days: number | null; }
export interface LearningBuilderAtom {
  id: number;
  title: string;
  outcome: string;
  membership: 'core' | 'extension';
  step: string;
  code?: string;
  block_id?: number;
  block_code?: string;
  step_id?: number;
  step_index?: number;
  step_title?: string;
  step_role?: string;
  cognitive_level?: string;
  goal_type?: string;
  granularity_minutes?: number;
  difficulty_tier?: AtomDifficultyTier;
  difficulty_label?: string;
  key_elements?: string[];
  common_misconceptions?: string[];
}
export interface LearningKnowledgeNode {
  core_question?: string;
  layer?: number;
  project_source_anchors?: { source_id: string; source_title: string; chunk_id: number; locator: string }[];
  builder_atoms?: LearningBuilderAtom[];
  block_status?: Record<number, NonNullable<LearningKnowledgeNode['learning_status']>>;
  builder_block_ids?: number[]; learning_status?: 'unassessed' | 'recheck' | 'review' | 'supported';
  id: string; title: string; outcome: string; prerequisites: string[];
  citation: { resource_id: number; revision: number; quote: string; url: string; title: string; read_at: string; source_kind?: string };
  beliefs?: Record<'apply' | 'transfer', LearningBelief>;
}

export function stageAtoms(node: Pick<LearningKnowledgeNode, 'builder_atoms' | 'builder_block_ids'>, tree?: KnowledgeTreeBuildDetail): LearningBuilderAtom[] {
  const atoms = node.builder_atoms ?? [];
  if (!tree || atoms.every(atom => atom.block_id != null)) return atoms;

  // Older snapshots preserve the atom and step title but omit their block and step IDs.
  const treeAtoms = new Map(tree.atoms.map(atom => [atom.id, atom]));
  const blocks = new Map(tree.blocks.map(block => [block.id, block]));
  const placements = new Map<number, Partial<LearningBuilderAtom>>();
  for (const blockId of node.builder_block_ids ?? []) {
    const block = blocks.get(blockId);
    if (!block) continue;
    for (const step of block.steps) {
      for (const item of step.step_atoms) {
        const treeAtom = treeAtoms.get(item.atom);
        placements.set(item.atom, { block_id: blockId, block_code: block.code, step_id: step.id, step_index: step.step_index,
          step_title: step.step_title, code: treeAtom?.code, cognitive_level: treeAtom?.cognitive_level,
          granularity_minutes: treeAtom?.granularity_minutes, goal_type: treeAtom?.goal_type,
          difficulty_tier: treeAtom?.difficulty_tier, difficulty_label: treeAtom?.difficulty_label });
      }
    }
  }
  return atoms.map(atom => ({ ...placements.get(atom.id), ...atom }));
}

export interface LearningKnowledgeVersion {
  version_id: number; revision: number; title: string; nodes: LearningKnowledgeNode[];
  builder?: { build_id: string } | null;
}
export interface LearningKnowledge {
  builder?: { build_id: string };
  algorithm: string; version_id?: number; revision?: number; title?: string;
  path: { version_id: number; targets: string[]; depth: 'apply' | 'transfer' } | null;
  nodes: LearningKnowledgeNode[];
  excluded_evidence_count?: number;
  repeated_question_count?: number;
  recommendations: { node_id: string; title: string; mode: 'apply' | 'transfer'; reason: string; information_gain: number; target_coverage: number; gap: number; score: number }[];
  evidence?: { task_id?: string; event_id: number; conversation_id: string | null; label_source?: string; exam_id?: number; source: string; question: string; rubric: string; quote: string; reason: string; outcome: 'success' | 'failure' | 'unclear'; assistance: string; node_id: string; mode: 'apply' | 'transfer'; at: string }[];
}

export interface LearningStage { knowledge_nodes?: string[]; id: string; title: string; outcome: string; task: string; prerequisites: string[]; sources: string[]; }
export interface LearningTask {
  is_current?: boolean; stage_id: string;
  id: string; title: string; instructions: string; node_id: string; version_id: number | null;
  purpose?: 'diagnostic' | 'practice' | 'recheck'; source_task_id?: string | null;
  response_type?: 'objective' | 'explanation' | 'calculation' | 'reasoning' | 'case' | 'code'; criteria?: string[]; sources?: string[];
  status: 'ready' | 'processing' | 'completed' | 'partial' | 'failed' | 'unavailable';
  exam_id: number | null; assistance: string; review_due_at: string | null;
  summary: { total_score: number; max_score: number; graded_count: number; total_questions: number; label_source?: string } | null;
  payload: PracticePayload;
}
export type LearningActivityReference = { task_id?: string; stage_id?: string; node_id?: string; version_id?: number; block_id?: number; atom_id?: number };
export type LearningStudyRequest = (text: string, activity?: LearningActivityReference) => void;

export function passedLearningTask(task: LearningTask) {
  const score = task.summary;
  return task.status === 'completed' && !!score?.max_score && score.total_score / score.max_score >= 0.6;
}

export function failedLearningTask(task: LearningTask) {
  return task.status === 'completed' && task.purpose !== 'diagnostic' && !passedLearningTask(task);
}

export function playableLearningTask(task: LearningTask) {
  return task.is_current !== false && ['ready', 'processing', 'partial', 'failed'].includes(task.status);
}

export function findRemedialTask(tasks: LearningTask[], failedTask: LearningTask) {
  // The task list API orders attempts from oldest to newest.
  return tasks.slice(tasks.findIndex(task => task.id === failedTask.id) + 1).reverse().find(task =>
    task.purpose !== 'diagnostic' && playableLearningTask(task) &&
    (task.source_task_id === failedTask.id || task.stage_id === failedTask.stage_id));
}

export interface LearningPlan { knowledge_path?: { version_id: number; targets: string[]; depth: 'apply' | 'transfer' }; goal: string; deadline: string | null; weekly_minutes: number; stages: LearningStage[]; }
export interface LearningResource { source_kind?: string; domain?: string; topic?: string; level?: string; edition?: string; library_revision?: number; id: string; title: string; url: string; excerpt: string; read_at: string; }
export interface LearningEvent { id: number; kind: string; content: Record<string, unknown>; delivery: { saved: boolean; read: boolean | null; responded: boolean } | null; source: { id: number; text: string; conversation_id: string } | null; created_at: string; }
export interface TeachingGuidance {
  status: 'inactive' | 'start' | 'awaiting' | 'retry' | 'remediate' | 'recheck' | 'continue' | 'review';
  feedback: string; next_action: string; task_id: string | null; stage_id: string; reason: string; stalled: boolean;
}
export interface ProjectBlockStageProgress {
  ulp?: 'practice' | 'applied' | 'recheck';
  ulp_review_due?: boolean;
  ulp_resume?: { unit: string; revision: number };
  ulp_observation?: { event_id: number; version_id: number | null; result: string; condition: string };
  status: 'partial' | 'initial' | 'due' | 'mastered' | 'exploring' | 'explored';
  completed_step_ids?: number[];
  review_due_at?: string;
  review_atom_id?: number;
}
export interface ProjectLearning {
  revision: number; conversation_id: string | null; server_time: string;
  memory_connectors?: boolean; last_viewed_node?: { node_id: string; version_id: number } | null;
  focus_task_id?: string | null; planning_enabled: boolean; reminders_enabled: boolean;
  teaching_guidance?: TeachingGuidance;
  knowledge?: LearningKnowledge;
  stage_progress?: Record<number, ProjectBlockStageProgress>;
  task_progress?: { completed: number; total: number; feedback: string; next_action: string; next_task_id: string | null };
  project_id: number; name: string; instructions: string; status: 'preparing' | 'active' | 'paused' | 'completed';
  plan: Partial<LearningPlan>; resources: LearningResource[]; current_stage: string; feedback: string; next_action: string;
  pending_plan: { base_revision?: number; plan?: LearningPlan; reason?: string; knowledge?: { title: string; revision: number; targets: string[]; depth: 'apply' | 'transfer' } };
  followup_at: string | null; followup_text: string; resume_at: string | null; events: LearningEvent[];
}
export const learningKey = (userId: number | undefined, projectId: number | null, locale?: Locale) =>
  locale ? ['project-learning', userId, projectId, locale] : ['project-learning', userId, projectId];
export function useProjectLearning(projectId: number | null) {
  const locale = useLocale();
  const userId = useAuthStore(s => s.user?.id);
  return useQuery({ queryKey: learningKey(userId, projectId, locale), enabled: !!userId && !!projectId,
    queryFn: ({ signal }) => api.get<ProjectLearning>(`/ai/projects/${projectId}/learning/`, { signal, headers: { 'Accept-Language': locale } }).then(r => r.data), staleTime: 5000 });
}
export function learningUrl(path: string, projectId: number | null, conversationId?: string) {
  if (!projectId) return path;
  const url = new URL(path, 'https://unimind.invalid');
  url.searchParams.set('project', String(projectId));
  if (conversationId) url.searchParams.set('conversation', conversationId);
  return url.pathname + url.search + url.hash;
}
