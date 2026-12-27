import { getLLMConfig, hasInstanceLocalCodex } from '@/lib/llmConfig';
import { useId, useState } from 'react';
import { ArrowClockwise } from '@phosphor-icons/react';
import { MorphButton } from '@/components/ui/morph-button';
import { t } from '@/i18n';
import type { StudioQuizAnswer, StudioQuizAttempt, StudioQuizQuestion, StudioQuizResult } from '@/types/workbench';
import { CitationPill } from './CitationPill';
import { studioQuizAnswers, type StudioQuizDrafts } from './studioPractice';
import type { WorkbenchCitationContextValue } from './workbenchCitations';

function answerLabel(question: StudioQuizQuestion, value: StudioQuizResult['answer']) {
  if (value === null) return t('未作答');
  return question.type === 'single_choice' && typeof value === 'number' ? question.options[value] : value;
}

export function StudioQuizView({ questions, attempt, submitting, submissionFailed, onSubmit, ...citationContext }: WorkbenchCitationContextValue & {
  questions: StudioQuizQuestion[];
  attempt?: StudioQuizAttempt;
  submitting: boolean;
  submissionFailed: boolean;
  onSubmit: (answers: StudioQuizAnswer[]) => Promise<boolean>;
}) {
  const formId = useId();
  const [drafts, setDrafts] = useState<StudioQuizDrafts>({});
  const [retaking, setRetaking] = useState(false);
  const results = retaking ? undefined : attempt;
  const answers = studioQuizAnswers(questions, drafts);

  const estimated = getLLMConfig().mode === 'platform' && !hasInstanceLocalCodex()
    ? answers.filter(a => questions.some(q => q.id === a.question_id && q.type === 'subjective')).length : 0;
  return <form className="um-wb-quiz" onSubmit={async event => {
    event.preventDefault();
    if (submitting || !answers.length || results) return;
    if (await onSubmit(answers)) setRetaking(false);
  }}>
    {results && <div className="um-wb-quiz-score" role="status">
      <span>{t('本次得分')}</span>
      {!!results.platform_calls && <span>{t('已用平台额度 {0} 次', { 0: results.platform_calls })}</span>}
      <strong>{results.score} / {results.max_score}</strong>
    </div>}
    {questions.map((question, index) => {
      const result = results?.results.find(row => row.question_id === question.id);
      return <fieldset className="um-wb-quiz-question" key={question.id} disabled={submitting}>
        <legend>{index + 1}. {question.prompt}</legend>
        {result ? <div className="um-wb-quiz-feedback">
          <strong className="um-wb-quiz-points" data-full={result.score === result.max_score}>{t('得分 {0} / {1}', { 0: result.score, 1: result.max_score })}</strong>
          <p><b>{t('你的答案')}</b> {answerLabel(question, result.answer)}</p>
          <p><b>{t('参考答案')}</b> {answerLabel(question, result.correct_answer)}</p>
          {result.explanation && <p><b>{t('解析')}</b> {result.explanation}</p>}
          {result.feedback && <p>{result.feedback}</p>}
          <CitationPill citation={result.citation} {...citationContext} />
        </div> : question.type === 'single_choice' ? <div className="um-wb-quiz-options">
          {question.options.map((option, optionIndex) => <label key={option}>
            <input type="radio" name={`${formId}-${question.id}`} checked={drafts[question.id] === optionIndex}
              onChange={() => setDrafts(previous => ({ ...previous, [question.id]: optionIndex }))} />
            {option}
          </label>)}
        </div> : <textarea className="um-wb-studio-input" rows={4} maxLength={4000}
          aria-label={t('第 {0} 题作答', { 0: index + 1 })} placeholder={t('写下你的推理过程')}
          value={drafts[question.id] ?? ''} onChange={event => setDrafts(previous => ({ ...previous, [question.id]: event.target.value }))} />}
      </fieldset>;
    })}
    <div className="um-wb-studio-tools">
      {results ? <>
        <button type="button" className="um-agent-button" onClick={() => { setDrafts({}); setRetaking(true); }}>
          <ArrowClockwise size={15} />{t('重新作答')}
        </button>
      </> : <>
        {estimated > 0 && <span>{t('最多使用 {0} 次平台额度', { 0: estimated })}</span>}
        <MorphButton type="submit" className="um-agent-button um-agent-button-primary" disabled={!answers.length}
          status={submitting ? 'loading' : submissionFailed ? 'error' : 'idle'}
          idleLabel={t('提交批改')} loadingLabel={t('正在批改…')} errorLabel={t('重试提交')} />
        <span className="um-wb-muted">{t('已作答 {0} / {1}', { 0: answers.length, 1: questions.length })}</span>
      </>}
    </div>
  </form>;
}
