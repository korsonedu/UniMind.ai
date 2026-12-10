import { useEffect, useId, type ComponentProps, type ReactNode } from 'react';
import { useIsMutating, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { t, useLocale } from '@/i18n';
import {
  atomMicroLessonMutationKey, atomMicroLessonQueryKey, atomMicroLessonQuickCheck, generateAtomMicroLesson, getAtomMicroLesson,
  hasAtomMicroLessonScaffold,
  readyAtomMicroLesson, reportLearnerSignal, resolvePublicAssetLink,
} from '@/lib/knowledgeBuilderApi';
import { useAuthStore } from '@/store/useAuthStore';
import type { AtomMicroLessonResponse, BlockStep, KnowledgeTreeBuildDetail, LearnerLevel, LearningBlock, MicroLessonQuickCheck, TreeAtomPoint } from '@/types/knowledgeBuilder';
import { ProjectBlockLessonBody } from './ProjectBlockLessonBody';
import { ProjectBlockStageFlow } from './stages/ProjectBlockStageFlow';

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
  learnerLevel?: LearnerLevel;
  requireScaffold?: boolean;
  canSend: boolean;
  onSend: (text: string) => void;
  checkAttempt?: QuickCheckAttempt;
  onCheckAttempt: (attempt: QuickCheckAttempt) => void;
  renderActions: (state: {
    hasQuickCheck: boolean;
    quickCheckCorrect: boolean;
    firstTryCorrect: boolean;
    ready: boolean;
  }) => ReactNode;
};

function QuickCheck({ check, choice, refreshing, collapsible, onChoose }: {
  check: MicroLessonQuickCheck;
  choice?: string;
  refreshing: boolean;
  collapsible: boolean;
  onChoose: (choice: string) => void;
}) {
  const titleId = useId();
  const title = t('30 秒快检题');
  const correct = choice === check.answer;
  const feedback = choice && !correct ? check.option_feedback?.[choice] || check.explanation : check.explanation;

  const content = <section className="um-zen-quick-check" aria-labelledby={titleId}>
    {!collapsible && <h4 id={titleId}>{title}</h4>}
    <p>{t(check.question)}</p>
    <div className="um-zen-options">
      {check.options.map(option => <button key={option.key} type="button" className="um-zen-option flex items-start gap-2"
        data-result={choice === option.key ? (correct ? 'correct' : 'incorrect') : undefined}
        disabled={refreshing || correct} aria-pressed={choice === option.key}
        onClick={() => onChoose(option.key)}>
        <strong className="shrink-0 whitespace-nowrap">{option.key}.</strong>
        <span>{t(option.label)}</span>
      </button>)}
    </div>
    {choice !== undefined && <p className="um-zen-feedback" role="status" data-result={correct ? 'correct' : 'incorrect'}>
      <strong>{t(correct ? '答对了' : '小宇点拨')}</strong>
      {' '}{t(feedback)}
    </p>}
  </section>;

  return collapsible ? <details className="um-zen-lesson-details">
    <summary id={titleId}>{title}</summary>
    {content}
  </details> : content;
}

export function ProjectBlockLesson(props: Props | (ComponentProps<typeof ProjectBlockStageFlow> & { conversation: ReactNode })) {
  if ('flow' in props) {
    const { conversation, ...stageProps } = props;
    return <>
      <ProjectBlockStageFlow {...stageProps} />
      {!stageProps.flow.closedBook && conversation}
    </>;
  }
  return <ProjectBlockLessonContent {...props} />;
}

