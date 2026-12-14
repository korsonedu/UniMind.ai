import { useState } from 'react';
import { Plus, Trash } from '@phosphor-icons/react';
import { t } from '@/i18n';
import { MorphButton } from '@/components/ui/morph-button';
import { useFieldFeedback } from '@/components/ui/field-feedback';
import type { QuestionItemPatch } from '@/lib/workbenchQuestionBankApi';
import type { ProjectQuestionItemDetail } from '@/types/workbench';
import { QuestionBankConfirm, QuestionBankDialog } from './QuestionBankDialog';
import { answerTokens, questionNumber, questionTypes } from './questionBankPractice';

export function QuestionEditorDialog({ item, busy, error, onClose, onSave, onDelete }: {
  item: ProjectQuestionItemDetail;
  busy: boolean;
  error?: string;
  onClose: () => void;
  onSave: (draft: QuestionItemPatch) => void;
  onDelete: () => void;
}) {
  const [draft, setDraft] = useState({
    number_label: item.number_label, section_title: item.section_title, question_type: item.question_type,
    material_stem: item.material_stem, prompt: item.prompt, options: item.options, explanation: item.explanation,
  });
  const [answer, setAnswer] = useState(() => answerTokens(item.correct_answer).join(item.question_type === 'fill_blank' ? '\n' : '、'));
  const feedback = useFieldFeedback();
  const promptField = feedback.field('prompt');
  const { question_type: type, options } = draft;
  const listAnswer = type === 'fill_blank' || type === 'multiple_choice';
  const choice = type === 'single_choice' || type === 'multiple_choice';
  const nextKey = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ'.split('').find(key => !options.some(option => option.key.toUpperCase() === key));

  return <QuestionBankDialog title={t('纠错编辑')} busy={busy} onClose={onClose}>
    <form className="qbank-form um-feedback-form" noValidate onSubmit={event => {
      event.preventDefault();
      if (busy) return;
      const duplicate = options.findIndex((option, index) => option.key && options.slice(0, index).some(previous => previous.key === option.key));
      if (!feedback.validate(event.currentTarget, duplicate < 0 ? {} : {
        [`option-key-${duplicate}`]: t('选项编号不能重复。'),
      })) return;
      const text = answer.trim();
      const correct_answer = !text ? null
        : type === 'fill_blank' ? text.split('\n').map(value => value.trim())
        : type === 'multiple_choice' ? text.toUpperCase().split(/[\s,，、]+/).flatMap(value => [...value]) : text;
      const changed: QuestionItemPatch = Object.fromEntries(Object.entries(draft).filter(([key, value]) =>
        value !== item[key as keyof typeof draft]));
      if (type !== item.question_type || JSON.stringify(correct_answer) !== JSON.stringify(item.correct_answer)) {
        changed.correct_answer = correct_answer;
      }
      if (Object.keys(changed).length) onSave(changed);
      else onClose();
    }}>
      <div className="qbank-fields">
        <label>{t('题号')}<input className="um-wb-studio-input" maxLength={40} disabled={busy} value={draft.number_label}
          onChange={event => setDraft({ ...draft, number_label: event.target.value })} /></label>
        <label>{t('章节')}<input className="um-wb-studio-input" maxLength={200} disabled={busy} value={draft.section_title}
          onChange={event => setDraft({ ...draft, section_title: event.target.value })} /></label>
        <label>{t('题型')}<select className="um-wb-studio-input" value={type} disabled={busy}
          onChange={event => setDraft({ ...draft, question_type: event.target.value as typeof type })}>
          {Object.entries(questionTypes).map(([key, label]) => <option key={key} value={key}>{t(label)}</option>)}
        </select></label>
      </div>
      <label className="qbank-field">{t('题目材料')}<textarea className="um-wb-studio-input" rows={3} value={draft.material_stem} disabled={busy}
        onChange={event => setDraft({ ...draft, material_stem: event.target.value })} /></label>
      <label className="qbank-field">{t('题干')}<textarea {...promptField.props} className="um-wb-studio-input" rows={4} value={draft.prompt} required disabled={busy}
        onChange={event => setDraft({ ...draft, prompt: event.target.value })} />{promptField.error}</label>
      {(choice || options.length > 0) && <fieldset className="qbank-editor-options" disabled={busy}>
        <legend>{t('选项')}</legend>
        {options.map((option, index) => {
          const keyField = feedback.field(`option-key-${index}`);
          const textField = feedback.field(`option-text-${index}`);
          return <div key={index} className="qbank-editor-option">
            <input {...keyField.props} className="um-wb-studio-input" aria-label={t('选项 {0} 编号', { 0: index + 1 })} maxLength={1} pattern="[A-Za-z]" required value={option.key}
              onChange={event => setDraft({ ...draft, options: options.map((row, i) => i === index ? { ...row, key: event.target.value.toUpperCase() } : row) })} />
            <input {...textField.props} className="um-wb-studio-input" aria-label={t('选项 {0} 内容', { 0: index + 1 })} required value={option.text}
              onChange={event => setDraft({ ...draft, options: options.map((row, i) => i === index ? { ...row, text: event.target.value } : row) })} />
            <button type="button" className="um-agent-icon-button" aria-label={t('删除选项 {0}', { 0: index + 1 })}
              onClick={() => { feedback.clear(); setDraft({ ...draft, options: options.filter((_, i) => i !== index) }); }}><Trash size={16} /></button>
            <div className="qbank-option-errors">{keyField.error}{textField.error}</div>
          </div>;
        })}
        <button type="button" className="um-agent-button" disabled={!nextKey || options.length >= 26} onClick={() => {
          if (nextKey) setDraft({ ...draft, options: [...options, { key: nextKey, text: '' }] });
        }}><Plus size={16} />{t('添加选项')}</button>
      </fieldset>}
      <label className="qbank-field">{t('标准答案')}
        <textarea className="um-wb-studio-input" value={answer} disabled={busy} rows={choice || type === 'true_false' ? 1 : 3}
          onChange={event => setAnswer(event.target.value)}
          placeholder={type === 'true_false' ? 'T / F' : listAnswer
            ? t(type === 'fill_blank' ? '每空一行' : '用顿号分隔选项，如 A、C') : undefined} />
        <small className="um-wb-muted">{t('留空表示原卷未附标准答案。')}</small>
      </label>
      <label className="qbank-field">{t('题目解析')}<textarea className="um-wb-studio-input" rows={3} value={draft.explanation} disabled={busy}
        onChange={event => setDraft({ ...draft, explanation: event.target.value })} /></label>
      {error && <p className="um-wb-error" role="alert">{error}</p>}
      <footer className="qbank-dialog-actions">
        <QuestionBankConfirm destructive title={t('删除这道题？')} description={`${t('将从题库中删除第 {0} 题及其练习进度。', { 0: questionNumber(item) })} ${t('确认后可在 5 秒内撤销。')}`}
          action={t('删除')} onConfirm={onDelete}>
          <button type="button" className="um-agent-button qbank-danger-action" disabled={busy}><Trash size={16} />{t('删除此题')}</button>
        </QuestionBankConfirm>
        <MorphButton type="submit" status={busy ? 'loading' : error ? 'error' : 'idle'}
          idleLabel={t('保存修改')} loadingLabel={t('保存中…')} errorLabel={t('重试保存')} />
      </footer>
    </form>
  </QuestionBankDialog>;
}
