import { useState, type ReactNode } from 'react';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';
import { t } from '@/i18n';
import type { BlockStep, LearningBlock, MicroLessonKeyTerm, TreeAtomPoint } from '@/types/knowledgeBuilder';

type Props = {
  hook?: string;
  narration?: string;
  terms?: MicroLessonKeyTerm[];
  atom: TreeAtomPoint;
  block: LearningBlock;
  step: BlockStep;
  canSend: boolean;
  onSend: (text: string) => void;
};

function selectTerms(terms: MicroLessonKeyTerm[], passages: string[], titles: string[]) {
  const selected: MicroLessonKeyTerm[] = [];
  const normalizedTitles = titles.map(title => title.toLowerCase());

  for (const item of terms) {
    const term = item.term.trim();
    const explanation = item.explanation.trim();
    const normalized = term.toLowerCase();
    if (!term || !explanation || !passages.some(passage => passage.includes(term))) continue;
    if (normalizedTitles.some(title => title.includes(normalized))) continue;
    if (selected.some(({ term: previous }) => {
      const candidate = previous.toLowerCase();
      return candidate.includes(normalized) || normalized.includes(candidate);
    })) continue;

    selected.push({ term, explanation });
    if (selected.length === 3) break;
  }

  return selected;
}

export function ProjectBlockLessonBody({ hook, narration, terms = [], atom, block, step, canSend, onSend }: Props) {
  const [activeTerm, setActiveTerm] = useState<string>();
  const summary = t(hook);
  const script = t(narration);
  const selected = selectTerms(terms, [summary, script], [atom.name, block.short_title, step.step_title]);

  const expandTerm = (term: string) => {
    setActiveTerm(undefined);
    onSend(t(`【学习上下文】
知识块：{block}
步骤：STEP {stepIndex} · {stepTitle}
知识点：{atom}
掌握目标（goal_statement）：{goal}
核心要素（key_elements）：{elements}

【我的问题】
{question}`, {
      block: `${block.code} · ${block.short_title}`,
      stepIndex: step.step_index,
      stepTitle: step.step_title,
      atom: atom.name,
      goal: atom.goal_statement,
      elements: JSON.stringify(atom.key_elements),
      question: t('结合本幕，用大白话和一个具体例子讲讲「{concept}」。', { concept: term }),
    }));
  };

  const renderPassage = (passage: string, inlineTerms: MicroLessonKeyTerm[]) => {
    const matches = inlineTerms.map(item => ({ ...item, offset: passage.indexOf(item.term) }))
      .filter(item => item.offset !== -1)
      .sort((first, second) => first.offset - second.offset);
    const contents: ReactNode[] = [];
    let start = 0;

    for (const { term, explanation, offset } of matches) {
      if (offset < start) continue;
      contents.push(passage.slice(start, offset),
        <Popover key={term} open={activeTerm === term}
          onOpenChange={open => setActiveTerm(current => open ? term : current === term ? undefined : current)}>
          <PopoverTrigger asChild><button type="button" className="um-zen-term">{term}</button></PopoverTrigger>
          <PopoverContent className="um-zen-popover" sideOffset={8} collisionPadding={12} aria-label={term}>
            <strong>{term}</strong>
            <p>{t(explanation)}</p>
            <div className="um-zen-popover-actions">
              <button type="button" disabled={!canSend} onClick={() => expandTerm(term)}>{t('让小宇展开讲')}</button>
            </div>
          </PopoverContent>
        </Popover>);
      start = offset + term.length;
    }

    return [...contents, passage.slice(start)];
  };

  return <>
    {summary && <p className="um-zen-hook">{renderPassage(summary, selected)}</p>}
    {script && script !== summary && <p className="um-zen-narration">
      {renderPassage(script, selected.filter(({ term }) => !summary.includes(term)))}
    </p>}
  </>;
}
