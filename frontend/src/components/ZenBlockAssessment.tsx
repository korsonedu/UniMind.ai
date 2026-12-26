import { useLayoutEffect, useRef, useState } from 'react';
import { AnswerAssistance } from './AnswerAssistance';
import { MarkdownContent } from '@/components/MarkdownContent';
import { MorphButton } from '@/components/ui/morph-button';
import { CircleNotch } from '@phosphor-icons/react';
import type { ZenAssessmentResult } from '@/hooks/useZenBlockAssessment';
import { t, useLocale } from '@/i18n';
import type { LearningTask } from '@/lib/projectLearning';
import { processMathContent } from '@/lib/utils';
import { MisconceptionMirrorPanel } from '@/pages/xiaoyu/visuals/MisconceptionMirrorPanel';
import './stages/stages.css';
import './ZenBlockAssessment.css';

type AssessmentQuestion = {
  id: number;
  text: string;
  options: string[] | Record<string, string>;
  knowledgePoint?: string;
  responseType?: LearningTask['response_type'];
};

type AssessmentFeedback = {
  correct: boolean;
  userAnswer: string;
  correctAnswer: string;
  analysis: string;
  feedback?: string;
  examId: number;
  questionId?: number;
  position: number;
  misconceptionLabel?: string;
  projectId: number;
};

type AssessmentQuestionView = {
  status: 'question';
  question: AssessmentQuestion;
  questionKey?: string;
  feedback?: AssessmentFeedback;
  pending: boolean;
  error?: string;
  last: boolean;
  onAnswer: (answer: string, assistance: string) => void;
  onNext: () => void;
};

type AssessmentExitActions = {
  onReturnToGraph: () => void;
  onReviewWeakness: (atomId: number) => void;
};

type AssessmentCompleteView = {
  status: 'complete';
  result: ZenAssessmentResult;
} & AssessmentExitActions;

export type ZenBlockAssessmentProps = (
  | { status: 'loading' }
  | { status: 'error'; error: string; onRetry: () => void }
  | AssessmentQuestionView
  | AssessmentCompleteView
) & Partial<AssessmentExitActions>;

function matchingOption(options: readonly [string, string][], answer: string) {
  const text = answer.trim();
  const key = /^([A-D])(?:[.、\s:：-]|$)/i.exec(text)?.[1]?.toUpperCase();
  return options.find(([letter]) => letter === key) ?? options.find(([, option]) => option.trim() === text);
}

function QuestionView({
  question, feedback, pending, error, last, onAnswer, onNext,
}: AssessmentQuestionView) {
  const [answer, setAnswer] = useState('');
  const [assistance, setAssistance] = useState('unknown');
  const optionEntries = Array.isArray(question.options)
    ? question.options.map((text, index): [string, string] => [String.fromCharCode(65 + index), text])
    : Object.entries(question.options).sort(([a], [b]) => a.localeCompare(b));
  const options = optionEntries.filter(([, text]) => text.trim());
  const pickedOption = feedback ? matchingOption(options, feedback.userAnswer) : options.find(([, option]) => option === answer);
  const correctOption = feedback && matchingOption(options, feedback.correctAnswer);
  const objective = question.responseType === 'objective' || options.length > 0;
  const locked = pending || !!feedback;
  const heading = useRef<HTMLHeadingElement>(null);

  useLayoutEffect(() => {
    const scroll = heading.current?.closest<HTMLElement>('.um-agent-scroll');
    if (scroll) scroll.scrollTop = 0;
    heading.current?.focus({ preventScroll: true });
  }, []);

  return <div className="stage-scene zen-assessment-question" data-motion-reveal="fade">
    <div className="zen-assessment-original">
      {question.knowledgePoint && <p className="stage-kicker">{question.knowledgePoint}</p>}
      <h2 className="zen-assessment-sr-heading" ref={heading} tabIndex={-1}>{t('本题题干')}</h2>
      <MarkdownContent className="zen-assessment-stem" content={processMathContent(question.text)} />

      {!feedback && <AnswerAssistance value={assistance} disabled={pending} onChange={setAssistance} />}
      {objective ? <div className="zen-assessment-options" role="group" aria-label={t('选择答案')}>
        {options.map(([key, option]) => {
          const selected = pickedOption?.[0] === key;
          const result = correctOption?.[0] === key || (selected && feedback?.correct) ? 'correct'
            : selected && feedback ? 'wrong' : undefined;

          return <button
            key={key} type="button" className="zen-assessment-option"
            aria-pressed={selected} aria-busy={selected && pending && !feedback || undefined} data-result={result} disabled={locked}
            onClick={() => {
              setAnswer(option);
              onAnswer(option, assistance);
            }}
          >
            <span className="zen-assessment-option-key shrink-0 whitespace-nowrap">{key}.</span>
            <MarkdownContent className="zen-assessment-option-text" content={processMathContent(option)} />
            {selected && pending && !feedback && <span className="zen-assessment-option-pending">
              <CircleNotch size={15} className="motion-safe:animate-spin" aria-hidden="true" />{t('正在判分…')}
            </span>}
          </button>;
        })}
      </div> : <form className="zen-assessment-answer" onSubmit={event => {
        event.preventDefault();
        if (!locked && answer.trim()) onAnswer(answer.trim(), assistance);
      }}>
        <textarea
          className="zen-assessment-written-answer" aria-label={t('本题答案')}
          placeholder={t('写下你的解释、分析或计算过程…')} maxLength={20000}
          value={feedback?.userAnswer ?? answer} disabled={locked}
          onChange={event => setAnswer(event.target.value)}
        />
        {!feedback && <MorphButton type="submit" className="stage-primary accent"
          status={pending ? 'loading' : error ? 'error' : 'idle'} disabled={!answer.trim()}
          idleLabel={t('提交答案')} loadingLabel={t('正在判分…')} errorLabel={t('重试提交')} />}
      </form>}
    </div>

    <span role="status" className="sr-only">{pending && !feedback ? t('正在判分…') : ''}</span>
    {error && <p role="alert" className="zen-assessment-error">{error}</p>}

    {feedback && <>
      {feedback.correct ? <div role="status" className="zen-assessment-confirmation">
        <strong><span aria-hidden="true">✓ </span>{t('答对了')}</strong>
        <MarkdownContent content={processMathContent(firstSentence(feedback.analysis || feedback.feedback || '') || t('你的判断符合本题的关键条件。'))} />
      </div> : <div className="zen-assessment-diagnosis">
        <p role="status" className="zen-assessment-status">{t('这题答错了，看看刚才踩中了哪种误区。')}</p>
        <MisconceptionMirrorPanel
          compact
          key={feedback.examId}
          questionId={feedback.questionId}
          examId={feedback.examId}
          position={feedback.position}
          projectId={feedback.projectId}
          questionText={question.text}
          userAnswer={feedback.userAnswer}
          correctAnswer={correctOption?.[1] || feedback.correctAnswer}
          analysis={feedback.analysis || feedback.feedback || ''}
          misconceptionLabel={feedback.misconceptionLabel}
        />
      </div>}
      <div className="stage-action-dock">
        <button type="button" className="stage-primary accent" disabled={pending} onClick={onNext}>
          {last ? t('查看结算 →') : t('下一题 →')}
        </button>
      </div>
    </>}
  </div>;
}

