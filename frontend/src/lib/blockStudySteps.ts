import { inferAtomDifficultyTier } from '@/lib/knowledgeBuilderApi';
import type { AtomDifficultyInfo, BlockStep, LearningBlock, TreeAtomPoint } from '@/types/knowledgeBuilder';

type BlockStudyEntry = {
  atom: TreeAtomPoint;
  step: BlockStep;
  core: boolean;
  difficulty: AtomDifficultyInfo;
};

export function compactStepTitle(rawTitle: string): string {
  const separator = Math.max(rawTitle.lastIndexOf('——'), rawTitle.lastIndexOf('--'));
  if (separator !== -1) {
    const suffix = rawTitle.slice(separator + 2).trim();
    if (suffix) return suffix;
  }
  const title = rawTitle.trim();
  const introduction = /^(?:(?:先|再|接着|最后)(?=[，、：:\s]|回答)|第[一二三四五六七八九十\d]+步)[，、：:\s]*(?:回答[：:\s]*)?/;
  return title.replace(introduction, '') || title;
}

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

export function nextIncompleteStudyStep(
  total: number, current: number, completed: ReadonlySet<number>, skipped: ReadonlySet<number>,
): number {
  for (let offset = 1; offset < total; offset++) {
    const index = (current + offset) % total;
    if (!completed.has(index) && !skipped.has(index)) return index;
  }
  return -1;
}
