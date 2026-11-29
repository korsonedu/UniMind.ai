import { useState } from 'react';
import * as Dialog from '@radix-ui/react-dialog';
import { MagnifyingGlassPlus, X } from '@phosphor-icons/react';
import { MarkdownContent } from '@/components/MarkdownContent';
import { t } from '@/i18n';
import type { ProjectQuestionItemDetail, QuestionAnswerValue } from '@/types/workbench';
import { useWorkbenchBlob } from '../useWorkbenchBlob';
import { formatQuestionAnswer, questionNumber, questionTypes } from './questionBankPractice';

function QuestionFigure({ path, caption }: { path: string; caption: string }) {
  const { url, retry } = useWorkbenchBlob(path);
  if (url === null) return <button type="button" className="um-agent-button" onClick={retry}>{t('题图加载失败，重试')}</button>;
  if (!url) return <p className="um-wb-muted" role="status">{t('正在打开题图…')}</p>;
  return <figure className="qbank-figure">
    <Dialog.Root>
      <Dialog.Trigger asChild>
        <button type="button" className="qbank-figure-trigger" aria-label={t('放大题图')}>
          <img src={url} alt={caption || t('题目配图')} /><MagnifyingGlassPlus size={20} />
        </button>
      </Dialog.Trigger>
      <Dialog.Portal>
        <Dialog.Overlay className="qbank-overlay qbank-nested-overlay" />
        <Dialog.Content className="um-native-agent qbank-lightbox" aria-describedby={undefined}>
          <Dialog.Title className="sr-only">{caption || t('题目配图')}</Dialog.Title>
          <Dialog.Close asChild><button type="button" className="um-agent-icon-button" aria-label={t('关闭题图')}><X size={22} /></button></Dialog.Close>
          <img src={url} alt={caption || t('题目配图')} />
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
    {caption && <figcaption>{caption}</figcaption>}
  </figure>;
}

export function QuestionCard({ item, children }: { item: ProjectQuestionItemDetail; children: React.ReactNode }) {
  const [materialOpen, setMaterialOpen] = useState(true);
  return <article className="qbank-question">
    <header className="qbank-question-heading">
      <h2>{[item.section_title, questionNumber(item)].filter(Boolean).join(' · ')}</h2>
      <span className="qbank-badge">{t(questionTypes[item.question_type])}</span>
      {item.is_edited ? <span className="qbank-badge">{t('已校订')}</span>
        : item.confidence < 0.75 && <span className="qbank-badge" data-tone="warning">{t('建议核对原卷')}</span>}
    </header>
    {item.material_stem && <details className="qbank-material" open={materialOpen} onToggle={event => setMaterialOpen(event.currentTarget.open)}>
      <summary>{t('题目材料')}</summary>
      <MarkdownContent className="qbank-markdown" content={item.material_stem} />
    </details>}
    <MarkdownContent className="qbank-markdown qbank-stem" content={item.prompt} />
    {item.figure_url && <QuestionFigure path={item.figure_url} caption={item.figure_caption} />}
    {children}
  </article>;
}

export function QuestionExplanation({ item, answer, official, feedback, score, maxScore, correct, verdict }: {
  item: ProjectQuestionItemDetail;
  answer: QuestionAnswerValue;
  official: QuestionAnswerValue;
  feedback?: string;
  score?: number | null;
  maxScore?: number;
  correct?: boolean | null;
  verdict?: string;
}) {
  const myAnswer = formatQuestionAnswer(answer, item.question_type);
  const standard = formatQuestionAnswer(official, item.question_type);
  return <section className="qbank-explanation" aria-label={t('答案与解析')}>
    {(verdict || correct != null) && <strong className="qbank-badge" data-tone={correct === true ? 'correct' : correct === false ? 'wrong' : undefined}>
      {verdict || (correct ? t('答对了') : t('答错了'))}
      {score != null && (maxScore === undefined ? ` · ${t('{0} 分', { 0: score })}` : ` · ${score} / ${maxScore}`)}
    </strong>}
    {myAnswer && <div><h3>{t('你的答案')}</h3><MarkdownContent className="qbank-markdown" content={myAnswer} /></div>}
    {standard && <div><h3>{t('标准答案')}</h3><MarkdownContent className="qbank-markdown" content={standard} /></div>}
    {!item.has_official_answer && <p className="um-wb-muted">{t('原卷未附标准答案')}</p>}
    {feedback && <div><h3>{t('批改反馈')}</h3><MarkdownContent className="qbank-markdown" content={feedback} /></div>}
    {item.explanation && <div><h3>{t('题目解析')}</h3><MarkdownContent className="qbank-markdown" content={item.explanation} /></div>}
    {item.rubric.length > 0 && <div><h3>{t('评分要点')}</h3><ul className="qbank-rubric">{item.rubric.map((point, index) =>
      <li key={index}><MarkdownContent className="qbank-markdown" content={point.criterion} /></li>)}</ul></div>}
  </section>;
}
