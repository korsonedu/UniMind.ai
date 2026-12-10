import { t, useLocale } from '@/i18n';
import { useCallback, useContext, useEffect, useRef, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { isAxiosError } from 'axios';
import { CaretLeft, CaretRight } from '@phosphor-icons/react';
import { Link } from 'react-router-dom';
import api from '@/lib/api';
import { formatApiErrorToast } from '@/lib/apiError';
import { normalizeOptions, processMathContent } from '@/lib/utils';
import { queryKeys } from '@/lib/queryKeys';
import { MarkdownContent } from '@/components/MarkdownContent';
import { useAuthStore } from '@/store/useAuthStore';
import { useExamActivityStore, isActiveExamStatus, type ExamActivityStatus } from '@/store/useExamActivityStore';
import { useLearningSession } from '@/hooks/useLearningSession';
import { learningUrl } from '@/lib/projectLearning';
import { WorkspaceActiveContext } from '@/components/WorkspaceContext';
import {
  MisconceptionBugRadar, MisconceptionMirrorPanel, type MisconceptionBugSummary, type MisconceptionResolution,
} from './MisconceptionMirrorPanel';
import '@/styles/inline-practice.css';

export interface PracticeQuestion {
  id: number;
  text: string;
  q_type: string;
  options: string[] | Record<string, string>;
  kp_name?: string;
}

export interface PracticePayload {
  practice_id: string;
  title: string;
  questions: PracticeQuestion[];
  learning_task_id?: string;
  assistance?: string;
  project_id?: number;
  conversation_id?: string;
  response_type?: 'objective' | 'explanation' | 'calculation' | 'reasoning' | 'case' | 'code';
  label_source?: string;
}

interface Draft {
  answers: Record<number, string>;
  notes: Record<number, string>;
  index: number;
  examId: number | null;
  submitted: boolean;
  assistance: string;
}

export interface PracticeResult {
  status: ExamActivityStatus;
  total_score: number;
  max_score: number;
  graded_count: number;
  total_questions: number;
  correct_count: number;
  label_source?: string;
  results: { position: number; status: string; score: number; max_score: number;
    question_id?: number | null; question_text?: string; user_answer?: string; misconception_label?: string;
    is_correct: boolean; label_source?: string; correct_answer: string; feedback: string; analysis: string }[];
}

interface SubmittedPractice {
  exam_id: number;
  assistance?: string | null;
  answers: { position: number; answer: string }[];
}

type RadarBug = MisconceptionBugSummary & { cleared: boolean };
type RadarOccurrence = RadarBug & { position: number };

export function PracticeQuizCard({ payload, onResult }: { payload: PracticePayload; onResult?: () => void }) {
  useLocale();
  const userId = useAuthStore(state => state.user?.id);
  const storageKey = `unimind:inline-practice:${userId}:${payload.practice_id}`;
  const [draft, setDraft] = useState<Draft>(() => {
    const empty: Draft = { answers: {}, notes: {}, index: 0, examId: null, submitted: false, assistance: payload.learning_task_id && (!payload.assistance || payload.assistance === 'unknown') ? 'independent' : payload.assistance || 'unknown' };
    try {
      const saved = { ...empty, ...JSON.parse(localStorage.getItem(storageKey) || 'null') } as Draft;
      if (payload.learning_task_id && !saved.submitted && !saved.examId && saved.assistance === 'unknown') saved.assistance = 'independent';
      return saved;
    }
    catch { return empty; }
  });
  const [active, setActive] = useState(true);
  const workspaceActive = useContext(WorkspaceActiveContext);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState('');
  const inFlight = useRef(false);
  const questions = payload.questions;
  const index = Math.max(0, Math.min(draft.index, questions.length - 1));
  const position = index + 1;
  const question = questions[index];
  const radarScope = `${storageKey}:${draft.examId}`;
  const [radar, setRadar] = useState<{ scope: string; occurrences: RadarOccurrence[] }>({ scope: radarScope, occurrences: [] });
  const bugsById = new Map<string, RadarBug>();
  if (radar.scope === radarScope) {
    for (const occurrence of radar.occurrences) {
      if (!bugsById.has(occurrence.bug_id) || !occurrence.cleared) bugsById.set(occurrence.bug_id, occurrence);
    }
  }
  const recordDetectedBug = useCallback((bug: MisconceptionBugSummary, cleared: boolean) => {
    setRadar(previous => {
      const occurrences = previous.scope === radarScope ? previous.occurrences : [];
      const existing = occurrences.find(item => item.position === position);
      if (existing?.bug_id === bug.bug_id && existing.bug_name === bug.bug_name && existing.cleared === cleared) return previous;
      const occurrence = { ...bug, position, cleared };
      return {
        scope: radarScope,
        occurrences: existing ? occurrences.map(item => item === existing ? occurrence : item) : [...occurrences, occurrence],
      };
    });
  }, [radarScope, position]);
  const updateBugStatuses = useCallback(({ cleared_bugs }: MisconceptionResolution) => {
    const clearedIds = new Set(cleared_bugs.map(bug => bug.bug_id));
    setRadar(previous => previous.scope === radarScope ? {
      ...previous,
      occurrences: previous.occurrences.map(bug => bug.position === position || clearedIds.has(bug.bug_id)
        ? { ...bug, cleared: true }
        : bug),
    } : previous);
  }, [radarScope, position]);
  const answeredCount = questions.filter(item => draft.answers[item.id]?.trim()).length;
  const submission = useQuery<SubmittedPractice | null>({
    queryKey: queryKeys.exams.submission(userId, payload.practice_id),
    queryFn: async ({ signal }) => {
      try { return (await api.get(`/quizzes/submissions/${payload.practice_id}/`, { signal })).data; }
      catch (failure) {
        if (isAxiosError(failure) && failure.response?.status === 404) return null;
        throw failure;
      }
    },
    enabled: !!userId && !draft.examId,
    retry: 1,
    staleTime: 0,
  });
  const saved = submission.data;
  const recovering = !draft.examId && (submission.isPending || submission.isError || (draft.submitted && submission.isFetching));
  const locked = submitting || !!draft.examId || !!saved || recovering;

  if (saved && draft.examId !== saved.exam_id) {
    setDraft({ ...draft, examId: saved.exam_id, submitted: true, assistance: saved.assistance || draft.assistance,
      answers: Object.fromEntries(questions.map((item, position) => [item.id,
        saved.answers.find(answer => answer.position === position + 1)?.answer || ''])),
    });
  }

  useLearningSession({ enabled: active && workspaceActive && !locked && questions.length > 0 && questions.every(item => item.id > 0),
    kind: 'practice', questionIds: questions.map(item => item.id) });

  useEffect(() => {
    try { localStorage.setItem(storageKey, JSON.stringify(draft)); }
    catch { /* 禁用本地存储不阻止作答。 */ }
  }, [storageKey, draft]);

  useEffect(() => {
    const onActive = (event: Event) => setActive((event as CustomEvent<string>).detail === storageKey);
    window.addEventListener('unimind:practice-active', onActive);
    return () => window.removeEventListener('unimind:practice-active', onActive);
  }, [storageKey]);

  useEffect(() => {
    if (active) window.dispatchEvent(new CustomEvent('unimind:practice-active', { detail: storageKey }));
  }, [active, storageKey]);

  const detail = useQuery<PracticeResult>({
    queryKey: queryKeys.exams.detail(draft.examId || 0),
    queryFn: async () => (await api.get(`/quizzes/exams/${draft.examId}/`)).data,
    enabled: !!draft.examId,
    staleTime: 0,
    retry: 1,
    refetchInterval: query => query.state.data && isActiveExamStatus(query.state.data.status) ? 2500 : false,
  });
  const result = detail.data;
  const resultVersion = result ? `${result.status}:${result.graded_count}:${result.total_score}` : '';
  useEffect(() => {
    if (resultVersion) onResult?.();
  }, [resultVersion, onResult]);
  const itemResult = result?.results.find(item => item.position === position);
  const graded = itemResult?.status === 'graded';
  const bankQuestionId = itemResult?.question_id === undefined ? question?.id : itemResult.question_id;
  const gradeSource = itemResult?.label_source || result?.label_source || payload.label_source;
  const modelEvaluation = gradeSource === 'model_rubric_grade';
  const modelResult = result?.label_source === 'model_rubric_grade' || result?.label_source === 'mixed' || (!result?.label_source && modelEvaluation);

  const activate = () => {
    if (!locked) window.dispatchEvent(new CustomEvent('unimind:practice-active', { detail: storageKey }));
  };
  const submit = async () => {
    if (inFlight.current || locked || answeredCount !== questions.length) return;
    inFlight.current = true;
    setSubmitting(true);
    setActive(false);
    setError('');
    const submitted = { ...draft, submitted: true };
    setDraft(submitted);
    try {
      // 在请求前保留提交状态，刷新或网络重试继续使用同一编号和答案。
      try { localStorage.setItem(storageKey, JSON.stringify(submitted)); } catch { /* 继续提交。 */ }
      const { data } = await api.post('/quizzes/submit-exam/', {
        submission_id: payload.practice_id,
        ...(payload.learning_task_id ? { learning_task_id: payload.learning_task_id, assistance: draft.assistance } : {}),
        answers: questions.map(item => ({ question_id: item.id, answer: draft.answers[item.id] })),
      });
      const examId = Number(data.exam_id);
      if (!Number.isInteger(examId) || examId <= 0) throw new Error(t('未收到练习结果编号，请重试提交。'));
      setDraft(previous => ({ ...previous, examId }));
      onResult?.();
      useExamActivityStore.getState().start({ examId, total: questions.length, href: learningUrl(`/tests/results/${examId}`, payload.project_id || null, payload.conversation_id) });
    } catch (failure) {
      setError(formatApiErrorToast(failure, t('提交失败，请重试。')));
      // 超时或 5xx 仍可能已有考试记录。按原提交编号查回结果，再开放编辑。
      await submission.refetch();
    } finally { inFlight.current = false; setSubmitting(false); }
  };

  if (!question) return null;

  return <section data-single-question={questions.length === 1 || undefined} className="um-inline-practice" aria-label={payload.title || t('随堂练习')}
    onFocusCapture={event => {
      if (!(event.target as HTMLElement).closest('[data-practice-toggle]')) activate();
    }}>
    <header className="um-inline-practice-header">
      <div><span className="um-inline-practice-caption">{payload.response_type && payload.response_type !== 'objective' ? t('开放成果') : t('随堂练习')} · {questions.length} {t('项')}</span><h3>{payload.title || t('随堂练习')}</h3></div>
      {!locked && <button type="button" data-practice-toggle className="um-inline-practice-text-button" onClick={() => {
        if (active) setActive(false); else activate();
      }}>{active ? t('暂停练习') : t('开始／继续')}</button>}
    </header>
    {bugsById.size > 0 && <MisconceptionBugRadar bugs={[...bugsById.values()]} />}
    <div className="um-inline-practice-progress"><span>{t('答题进度')}</span><span role="status">{answeredCount}/{questions.length}</span></div>
    <div className="um-inline-practice-segments" aria-hidden="true">{questions.map(item => <span key={item.id} data-complete={!!draft.answers[item.id]?.trim()} />)}</div>
    <nav className="um-inline-practice-nav" aria-label={t('切换练习题目')}>{questions.map((item, position) => <button type="button" key={item.id}
      aria-label={t('第 {0} 题{1}', { 0: position + 1, 1: draft.answers[item.id]?.trim() ? t('，已答') : t('，未答') })}
      aria-current={position === index ? 'step' : undefined} data-answered={!!draft.answers[item.id]?.trim()}
      onClick={() => setDraft(previous => ({ ...previous, index: position }))}>{position + 1}</button>)}</nav>
    <article className="um-inline-practice-question">
      <p className="um-inline-practice-caption">{t('第')} {index + 1} {t('题')}{question.kp_name && ` · ${question.kp_name}`}</p>
      <MarkdownContent content={processMathContent(question.text)} />
      {question.q_type === 'objective' ? <div className="um-inline-practice-options" role="group" aria-label={t('选择答案')}>
        {normalizeOptions(question.options).map((option: string, optionIndex: number) => <button type="button" key={optionIndex}
          disabled={locked} aria-pressed={draft.answers[question.id] === option}
          onClick={() => setDraft(previous => ({ ...previous, answers: { ...previous.answers, [question.id]: option } }))}>
          <span>{String.fromCharCode(65 + optionIndex)}</span><MarkdownContent content={processMathContent(option)} />
        </button>)}
      </div> : <textarea className="um-inline-practice-input" aria-label={t('本题答案')} placeholder={payload.response_type === 'code' ? t('粘贴代码，并说明思路、预期行为与已知结果…') : t('写下你的解释、分析或计算过程…')} maxLength={payload.learning_task_id ? 20000 : undefined} spellCheck={payload.response_type !== 'code'} disabled={locked}
        value={draft.answers[question.id] || ''} onChange={event => setDraft(previous => ({ ...previous,
          answers: { ...previous.answers, [question.id]: event.target.value } }))} />}
    </article>
    <details className="um-inline-practice-notes" key={question.id}>
      <summary>{t('本题草稿')}{draft.notes[question.id] ? t(' · 已记录') : ''}</summary>
      <textarea className="um-inline-practice-input" aria-label={t('本题草稿')} placeholder={t('仅保存在此浏览器，不参与评分。')}
        value={draft.notes[question.id] || ''} onChange={event => setDraft(previous => ({ ...previous,
          notes: { ...previous.notes, [question.id]: event.target.value } }))} />
    </details>
    {draft.examId && <section className="um-inline-practice-result" aria-label={t('练习批改结果')} aria-live="polite">
      {!result ? <p>{detail.isError ? t('暂时无法读取结果。') : t('正在读取批改结果…')}{detail.isError && <button type="button" onClick={() => void detail.refetch()}>{t('重试')}</button>}</p>
        : <>
          <p className="um-inline-practice-score">{isActiveExamStatus(result.status) ? t('批改中 · {0}/{1} 题', { 0: result.graded_count, 1: result.total_questions })
            : `${result.status === 'partial' || result.status === 'failed' ? t('批改未全部完成 · ') : modelResult ? t('AI 评分参考 · ') : t('本次得分 · ')}${result.total_score}/${result.max_score}`}</p>
          {graded ? <>
            <p>{t('本题')} {itemResult.score}/{itemResult.max_score} {t('分')}</p>
            {payload.learning_task_id && <p className="um-inline-practice-caption">{modelEvaluation ? <span title={t('模型依据任务标准评价，尚未独立复核。')}>{t('AI 评分参考')}</span> : t('按标准答案评分')}{payload.response_type === 'code' && t('代码仅作文本审阅，未执行或验证测试结果。')}</p>}
            {itemResult.is_correct === false && <MisconceptionMirrorPanel
              key={`${radarScope}:${position}`}
              examId={draft.examId}
              position={position}
              questionId={bankQuestionId && bankQuestionId > 0 ? bankQuestionId : undefined}
              projectId={payload.project_id}
              questionText={itemResult.question_text || question.text}
              userAnswer={itemResult.user_answer ?? draft.answers[question.id] ?? ''}
              correctAnswer={itemResult.correct_answer}
              analysis={itemResult.analysis}
              misconceptionLabel={itemResult.misconception_label}
              onDetected={recordDetectedBug}
              onResolved={updateBugStatuses}
            />}
            {itemResult.correct_answer && <div><span className="um-inline-practice-caption">{t('参考答案')}</span><MarkdownContent content={processMathContent(itemResult.correct_answer)} /></div>}
            {itemResult.feedback && <MarkdownContent content={processMathContent(itemResult.feedback)} />}
            {itemResult.is_correct !== false && itemResult.analysis && <div><span className="um-inline-practice-caption">{t('解析')}</span><MarkdownContent content={processMathContent(itemResult.analysis)} /></div>}
          </> : <p>{itemResult?.status === 'failed' ? t('本题批改未完成，可在逐题复盘中重试。') : t('本题正在批改，请稍候。')}</p>}
          <Link className="um-inline-practice-text-button" to={learningUrl(`/tests/results/${draft.examId}`, payload.project_id || null, payload.conversation_id)}>{t('打开逐题复盘')}</Link>
        </>}
    </section>}
    {payload.learning_task_id && <label className="um-inline-practice-assistance">{t('作答方式')}
      <select aria-label={t('本次作答帮助程度')} disabled={locked} value={draft.assistance} onChange={event => setDraft(previous => ({ ...previous, assistance: event.target.value }))}>
        {locked && draft.assistance === 'unknown' && <option value="unknown">{t('尚未说明')}</option>}<option value="independent">{t('独立作答')}</option><option value="hint">{t('获得提示')}</option><option value="guided">{t('逐步引导完成')}</option>
      </select>
    </label>}
    {error && !draft.examId && <p className="um-inline-practice-error" role="alert">{error}</p>}
    {!draft.examId && submission.isPending && <p>{t('正在读取提交状态…')}</p>}
    {!draft.examId && submission.isError && <p role="alert">{t('暂时无法读取提交状态。')}<button type="button" onClick={() => void submission.refetch()}>{t('重试读取')}</button></p>}
    <footer className="um-inline-practice-footer">
      <div><button type="button" className="um-inline-practice-nav-button" disabled={index === 0} onClick={() => setDraft(previous => ({ ...previous, index: index - 1 }))}><CaretLeft size={14} aria-hidden="true" />{t('上一题')}</button>
        <button type="button" className="um-inline-practice-nav-button" disabled={index === questions.length - 1} onClick={() => setDraft(previous => ({ ...previous, index: index + 1 }))}>{t('下一题')}<CaretRight size={14} aria-hidden="true" /></button></div>
      {!draft.examId && <button type="button" className="um-inline-practice-submit" disabled={locked || answeredCount !== questions.length}
        onClick={() => void submit()}>{submitting ? t('提交中…') : draft.submitted ? t('重试提交') : t('提交批改')}</button>}
    </footer>
  </section>;
}
