import { inferAtomDifficultyTier } from '@/lib/knowledgeBuilderApi';
import type { AtomDifficultyInfo, BlockStep, LearningBlock, TreeAtomPoint } from '@/types/knowledgeBuilder';

type BlockStudyEntry = {
  atom: TreeAtomPoint;
  step: BlockStep;
  core: boolean;
  difficulty: AtomDifficultyInfo;
};

export function getBlockStudySteps(block: LearningBlock, atoms: readonly TreeAtomPoint[]) {
  const atomById = new Map(atoms.map(atom => [atom.id, atom]));
  return [...block.steps].sort((a, b) => a.step_index - b.step_index).map(step => ({
    step,
    entries: [...step.step_atoms].sort((a, b) => a.position - b.position).flatMap((item): BlockStudyEntry[] => {
      const atom = atomById.get(item.atom);
      return atom ? [{ atom, step, core: item.membership_type === 'core', difficulty: inferAtomDifficultyTier(atom) }] : [];
    }),
  }));
}

export function preferredStudyEntry(entries: readonly BlockStudyEntry[]): BlockStudyEntry | undefined {
  return entries.find(entry => entry.core) ?? entries[0];
}
