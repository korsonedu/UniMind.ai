import { useState } from 'react';
import { t } from '@/i18n';
import type { QuestionBankCreate } from '@/lib/workbenchQuestionBankApi';
import type { ProjectSourceSummary } from '@/types/workbench';
import { sourceTypeLabel } from '../workbenchSourcePresentation';
import { QuestionBankDialog } from './QuestionBankDialog';

export function CreateQuestionBankDialog({ sources, selected, busy, error, onClose, onCreate }: {
  sources: ProjectSourceSummary[];
  selected: ProjectSourceSummary[];
  busy: boolean;
  error?: string;
  onClose: () => void;
  onCreate: (draft: QuestionBankCreate) => void;
}) {
  const [questionIds, setQuestionIds] = useState(() => selected.map(source => source.id));
  const [answerIds, setAnswerIds] = useState<string[]>([]);
  const ready = sources.filter(source => source.status === 'ready');
  const readyIds = new Set(ready.map(source => source.id));
  const questions = questionIds.filter(id => readyIds.has(id));
  const answers = answerIds.filter(id => readyIds.has(id));
  const [customTitle, setCustomTitle] = useState<string>();
  const title = customTitle ?? ready.find(source => source.id === questions[0])?.title.slice(0, 240) ?? '';
  const toggle = (ids: string[], id: string) => ids.includes(id) ? ids.filter(value => value !== id) : [...ids, id];

  return <QuestionBankDialog title={t('新建电子题库')} description={t('选择题目资料，可另选一份或多份答案与解析资料。')} busy={busy} onClose={onClose}>
    <form className="qbank-form" onSubmit={event => {
      event.preventDefault();
      if (busy || !questions.length) return;
      onCreate({ source_ids: questions, answer_source_ids: answers.length ? answers : undefined, title: title.trim() || undefined });
    }}>
      <label className="qbank-field">{t('题库名称')}
        <input className="um-wb-studio-input" value={title} maxLength={240} disabled={busy}
          onChange={event => setCustomTitle(event.target.value)} />
      </label>
      <div className="qbank-form-sources">
        <fieldset disabled={busy}>
          <legend>{t('题目资料')}</legend>
          {ready.map(source => <label className="qbank-source-option" key={source.id}>
            <input type="checkbox" checked={questions.includes(source.id)} onChange={() => {
              setQuestionIds(toggle(questions, source.id));
              setAnswerIds(answers.filter(id => id !== source.id));
            }} />
            <span>{source.title}<small>{sourceTypeLabel(source)}</small></span>
          </label>)}
          {!ready.length && <p className="um-wb-muted">{t('暂无已就绪的资料')}</p>}
        </fieldset>
        <fieldset disabled={busy}>
          <legend>{t('答案 / 解析资料（选填）')}</legend>
          {ready.filter(source => !questions.includes(source.id)).map(source => <label className="qbank-source-option" key={source.id}>
            <input type="checkbox" checked={answers.includes(source.id)} onChange={() => setAnswerIds(toggle(answers, source.id))} />
            <span>{source.title}<small>{sourceTypeLabel(source)}</small></span>
          </label>)}
          {!ready.some(source => !questions.includes(source.id)) && <p className="um-wb-muted">{t('暂无其他已就绪的资料')}</p>}
        </fieldset>
      </div>
      <p className="um-wb-muted">{t('后台建库使用平台额度，每个有效提取单元计一次，重试跳过已完成部分。')}</p>
      {error && <p className="um-wb-error" role="alert">{error}</p>}
      <footer className="qbank-dialog-actions">
        <button type="button" className="um-agent-button" disabled={busy} onClick={onClose}>{t('取消')}</button>
        <button type="submit" className="um-agent-button um-agent-button-primary" disabled={busy || !questions.length}>
          {busy ? t('正在创建…') : t('创建题库')}
        </button>
      </footer>
    </form>
  </QuestionBankDialog>;
}
