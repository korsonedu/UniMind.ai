import { t } from '@/i18n';
import { inferAtomDifficultyTier } from '@/lib/knowledgeBuilderApi';
import { stageAtoms, type LearningBuilderAtom, type LearningKnowledgeNode } from '@/lib/projectLearning';
import type { KnowledgeTreeBuildDetail } from '@/types/knowledgeBuilder';

const tierMarks = { L1: '🟢', L2: '🟡', L3: '🔴' };
type StepGroup = { title: string; index?: number; atoms: LearningBuilderAtom[] };

export function LearningStageAtoms({ node, tree, multipleNodes, onMicroLesson, onPractice }: {
  node: Pick<LearningKnowledgeNode, 'title' | 'builder_atoms' | 'builder_block_ids'>;
  tree?: KnowledgeTreeBuildDetail;
  multipleNodes: boolean;
  onMicroLesson?: (atomId: number) => void;
  onPractice: (atom: LearningBuilderAtom, step: string) => void;
}) {
  const groups = new Map<number | undefined, Map<number | string, StepGroup>>();
  for (const atom of stageAtoms(node, tree)) {
    const steps = groups.get(atom.block_id) ?? new Map<number | string, StepGroup>();
    const title = atom.step_title || atom.step;
    const stepKey = atom.step_id ?? atom.step_index ?? title;
    const entry = steps.get(stepKey) ?? { title, index: atom.step_index, atoms: [] };
    entry.atoms.push(atom);
    steps.set(stepKey, entry);
    groups.set(atom.block_id, steps);
  }

  return <section className="um-path-atom-structure">
    {multipleNodes && <h4>{node.title}</h4>}
    {[...groups].map(([blockId, steps]) => <div className="um-path-atom-block" key={blockId ?? 'legacy'}>
      {groups.size > 1 && <h5>{tree?.blocks.find(block => block.id === blockId)?.short_title
        || [...steps.values()][0].atoms[0].block_code}</h5>}
      {[...steps].sort(([, left], [, right]) => (left.index ?? Number.MAX_SAFE_INTEGER) - (right.index ?? Number.MAX_SAFE_INTEGER)).map(([key, step], index) => {
        const stepLabel = t('STEP {0} · {1}', { 0: step.index ?? index + 1, 1: step.title });
        return <div className="um-path-atom-step" key={key}>
          <h5>{stepLabel}</h5>
          <ul>{step.atoms.map(atom => {
            const difficulty = inferAtomDifficultyTier({ ...atom, goal_type: atom.goal_type ?? '',
              cognitive_level: atom.cognitive_level ?? '', granularity_minutes: atom.granularity_minutes ?? 0 });
            return <li className="um-path-atom" key={atom.id}>
              <div className="um-path-atom-heading">
                <strong>{atom.title}</strong>
                <span className="um-path-atom-tags">
                  {(atom.difficulty_tier || atom.cognitive_level || atom.goal_type) &&
                    <span title={t(difficulty.label)}>{tierMarks[difficulty.tier]} {difficulty.tier}</span>}
                  <span>{t(atom.membership === 'core' ? '核心' : '拓展')}</span>
                </span>
              </div>
              {atom.outcome && <p>{atom.outcome}</p>}
              <div className="um-path-atom-actions">
                {onMicroLesson && <button type="button" className="um-agent-button" onClick={() => onMicroLesson(atom.id)}>
                  <span aria-hidden="true">✨</span>{t('微课件')}
                </button>}
                <button type="button" className="um-agent-button" onClick={() => onPractice(atom, stepLabel)}>
                  <span aria-hidden="true">💬</span>{t('小宇带练')}
                </button>
              </div>
            </li>;
          })}</ul>
        </div>;
      })}
    </div>)}
  </section>;
}