function ProjectBlockLessonContent({ tree, block, step, atom, active, learnerLevel, requireScaffold, canSend, onSend, checkAttempt, onCheckAttempt, renderActions }: Props) {
  useLocale();
  const userId = useAuthStore(state => state.user?.id);
  const queryClient = useQueryClient();
  const queryKey = atomMicroLessonQueryKey(userId, tree.id, atom.id, learnerLevel);
  const mutationKey = atomMicroLessonMutationKey(userId, tree.id, atom.id, learnerLevel);
  const mutationFilter = { mutationKey, exact: true };
  const lessonQuery = useQuery({
    queryKey,
    queryFn: ({ signal }) => getAtomMicroLesson(tree.id, atom.id, signal, learnerLevel),
    enabled: active,
    staleTime: 60_000,
    refetchInterval: query => query.state.data?.status === 'generating' && !query.state.error ? 2000 : false,
  });
  const generating = useIsMutating(mutationFilter) > 0;
  const { mutate: generate, isIdle: generationIdle, isError: generationFailed } = useMutation({
    mutationKey,
    mutationFn: ({ regenerate, level }: { regenerate: boolean; level?: LearnerLevel }) =>
      generateAtomMicroLesson(tree.id, atom.id, { regenerate, style: 'intuition', learner_level: level }),
    onSuccess: async (data, { level }) => {
      const generatedKey = atomMicroLessonQueryKey(userId, tree.id, atom.id, level);
      await queryClient.cancelQueries({ queryKey: generatedKey, exact: true });
      queryClient.setQueryData(generatedKey, data);
      if (level === 'novice') {
        const reviewKey = atomMicroLessonQueryKey(userId, tree.id, atom.id, 'review');
        const review = queryClient.getQueryData<AtomMicroLessonResponse>(reviewKey);
        if (review && review.id === data.id && data.status === 'ready') queryClient.setQueryData(reviewKey, data);
      }
    },
  });

  const storedLesson = lessonQuery.data;
  const lesson = !requireScaffold || hasAtomMicroLessonScaffold(storedLesson) ? readyAtomMicroLesson(storedLesson) : undefined;
  const serverGenerating = storedLesson?.status === 'generating' && !lessonQuery.isError;
  const shouldGenerate = active && !!storedLesson && !lesson && !lessonQuery.isError
    && storedLesson.status !== 'generating' && storedLesson.status !== 'failed' && generationIdle && !generating;
  useEffect(() => {
    if (shouldGenerate && !queryClient.isMutating({ mutationKey: atomMicroLessonMutationKey(userId, tree.id, atom.id, learnerLevel), exact: true })) {
      generate({ regenerate: storedLesson?.exists === true, level: learnerLevel });
    }
  }, [atom.id, generate, learnerLevel, queryClient, shouldGenerate, storedLesson?.exists, tree.id, userId]);

  const check = atomMicroLessonQuickCheck(lesson);
  const checkIdentity = check && JSON.stringify([
    lesson?.id, lesson?.version, check.question, check.answer, check.options.map(option => [option.key, option.label]),
  ]);
  const attempt = checkAttempt?.identity === checkIdentity ? checkAttempt : undefined;
  const quickCheckCorrect = !!attempt && attempt.choice === check?.answer;
  const firstTryCorrect = quickCheckCorrect && !attempt.hadWrongAnswer;
  const preparing = active && (lessonQuery.isPending || generating || serverGenerating || shouldGenerate);
  const streamingCourse = tree.requirements.streaming_cold_start === true;
  const regenerate = () => {
    if (!active || preparing || queryClient.isMutating(mutationFilter)) return;
    generate({ regenerate: true, level: learnerLevel });
  };

  const chooseOption = (choice: string) => {
    if (!check || !checkIdentity) return;
    if (streamingCourse && !attempt) {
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
    onCheckAttempt({ identity: checkIdentity, choice, hadWrongAnswer: !!attempt?.hadWrongAnswer || choice !== check.answer });
  };

  return <>
    {lesson ? <div className="um-zen-lesson um-zen-lesson-ready">
      <ProjectBlockLessonBody key={`${lesson.id}:${lesson.version}`}
        hook={lesson.hook_summary} narration={lesson.narration_script} terms={lesson.key_terms}
        decision={lesson.scenario_decision} visuals={lesson.visuals}
        atom={atom} block={block} step={step} canSend={canSend} onSend={onSend}>
        {check && <QuickCheck
          check={check} choice={attempt?.choice} refreshing={generating} collapsible={!!lesson.scenario_decision}
          onChoose={chooseOption} />}
        {!!lesson.pitfalls?.length && <details className="um-zen-lesson-details">
          <summary>{t('易混误区与防坑点拨')}</summary>
          <ul className="list-disc space-y-1 ps-5">{lesson.pitfalls.map((pitfall, index) => <li key={index}>{t(pitfall)}</li>)}</ul>
        </details>}
        {!!lesson.citations?.length && <details className="um-zen-lesson-details">
          <summary>{t('参考资料')}</summary>
          <ul className="space-y-2">
            {lesson.citations.map(citation => {
              const href = citation.url && resolvePublicAssetLink(citation.url, citation.locator);
              const label = [citation.title, citation.section_title, citation.locator].filter(Boolean).join(' · ');
              return <li key={citation.alignment_id}>
                {href ? <a className="underline" href={href} target="_blank" rel="noopener noreferrer">{label}</a> : <strong>{label}</strong>}
                {citation.quote && <blockquote>{citation.quote}</blockquote>}
              </li>;
            })}
          </ul>
        </details>}
      </ProjectBlockLessonBody>
    </div> : active && <div className="um-zen-lesson">
      {preparing ? <>
        <div className="grid gap-2 rounded-lg bg-muted/40 p-3 motion-safe:animate-pulse" aria-hidden="true">
          <span className="h-3 w-4/5 rounded bg-muted" />
          <span className="h-3 w-3/5 rounded bg-muted" />
          <span className="mt-2 h-10 rounded bg-muted" />
        </div>
        <p className="um-zen-lesson-status" role="status">{t(requireScaffold ? '正在准备零基础图解与动手练习…' : '小宇正在为本幕准备微课与快检…')}</p>
      </> : <div>
        <p className="um-zen-lesson-status" role="alert">{t(
          lessonQuery.isError && !generationFailed ? '暂时无法读取微课件。'
            : requireScaffold ? '暂时无法准备本幕的零基础图解。' : '暂时无法生成微课件。',
        )}</p>
        <button type="button" className="um-agent-button um-zen-secondary mt-2" onClick={regenerate}>
          {t('重新生成本幕微课')}
        </button>
      </div>}
    </div>}
    {renderActions({ hasQuickCheck: !!check, quickCheckCorrect, firstTryCorrect, ready: !!lesson })}
  </>;
}
