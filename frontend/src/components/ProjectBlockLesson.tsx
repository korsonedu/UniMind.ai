import { isInterestLearning } from '@/lib/learningPolicy';
import { useEffect, useId, type ComponentProps, type ReactNode } from 'react';
import { Disclosure } from '@/components/ui/collapse';
import { t, useLocale } from '@/i18n';
import {
  atomMicroLessonQuickCheck,
  hasAtomMicroLessonScaffold,
  readyAtomMicroLesson, reportLearnerSignal, resolvePublicAssetLink, zenMicroLessonStyle,
} from '@/lib/knowledgeBuilderApi';
import { useAtomMicroLessonGeneration, useAtomMicroLessonQuery, useStartAtomMicroLesson } from '@/hooks/useAtomMicroLesson';
import { useAuthStore } from '@/store/useAuthStore';
import type { BlockStep, KnowledgeTreeBuildDetail, LearnerLevel, LearningBlock, MicroLessonQuickCheck, MicroLessonStyle, TreeAtomPoint } from '@/types/knowledgeBuilder';
import { MicroLessonUpgrade } from './MicroLessonUpgrade';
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
  projectId?: number;
  style?: MicroLessonStyle;
  requireScaffold?: boolean;
  canSend: boolean;
  onSend: (text: string) => void;
  checkAttempt?: QuickCheckAttempt;
  onCheckAttempt: (attempt: QuickCheckAttempt) => void;
  renderActions: (state: {
    lessonVersion?: number;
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

  return collapsible ? <Disclosure className="um-zen-lesson-details" label={title} labelId={titleId}>
    {content}
  </Disclosure> : content;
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

function ProjectBlockLessonContent({ tree, block, step, atom, active, learnerLevel, projectId, style = zenMicroLessonStyle(tree), requireScaffold, canSend, onSend, checkAttempt, onCheckAttempt, renderActions }: Props) {
  useLocale();
  const userId = useAuthStore(state => state.user?.id);
  const lessonQuery = useAtomMicroLessonQuery(userId, tree.id, atom.id, learnerLevel, style, active);
  const { generate, generating, generationIdle, generationFailed } = useAtomMicroLessonGeneration(userId, tree.id, atom.id, learnerLevel, style);

  const storedLesson = lessonQuery.data;
  const availableLesson = lessonQuery.lesson;
  const lesson = !requireScaffold || availableLesson?.upgrade_available || hasAtomMicroLessonScaffold(availableLesson)
    ? readyAtomMicroLesson(availableLesson) : undefined;
  const refreshing = generating || lessonQuery.polling;
  const refreshFailed = generationFailed || !!lesson?.error_message;
  const shouldGenerate = active && !!storedLesson && !lesson && !lessonQuery.isError
    && storedLesson.status !== 'generating' && storedLesson.status !== 'failed' && !storedLesson.error_message && !generating
    && (storedLesson.exists ? generationIdle : !generationFailed);
  useEffect(() => {
    if (shouldGenerate) generate(storedLesson?.exists === true);
  }, [generate, shouldGenerate, storedLesson?.exists]);

  const interest = isInterestLearning(tree);
  useStartAtomMicroLesson({
    buildId: tree.id, atomId: atom.id, projectId, blockId: block.id, lessonVersion: lesson?.version,
  }, active && !!lesson, interest);

  const check = interest ? undefined : atomMicroLessonQuickCheck(lesson);
  const checkIdentity = check && JSON.stringify([
    lesson?.id, lesson?.version, check.question, check.answer, check.options.map(option => [option.key, option.label]),
  ]);
  const attempt = checkAttempt?.identity === checkIdentity ? checkAttempt : undefined;
  const quickCheckCorrect = !!attempt && attempt.choice === check?.answer;
  const firstTryCorrect = quickCheckCorrect && !attempt.hadWrongAnswer;
  const preparing = active && (lessonQuery.isPending || refreshing || shouldGenerate);
  const streamingCourse = tree.requirements.streaming_cold_start === true;
  const regenerate = () => {
    if (active && !preparing) generate(true);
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
      {active && (lesson.upgrade_available || refreshing || refreshFailed) && <MicroLessonUpgrade reason={lesson.stale_reason}
        pending={refreshing} failed={refreshFailed} errorMessage={lesson.error_message} onUpgrade={regenerate} />}
      <ProjectBlockLessonBody key={`${lesson.id}:${lesson.version}`}
        hook={lesson.hook_summary} narration={lesson.narration_script} terms={lesson.key_terms}
        decision={lesson.scenario_decision} visuals={lesson.visuals}
        atom={atom} block={block} step={step} canSend={canSend} onSend={onSend}>
        {check && <QuickCheck
          check={check} choice={attempt?.choice} refreshing={refreshing} collapsible={!!lesson.scenario_decision}
          onChoose={chooseOption} />}
        {!!lesson.pitfalls?.length && <Disclosure className="um-zen-lesson-details" label={t('易混误区与防坑点拨')}>
          <ul className="list-disc space-y-1 ps-5">{lesson.pitfalls.map((pitfall, index) => <li key={index}>{t(pitfall)}</li>)}</ul>
        </Disclosure>}
        {!!lesson.citations?.length && <Disclosure className="um-zen-lesson-details" label={t('参考资料')}>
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
        </Disclosure>}
      </ProjectBlockLessonBody>
    </div> : active && <div className="um-zen-lesson">
      {preparing ? <>
        <div className="grid gap-2 rounded-lg bg-muted/40 p-3 motion-safe:animate-pulse" aria-hidden="true">
          <span className="h-3 w-4/5 rounded bg-muted" />
          <span className="h-3 w-3/5 rounded bg-muted" />
          <span className="mt-2 h-10 rounded bg-muted" />
        </div>
        <p className="um-zen-lesson-status" role="status">{t(requireScaffold ? '正在准备零基础图解与动手练习…' : interest ? '小宇正在为你准备微课…' : '小宇正在为本幕准备微课与快检…')}</p>
      </> : <div>
        <p className="um-zen-lesson-status" role="alert">{t(
          lessonQuery.isError && !generationFailed ? '暂时无法读取微课件。'
            : storedLesson?.error_message || (requireScaffold ? '暂时无法准备本幕的零基础图解。' : '暂时无法生成微课件。'),
        )}</p>
        <button type="button" className="um-agent-button um-zen-secondary mt-2" onClick={regenerate}>
          {t('重新生成本幕微课')}
        </button>
      </div>}
    </div>}
    {renderActions({ lessonVersion: lesson?.version, hasQuickCheck: !!check, quickCheckCorrect, firstTryCorrect, ready: !!lesson })}
  </>;
}
