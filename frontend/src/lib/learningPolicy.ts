import type { KnowledgeTreeBuildDetail } from '@/types/knowledgeBuilder';

// Older builds without a recorded goal retain the standard learning flow.
export function isInterestLearning(tree?: Pick<KnowledgeTreeBuildDetail, 'requirements'> | null) {
  return tree?.requirements?.intent_mode === 'quick_concept';
}
