import { useId, useState, type FormEvent } from 'react';
import { t, useLocale } from '@/i18n';
import type { StageReviewAnswer, StageReviewQuestion, StageSignalsResponse } from '@/lib/stageSignals';
import './StageReview.css';

type Props = {
  question: StageReviewQuestion;
  onAnswer: (answer: StageReviewAnswer) => Promise<StageSignalsResponse>;
  onBack: () => void;
};

export function StageReview({ question, onAnswer, onBack }: Props) {
  const locale = useLocale();
  const titleId = useId();
  const [optionId, setOptionId] = useState('');
  const [placements, setPlacements] = useState<ReadonlyMap<string, string>>(new Map());
  const [pending, setPending] = useState(false);
  const [error, setError] = useState(false);
  const [outcome, setOutcome] = useState<StageSignalsResponse>();
  const ready = question.kind === 'choice' ? !!optionId : question.items.every(item => placements.get(item.id));

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!ready || pending) return;

    const answer: StageReviewAnswer = question.kind === 'choice'
      ? { option_id: optionId }
      : { placements: Object.fromEntries(placements) };
    setPending(true);
    setError(false);
    try {
      const result = await onAnswer(answer);
      if (result.review_status === 'mastered' || result.review_outcome === 'incorrect') {
        setOutcome(result);
      } else {
        setError(true);
      }
    } catch {
      setError(true);
    } finally {
      setPending(false);
    }
  }

  if (outcome) {
    const mastered = outcome.review_status === 'mastered';
    const nextReview = outcome.review_due_at && new Date(outcome.review_due_at).toLocaleString(locale);
    return (
      <section className="stage-scene" aria-labelledby={titleId}>
        <p className="stage-kicker">
          <span className={`stage-kicker-pill${mastered ? ' emerald' : ''}`}>
            {t(mastered ? '长期掌握' : '闭卷回血')}
          </span>
        </p>
        <h2 className="stage-headline" id={titleId}>
          <span role="status">{t(mastered ? '闭卷复测通过' : '本次闭卷复测未通过')}</span>
        </h2>
        {!mastered && nextReview && (
          <div className="stage-insight mirror-hit">
            <p className="stage-insight-text">{t('下次复测时间为 {0}。', { 0: nextReview })}</p>
          </div>
        )}
        <div className="stage-action-dock">
          <button type="button" className={`stage-primary${mastered ? ' emerald' : ''}`} onClick={onBack}>
            {t('返回知识图谱')}
          </button>
        </div>
      </section>
    );
  }

  return (
    <section className="stage-scene" aria-labelledby={titleId}>
      <p className="stage-kicker">
        <span className="stage-kicker-pill">{t('闭卷回血')}</span>
      </p>
      <h2 className="stage-headline" id={titleId}>{t(question.prompt)}</h2>
      <form className="stage-review-form" aria-busy={pending} onSubmit={submit}>
        <fieldset className="stage-reason neutral" aria-labelledby={titleId} disabled={pending}>
          {question.kind === 'choice' ? (
            <div className="stage-reason-options">
              {question.options.map((option, index) => (
                <label className="stage-reason-option stage-review-choice" key={option.id}>
                  <input
                    type="radio"
                    name={titleId}
                    value={option.id}
                    checked={optionId === option.id}
                    onChange={() => setOptionId(option.id)}
                  />
                  <span className="stage-option-key" aria-hidden="true">{String.fromCharCode(65 + index)}.</span>
                  <span>{t(option.label)}</span>
                </label>
              ))}
            </div>
          ) : question.items.map(item => (
            <label className="stage-review-sort-row" key={item.id}>
              <span>{t(item.label)}</span>
              <select
                value={placements.get(item.id) ?? ''}
                onChange={event => {
                  const bucketId = event.target.value;
                  setPlacements(current => new Map(current).set(item.id, bucketId));
                }}
              >
                <option value="">{t('选择归类')}</option>
                {question.buckets.map(bucket => <option key={bucket.id} value={bucket.id}>{t(bucket.title)}</option>)}
              </select>
            </label>
          ))}
        </fieldset>
        {error && (
          <p className="stage-review-error" role="alert">{t('暂时无法提交复测，请再试一次。')}</p>
        )}
        <div className="stage-action-dock">
          <button className="stage-primary accent" type="submit" disabled={!ready || pending}>
            {t(pending ? '正在提交…' : '提交复测')}
          </button>
          <button type="button" className="stage-ghost" disabled={pending} onClick={onBack}>{t('返回知识图谱')}</button>
        </div>
      </form>
    </section>
  );
}
