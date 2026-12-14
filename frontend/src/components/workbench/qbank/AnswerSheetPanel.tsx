import { useRef } from 'react';
import { useListReflow } from '@/hooks/useListReflow';
import { OdometerNumber } from '@/components/ui/odometer-number';
import { Star, X } from '@phosphor-icons/react';
import { t } from '@/i18n';
import type { ProjectQuestionItemDetail } from '@/types/workbench';
import { QuestionBankConfirm } from './QuestionBankDialog';
import { normalizeDraft, questionNumber, questionProgressStats, type QuestionDrafts } from './questionBankPractice';

export function AnswerSheetPanel({ items, currentId, drafts, busy, onPick, onClose, onReset }: {
  items: ProjectQuestionItemDetail[];
  currentId?: string;
  drafts?: QuestionDrafts;
  busy: boolean;
  onPick: (id: string) => void;
  onClose: () => void;
  onReset: () => void;
}) {
  const listRef = useRef<HTMLDivElement>(null);
  useListReflow(listRef, JSON.stringify(items.map(item => item.id)));
  const stats = questionProgressStats(items);
  const answered = drafts ? items.filter(item => normalizeDraft(drafts[item.id] ?? null) !== null).length : stats.answered;
  return <>
    <header className="qbank-dialog-heading">
      <h2>{t('答题卡')}</h2>
      <button type="button" className="um-agent-icon-button" aria-label={t('收起答题卡')} onClick={onClose}><X size={18} /></button>
    </header>
    <dl className="qbank-stats">
      <div><dt>{t('总题数')}</dt><dd>{stats.total}</dd></div>
      <div><dt>{t('已作答')}</dt><dd><OdometerNumber value={answered} /></dd></div>
      {!drafts && <>
        <div><dt>{t('正确率')}</dt><dd>{stats.accuracy}%</dd></div>
        <div><dt>{t('错题')}</dt><dd>{stats.wrong}</dd></div>
        <div><dt>{t('收藏')}</dt><dd>{stats.favorites}</dd></div>
      </>}
    </dl>
    <div ref={listRef} className="qbank-sheet-grid">
      {items.map(item => {
        const { id, progress } = item;
        const favorite = progress.is_favorite;
        const result = drafts ? (normalizeDraft(drafts[id] ?? null) === null ? undefined : 'selected')
          : progress.is_correct === true ? 'correct' : progress.is_correct === false ? 'wrong' : undefined;
        const state = result === 'correct' ? t('正确') : result === 'wrong' ? t('错误') : result === 'selected' ? t('已作答')
          : !drafts && progress.attempt_count > 0 ? t('已作答，待判定') : t('未作答');
        return <button key={id} type="button" data-reflow-row={id} title={item.section_title || undefined} aria-current={id === currentId ? 'step' : undefined}
          aria-label={`${questionNumber(item)} · ${state}${favorite ? ` · ${t('已收藏')}` : ''}`}
          className="qbank-sheet-cell" data-result={result} onClick={() => onPick(id)}>
          <span>{questionNumber(item)}</span>{favorite && <Star size={11} weight="fill" className="qbank-favorite-dot" />}
        </button>;
      })}
    </div>
    {!drafts && <>
      <p className="qbank-sheet-legend">
        <span data-tone="correct">{t('正确')}</span><span data-tone="wrong">{t('错误')}</span><span>{t('未判定')}</span>
        <span className="qbank-favorite-label"><Star weight="fill" size={12} />{t('收藏')}</span>
      </p>
      <QuestionBankConfirm destructive title={t('清空题库进度？')}
        description={t('练习记录、收藏、个人备注和模考记录都会被清空。')}
        action={t('清空并重刷')} onConfirm={onReset}>
        <button type="button" className="um-agent-button" disabled={busy}>{t('清空进度重刷')}</button>
      </QuestionBankConfirm>
    </>}
  </>;
}
