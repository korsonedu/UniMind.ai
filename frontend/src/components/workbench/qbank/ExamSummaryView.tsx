import { ArrowRight, Clock } from '@phosphor-icons/react';
import { t } from '@/i18n';
import type { ProjectQuestionExamDetail, ProjectQuestionItemDetail } from '@/types/workbench';
import { accuracyPercent, formatExamDuration, questionNumber } from './questionBankPractice';

export function ExamSummaryView({ exam, recentExams, items, onReview, onSelect, onRestart, canStart, busy }: {
  exam?: ProjectQuestionExamDetail;
  recentExams: ProjectQuestionExamDetail[];
  items: ProjectQuestionItemDetail[];
  onReview: (id: string) => void;
  onSelect: (exam: ProjectQuestionExamDetail) => void;
  onRestart: (startedAt: number) => void;
  canStart: boolean;
  busy: boolean;
}) {
  const byId = new Map(items.map(item => [item.id, item]));
  const graded = new Set(exam?.results.map(row => row.item_id));
  return <section className="qbank-exam-summary">
    <header className="qbank-dialog-heading">
      <h2>{t(exam ? '模考成绩单' : '套卷模考')}</h2>
      <button type="button" className="um-agent-button um-agent-button-primary" disabled={!canStart || busy} onClick={() => onRestart(performance.now())}>
        {t(exam ? '再考一套' : '开始模考')}
      </button>
    </header>
    {exam ? <>
      <div className="qbank-score">
        {!!exam.platform_calls && <span>{t('已用平台额度 {0} 次', { 0: exam.platform_calls })}</span>}
        <span>{t('总分')}</span><strong>{exam.score} <small>/ {exam.max_score}</small></strong>
      </div>
      <dl className="qbank-stats">
        <div><dt>{t('正确率')}</dt><dd>{accuracyPercent(exam.correct_count, exam.total_count)}%</dd></div>
        <div><dt>{t('已作答 / 总题数')}</dt><dd>{exam.answered_count} / {exam.total_count}</dd></div>
        <div><dt>{t('用时')}</dt><dd>{formatExamDuration(exam.duration_seconds)}</dd></div>
      </dl>
      <section className="qbank-exam-breakdown">
        <h3>{t('逐题回看')}</h3>
        {exam.results.map(row => {
          const item = byId.get(row.item_id);
          const tone = row.is_correct === true ? 'correct' : row.is_correct === false ? 'wrong' : undefined;
          return <button key={row.item_id} type="button" disabled={!item} onClick={() => onReview(row.item_id)}>
            <span>{item ? questionNumber(item) : t('题目已删除')}</span>
            <span className="qbank-badge" data-tone={tone}>{row.score === null ? t('未判定') : `${row.score} / ${row.max_score}`}</span>
            {item && <ArrowRight size={16} />}
          </button>;
        })}
        {items.filter(item => !graded.has(item.id)).map(item => <button key={item.id} type="button" onClick={() => onReview(item.id)}>
          <span>{questionNumber(item)}</span><span className="qbank-badge">{t('本场无作答记录')}</span><ArrowRight size={16} />
        </button>)}
      </section>
    </> : <p className="um-wb-muted">{t('模考按套卷计时，交卷后查看得分和逐题解析。')}</p>}
    <section className="qbank-exam-breakdown">
      <h3>{t('最近模考')}</h3>
      {recentExams.map(row => <button key={row.id} type="button" aria-current={row.id === exam?.id || undefined} onClick={() => onSelect(row)}>
        <Clock size={16} /><time dateTime={row.created_at}>{new Date(row.created_at).toLocaleString()}</time>
        <span>{row.score} / {row.max_score}</span><ArrowRight size={16} />
      </button>)}
      {!recentExams.length && <p className="um-wb-muted">{t('暂无模考记录')}</p>}
    </section>
  </section>;
}
