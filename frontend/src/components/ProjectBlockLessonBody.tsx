import { useId, useState, type ReactNode } from 'react';
import { InlineVisualCard } from '@/components/InlineVisualCard';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';
import { t } from '@/i18n';
import type { VisualData } from '@/pages/xiaoyu/visuals';
import { normalizeComparisonTable } from '@/pages/xiaoyu/visuals/comparisonTableData';
import type { BlockStep, LearningBlock, MicroLessonKeyTerm, MicroLessonScenarioDecision, TreeAtomPoint } from '@/types/knowledgeBuilder';

type Props = {
  hook?: string;
  narration?: string;
  terms?: MicroLessonKeyTerm[];
  decision?: MicroLessonScenarioDecision | null;
  visuals?: VisualData[];
  atom: TreeAtomPoint;
  block: LearningBlock;
  step: BlockStep;
  canSend: boolean;
  onSend: (text: string) => void;
  children: ReactNode;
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

function LessonDisclosure({ open, onToggle, label, children }: {
  open: boolean;
  onToggle: () => void;
  label: string;
  children: ReactNode;
}) {
  const panelId = useId();
  return <div className="um-zen-disclosure">
    <button type="button" className="um-zen-disclosure-trigger" aria-expanded={open}
      aria-controls={panelId} onClick={onToggle}>{label}</button>
    <div id={panelId} className="um-zen-disclosure-panel" hidden={!open}>
      {open && <div>{children}</div>}
    </div>
  </div>;
}

export function ProjectBlockLessonBody({
  hook, narration, terms = [], decision, visuals = [], atom, block, step, canSend, onSend, children,
}: Props) {
  const promptId = useId();
  const [activeTerm, setActiveTerm] = useState<string>();
  const [chosenOptionIndex, setChosenOptionIndex] = useState<number>();
  const [comparisonOpen, setComparisonOpen] = useState(false);
  const [narrationOpen, setNarrationOpen] = useState(false);
  const fullSummary = t(hook).replace(/\s+/g, ' ').trim();
  const summaryChars = Array.from(fullSummary);
  const summary = summaryChars.length <= 50 ? fullSummary : `${summaryChars.slice(0, 49).join('')}…`;
  const script = t(narration);
  const selected = selectTerms(terms, [summary, script], [atom.name, block.short_title, step.step_title]);
  const chosenOption = chosenOptionIndex === undefined ? undefined : decision?.options[chosenOptionIndex];
  const validVisuals = visuals.filter(visual => visual.type !== 'comparison_table' || normalizeComparisonTable(visual.payload));
  const comparisonTables = decision ? validVisuals.filter(visual => visual.type === 'comparison_table') : [];
  const orderedVisuals = comparisonTables.length
    ? [...comparisonTables, ...validVisuals.filter(visual => visual.type !== 'comparison_table')]
    : validVisuals;
  const visualGroup = !!orderedVisuals.length && <div className="um-zen-visuals">
    {orderedVisuals.map((visual, index) => <InlineVisualCard key={index} visual={visual} />)}
  </div>;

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
    {decision && <section className="um-zen-decision" aria-labelledby={promptId}>
      <p id={promptId}>{t(decision.prompt)}</p>
      <div className="um-zen-options">
        {decision.options.map((option, index) => <button key={index} type="button" className="um-zen-option"
          aria-pressed={chosenOptionIndex === index}
          data-result={chosenOptionIndex === index ? (option.is_optimal ? 'correct' : 'incorrect') : undefined}
          onClick={() => {
            setChosenOptionIndex(index);
            setComparisonOpen(true);
          }}>{t(option.label)}</button>)}
      </div>
      <div role="status">
        {chosenOption && <p className="um-zen-feedback" data-result={chosenOption.is_optimal ? 'correct' : 'incorrect'}>
          {t(chosenOption.feedback)}
        </p>}
      </div>
    </section>}
    {comparisonTables.length ? <LessonDisclosure open={comparisonOpen} onToggle={() => setComparisonOpen(open => !open)}
      label={t(comparisonOpen ? '收起对比表' : '展开对比表')}>
      {visualGroup}
    </LessonDisclosure> : visualGroup}
    {children}
    {script && script.replace(/\s+/g, ' ').trim() !== fullSummary &&
      <LessonDisclosure open={narrationOpen} onToggle={() => {
        setActiveTerm(undefined);
        setNarrationOpen(open => !open);
      }} label={t(narrationOpen ? '收起详细例子' : '展开详细例子')}>
        <p className="um-zen-narration">{renderPassage(script, selected.filter(({ term }) => !summary.includes(term)))}</p>
      </LessonDisclosure>}
  </>;
}
