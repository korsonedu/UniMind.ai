import { Check, X } from '@phosphor-icons/react';
import { MarkdownContent } from '@/components/MarkdownContent';
import { t } from '@/i18n';
import type { ProjectQuestionItemDetail, QuestionAnswerValue } from '@/types/workbench';
import { answerTokens, normalizeDraft, questionOptions } from './questionBankPractice';

export function QuestionAnswerInput({ item, value, official, showResult, readOnly, disabled, exam, onChange, onSubmit }: {
  item: ProjectQuestionItemDetail;
  value: QuestionAnswerValue;
  official: QuestionAnswerValue;
  showResult: boolean;
  readOnly: boolean;
  disabled: boolean;
  exam: boolean;
  onChange: (answer: QuestionAnswerValue) => void;
  onSubmit: (answer: QuestionAnswerValue) => void;
}) {
  const { question_type: type } = item;
  const selected = answerTokens(value);
  const correct = showResult ? answerTokens(official) : [];
  const options = questionOptions(item);
  const submit = normalizeDraft(value);
  const editable = !readOnly && !disabled;
  const blankCount = Array.isArray(item.correct_answer) ? item.correct_answer.length
    : Math.max(1, item.prompt.match(/_{2,}|＿{2,}|（[ \u3000]*）|\([ \u3000]+\)/g)?.length ?? 0);

  if (type === 'single_choice' || type === 'multiple_choice' || type === 'true_false') return <div className="qbank-answer">
    {options.length ? <div className="qbank-options" data-boolean={type === 'true_false'} role="group" aria-label={t('作答选项')}>
      {options.map(({ key, text }) => {
        const picked = selected.includes(key);
        const state = correct.includes(key) ? 'correct' : picked && correct.length ? 'wrong' : picked ? 'selected' : undefined;
        return <button key={key} type="button" className="qbank-option" data-result={state}
          aria-pressed={picked} disabled={!editable}
          onClick={() => {
            if (type === 'multiple_choice') onChange(picked ? selected.filter(option => option !== key) : [...selected, key]);
            else if (exam) onChange(key);
            else onSubmit(key);
          }}>
          {type !== 'true_false' && <span className="qbank-option-key">{key}</span>}
          <MarkdownContent className="qbank-markdown" content={text} components={{ a: ({ children }) => <span>{children}</span> }} />
          {state === 'correct' && <><Check size={18} weight="bold" aria-hidden /><span className="sr-only">{t('正确选项')}</span></>}
          {state === 'wrong' && <><X size={18} weight="bold" aria-hidden /><span className="sr-only">{t('错误选项')}</span></>}
        </button>;
      })}
    </div> : <p className="um-wb-muted">{t('题目缺少选项，可在纠错编辑中补充。')}</p>}
    {type === 'multiple_choice' && options.length > 0 && !exam && !readOnly &&
      <button type="button" className="um-agent-button um-agent-button-primary" disabled={!editable || !submit}
        onClick={() => onSubmit(submit)}>{t('确认提交')}</button>}
  </div>;

  if (readOnly) return null;
  return <form className="qbank-answer" onSubmit={event => {
    event.preventDefault();
    if (!exam && editable && submit !== null) onSubmit(submit);
  }}>
    {type === 'fill_blank' ? <div className="qbank-fields">
      {Array.from({ length: blankCount }, (_, index) => <label key={index}>
        {t('第 {0} 空', { 0: index + 1 })}
        <input className="um-wb-studio-input" value={selected[index] ?? ''} disabled={!editable} onChange={event => {
          const blanks = Array.from({ length: blankCount }, (_, position) => position === index ? event.target.value : selected[position] ?? '');
          onChange(blanks);
        }} />
      </label>)}
    </div> : <label className="qbank-field">
      {t('你的作答')}
      <textarea className="um-wb-studio-input" rows={5} value={typeof value === 'string' ? value : ''} disabled={!editable}
        onChange={event => onChange(event.target.value)} />
      <small className="um-wb-muted">{t('{0} 字', { 0: typeof value === 'string' ? Array.from(value).length : 0 })}</small>
    </label>}
    {!exam && <button type="submit" className="um-agent-button um-agent-button-primary" disabled={!editable || submit === null}>
      {type === 'subjective' && (item.has_official_answer || item.rubric.length > 0) ? t('提交 AI 批改') : t('确认提交')}
    </button>}
  </form>;
}