function firstSentence(value: string) {
  const text = value.trim();
  return text.match(/^[^。！？\n]+[。！？]/)?.[0] ?? text.split('\n')[0];
}

function Settlement({ result, onReturnToGraph, onReviewWeakness }: AssessmentCompleteView) {
  const { passed, accuracy, reviewDueAt, pitfallCount, skippedLearning, weakSpots } = result;
  const heading = useRef<HTMLHeadingElement>(null);
  useLayoutEffect(() => {
    const scroll = heading.current?.closest<HTMLElement>('.um-agent-scroll');
    if (scroll) scroll.scrollTop = 0;
    heading.current?.focus({ preventScroll: true });
  }, []);

  return <div className="stage-scene zen-assessment-settlement" data-passed={passed}>
    <p className="stage-kicker"><span className={`stage-kicker-pill${passed ? ' emerald' : ''}`}>
      {passed ? (skippedLearning ? t('跳级通关') : t('学后通关')) : t('定向补洞')}
    </span></p>
    <h2 className="stage-headline" ref={heading} tabIndex={-1}>
      {passed ? t('本块已初通') : t('先补刚才卡住的知识点')}
    </h2>
    {passed ? <>
      <dl className="zen-assessment-metrics">
        {accuracy !== null && <div><dt>{t('得分率')}</dt><dd>{Math.round(accuracy * 100)}%</dd></div>}
        <div><dt>{t('排雷数')}</dt><dd>{pitfallCount}</dd></div>
        <div><dt>{t('省下的时间')}</dt><dd>{skippedLearning ? t('跳过本块学习') : t('省去重复回看')}</dd></div>
      </dl>
      {reviewDueAt && <p className="zen-assessment-schedule">{t('本块已初通 · 72 小时后图谱将提醒 10 秒闭卷回血，通过即锁死长期掌握')}</p>}
      <div className="stage-action-dock">
        <button type="button" className="stage-primary emerald" onClick={onReturnToGraph}>
          {t('返回图谱，点亮本块并解锁下一块 →')}
        </button>
      </div>
    </> : <>
      <ul className="zen-assessment-weaknesses" aria-label={t('待补的知识点')}>
        {weakSpots.map(spot => <li key={spot.atomId}>{spot.label}</li>)}
      </ul>
      <div className="stage-action-dock">
        {weakSpots.length > 0 && <button type="button" className="stage-primary accent"
          onClick={() => onReviewWeakness(weakSpots[0].atomId)}>
          {t('🎯 只补这 1 幕漏洞（2 分钟）')}
        </button>}
        <button type="button" className="stage-ghost" onClick={onReturnToGraph}>{t('返回知识图谱')}</button>
      </div>
    </>}
  </div>;
}

export function ZenBlockAssessment(props: ZenBlockAssessmentProps) {
  useLocale();

  return <section className="lesson-stages zen-block-assessment" aria-label={t('本块通关检测')}>
    <div className="stage-wrap">
      {props.status === 'loading' && <div role="status" className="zen-assessment-loading">
        <p>{t('正在为你准备本块检测题…')}</p>
        <div className="zen-assessment-skeleton" aria-hidden="true"><span /><span /><span /><span /></div>
      </div>}
      {props.status === 'error' && <div className="stage-scene">
        <p role="alert" className="zen-assessment-error">{props.error}</p>
        <div className="stage-action-dock">
          <button type="button" className="stage-primary accent" onClick={props.onRetry}>{t('重试')}</button>
        </div>
      </div>}
      {props.status === 'question' && <QuestionView key={props.questionKey ?? props.question.id} {...props} />}
      {props.status === 'complete' && <Settlement {...props} />}
    </div>
  </section>;
}
