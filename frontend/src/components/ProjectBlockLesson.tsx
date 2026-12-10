import { useEffect, useId, useMemo, useRef, useState, type ReactNode } from 'react';
import { useIsMutating, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { InlineVisualCard } from '@/components/InlineVisualCard';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';
import { t, useLocale } from '@/i18n';
import { atomMicroLessonMutationKey, generateAtomMicroLesson, getAtomMicroLesson, reportLearnerSignal } from '@/lib/knowledgeBuilderApi';
import { useAuthStore } from '@/store/useAuthStore';
import type { BlockStep, KnowledgeTreeBuildDetail, LearningBlock, MicroLessonQuickCheck, TreeAtomPoint } from '@/types/knowledgeBuilder';

export type QuickCheckAttempt = {
  identity: string;
  choice: string;
  hadWrongAnswer: boolean;
};

type Props = {
  tree: KnowledgeTreeBuildDetail;
  block: LearningBlock;
  step: BlockStep;
  atom: TreeAtomPoint;
  active: boolean;
  canSend: boolean;
  onSend: (text: string) => void;
  checkAttempt?: QuickCheckAttempt;
  onCheckAttempt: (attempt: QuickCheckAttempt) => void;
  renderActions: (regenerate: () => void, isGenerating: boolean, firstTryCorrect: boolean) => ReactNode;
};

const conceptQuestions = [
  { label: '说人话', question: '用大白话解释「{concept}」。' },
  { label: '生活例子', question: '举一个生活中的例子帮我理解「{concept}」。' },
  { label: '为什么关键', question: '解释为什么「{concept}」对本幕内容很重要。' },
];

function QuickCheck({ check, choice, hint, refreshing, onChoose }: {
  check: MicroLessonQuickCheck;
  choice?: string;
  hint?: string;
  refreshing: boolean;
  onChoose: (choice: string) => void;
}) {
  const titleId = useId();
  const correct = choice === check.answer;

  return <section className="um-zen-quick-check" aria-labelledby={titleId}>
    <h4 id={titleId}>{t('30 秒快检题')}</h4>
    <p>{t(check.question)}</p>
    <div className="um-zen-options">
      {check.options.map(option => <button key={option.key} type="button" className="um-zen-option"
        data-result={choice === option.key ? (correct ? 'correct' : 'incorrect') : undefined}
        disabled={refreshing || correct} aria-pressed={choice === option.key}
        onClick={() => onChoose(option.key)}>
        <strong>{option.key}.</strong> {t(option.label)}
      </button>)}
    </div>
    {choice !== undefined && <p className="um-zen-feedback" role="status" data-result={correct ? 'correct' : 'incorrect'}>
      <strong>{t(correct ? '答对了' : '小宇点拨')}</strong>
      {' '}{t(check.explanation || (correct ? '' : hint || '再想一想，换个选项试试。'))}
    </p>}
  </section>;
}

function ConceptTags({ atom, block, step, canSend, onSend }: Pick<Props, 'atom' | 'block' | 'step' | 'canSend' | 'onSend'>) {
  const [activeTerm, setActiveTerm] = useState<string>();
  const elements = atom.key_elements ?? [];
  const terms = [...new Set([...elements, ...(atom.covered_concepts ?? [])].map(term => term.trim()).filter(Boolean))];
  if (!terms.length) return null;

  const sendAboutTerm = (term: string, question: string) => onSend(t(`【学习上下文】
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
    elements: JSON.stringify(elements),
    question: t(question, { concept: term }),
  }));

  return <div className="um-zen-concepts">
    {terms.map(term => <Popover key={term} open={activeTerm === term}
      onOpenChange={open => setActiveTerm(current => open ? term : current === term ? undefined : current)}>
      <PopoverTrigger asChild><button type="button" className="um-zen-term">{t(term)}</button></PopoverTrigger>
      <PopoverContent className="um-zen-popover" sideOffset={8} collisionPadding={12} aria-label={t(term)}>
        <strong>{t(term)}</strong>
        <div className="um-zen-popover-actions">
          {conceptQuestions.map(({ label, question }) => <button key={label} type="button" disabled={!canSend}
            onClick={() => {
              setActiveTerm(undefined);
              sendAboutTerm(term, question);
            }}>{t(label)}</button>)}
        </div>
      </PopoverContent>
    </Popover>)}
  </div>;
}

export function ProjectBlockLesson({ tree, block, step, atom, active, canSend, onSend, checkAttempt, onCheckAttempt, renderActions }: Props) {
  useLocale();
  const userId = useAuthStore(state => state.user?.id);
  const queryClient = useQueryClient();
  const queryKey = ['knowledge-atom-micro-lesson', userId, tree.id, atom.id];
  const mutationKey = useMemo(() => atomMicroLessonMutationKey(userId, tree.id, atom.id), [userId, tree.id, atom.id]);
  const mutationFilter = { mutationKey, exact: true };
  const lessonQuery = useQuery({
    queryKey,
    queryFn: ({ signal }) => getAtomMicroLesson(tree.id, atom.id, signal),
    enabled: active,
    staleTime: 60_000,
  });
  const autoGenerationAttempted = useRef(false);
  const generating = useIsMutating(mutationFilter) > 0;
  const { mutate: generate, isError: generationFailed } = useMutation({
    mutationKey,
    mutationFn: (regenerate: boolean) => generateAtomMicroLesson(tree.id, atom.id, { regenerate, style: 'intuition' }),
    onSuccess: async data => {
      await queryClient.cancelQueries({ queryKey, exact: true });
      queryClient.setQueryData(queryKey, data);
    },
  });

  useEffect(() => {
    if (!active || lessonQuery.data?.exists !== false || autoGenerationAttempted.current || generating) return;
    if (queryClient.isMutating({ mutationKey, exact: true })) return;
    autoGenerationAttempted.current = true;
    generate(false);
  }, [active, generate, generating, lessonQuery.data, mutationKey, queryClient]);

  const lesson = lessonQuery.data?.exists ? lessonQuery.data : undefined;
  const check = lesson?.quick_check;
  const checkIdentity = check && JSON.stringify([
    lesson?.id, lesson?.version, check.question, check.answer, check.options.map(option => [option.key, option.label]),
  ]);
  const attempt = checkAttempt?.identity === checkIdentity ? checkAttempt : undefined;
  const firstTryCorrect = !!attempt && !attempt.hadWrongAnswer && attempt.choice === check?.answer;
  const preparing = active && (lessonQuery.isPending || generating);
  const streamingCourse = tree.requirements.streaming_cold_start === true;
  const regenerate = () => {
    if (!active || preparing || queryClient.isMutating(mutationFilter)) return;
    if (streamingCourse) {
      void reportLearnerSignal(tree.id, {
        block_code: block.code,
        event: 'need_intuition',
        detail: { atom_code: atom.code, step_index: step.step_index },
      }).catch(() => {});
    }
    generate(true);
  };

  const chooseOption = (choice: string) => {
    if (streamingCourse && check && checkIdentity && !attempt) {
      const correct = choice === check.answer;
      const option = check.options.find(item => item.key === choice);
      void reportLearnerSignal(tree.id, {
        block_code: block.code,
        event: correct ? 'quick_check_first_try_pass' : 'misconception',
        detail: {
          source: 'quick_check',
          atom_code: atom.code,
          step_index: step.step_index,
          lesson_version: lesson?.version,
          ...(correct ? {} : { tag: option?.label.slice(0, 120) }),
        },
      }).catch(() => {});
    }
    onCheckAttempt({ identity: checkIdentity!, choice, hadWrongAnswer: !!attempt?.hadWrongAnswer || choice !== check?.answer });
  };

  return <>
    <div className="um-zen-lesson">
      <p className="um-zen-hook">{t(lesson?.hook_summary || atom.goal_statement)}</p>
      {!!lesson?.visuals?.length && <div className="um-zen-visuals">
        {lesson.visuals.map((visual, index) => <InlineVisualCard key={index} visual={visual} index={index} />)}
      </div>}
      {check && checkIdentity && check.options.length >= 2 && <QuickCheck
        check={check} choice={attempt?.choice} hint={lesson?.pitfalls?.[0] || atom.common_misconceptions?.[0]} refreshing={generating}
        onChoose={chooseOption} />}
      <ConceptTags atom={atom} block={block} step={step} canSend={canSend} onSend={onSend} />
      {preparing ? <p className="um-zen-lesson-status" role="status">{t(lesson ? '正在换一种讲法…' : '正在准备微课件…')}</p>
        : generationFailed ? <p className="um-zen-lesson-status" role="alert">{t('暂时无法生成微课件。')}</p>
          : lessonQuery.isError && !lesson ? <p className="um-zen-lesson-status" role="alert">{t('暂时无法读取微课件。')}</p>
            : null}
    </div>
    {renderActions(regenerate, preparing, firstTryCorrect && !generating)}
  </>;
}
