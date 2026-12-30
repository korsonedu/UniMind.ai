import { t, useLocale } from '@/i18n';
import { useContext, useEffect, useRef, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { isAxiosError } from 'axios';
import { CaretLeft, CaretRight } from '@phosphor-icons/react';
import { Link } from 'react-router-dom';
import api from '@/lib/api';
import { formatApiErrorToast } from '@/lib/apiError';
import { normalizeOptions, processMathContent } from '@/lib/utils';
import { queryKeys } from '@/lib/queryKeys';
import { TaskAnswerFiles, SubmittedFiles, type AnswerControl, type AnswerFile } from '@/components/TaskAnswerFiles';
import { AnswerAssistance } from '@/components/AnswerAssistance';
import { MarkdownContent } from '@/components/MarkdownContent';
import { useAuthStore } from '@/store/useAuthStore';
import { useExamActivityStore, isActiveExamStatus, type ExamActivityStatus } from '@/store/useExamActivityStore';
import { useLearningSession } from '@/hooks/useLearningSession';
import { learningUrl } from '@/lib/projectLearning';
import { useAgentReply } from './agentReplyContext';
import { WorkspaceActiveContext } from '@/components/WorkspaceContext';
import '@/styles/inline-practice.css';

export interface PracticeQuestion {
  id: number;
  text: string;
  q_type: string;
  options: string[] | Record<string, string>;
  kp_name?: string;
  controls?: AnswerControl[];
}

export interface PracticePayload {
  practice_id: string;
  allow_partial?: boolean;
  title: string;
  questions: PracticeQuestion[];
  learning_task_id?: string;
  assistance?: string;
  project_id?: number;
  conversation_id?: string;
  response_type?: 'objective' | 'explanation' | 'calculation' | 'reasoning' | 'case' | 'code' | 'performance';
  label_source?: string;
}

interface Draft {
  answers: Record<number, string>;
  notes: Record<number, string>;
  skipped?: Record<number, string>;
  ended?: boolean;
  continuation?: string;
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
    review?: { reviewed: boolean; reason: string; original_score: number; original_feedback: string };
    question_id?: number | null; question_text?: string; user_answer?: string; answer_files?: AnswerFile['kind'][]; misconception_label?: string;
    is_correct: boolean; label_source?: string; correct_answer: string; feedback: string; analysis: string }[];
}

interface SubmittedPractice {
  exam_id: number;
  continuation?: string;
  assistance?: string | null;
  answers: { position: number; answer: string }[];
}

function answerReady(controls: AnswerControl[], text: string, files: AnswerFile[]) {
  return (!!text.trim() || files.length > 0) && controls.every(c => !c.required || (c.available &&
    (c.kind === 'text' ? !!text.trim() : files.filter(f => f.kind === c.kind).length === c.required)));
}

export function PracticeQuizCard({ payload, onResult }: { payload: PracticePayload; onResult?: () => void }) {
  useLocale();
  const userId = useAuthStore(state => state.user?.id);
  const storageKey = `unimind:inline-practice:${userId}:${payload.practice_id}`;
  const [draft, setDraft] = useState<Draft>(() => {
    const empty: Draft = { answers: {}, notes: {}, index: 0, examId: null, submitted: false, assistance: payload.assistance || 'unknown' };
    try {
      return { ...empty, ...JSON.parse(localStorage.getItem(storageKey) || 'null') } as Draft;
    }
    catch { return empty; }
  });
  const [active, setActive] = useState(!draft.ended);
  const workspaceActive = useContext(WorkspaceActiveContext);
  const { mobileLearning, conversationId, quoteMessage } = useAgentReply();
  const submittedHere = useRef<{ examId: number; conversationId?: string } | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState('');
  const inFlight = useRef(false);
  const questions = payload.questions;
  const index = Math.max(0, Math.min(draft.index, questions.length - 1));
  const position = index + 1;
  const question = questions[index];
  const [files, setFiles] = useState<AnswerFile[]>([]);
  const [continuing, setContinuing] = useState(false);
  const [preparing, setPreparing] = useState(false);
  const ordinary = payload.allow_partial && !payload.learning_task_id;
  const answered = questions.filter(item => draft.answers[item.id]?.trim());
  const partial = ordinary && answered.length < questions.length;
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
  const locked = preparing || submitting || !!draft.examId || !!saved || recovering;

  if (saved && draft.examId !== saved.exam_id) {
    setDraft({ ...draft, examId: saved.exam_id, continuation: saved.continuation, submitted: true, assistance: saved.assistance || draft.assistance,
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
  const inlineResult = useRef<HTMLElement>(null);
  useEffect(() => {
    const node = inlineResult.current;
    if (!workspaceActive || !node || result?.status !== 'completed' || !draft.examId) return;
    const examId = draft.examId;
    const store = useExamActivityStore.getState();
    if (!store.activities.some(row => row.examId === examId)) return;
    const observer = new IntersectionObserver(([entry]) => {
      if (entry.isIntersecting) {
        store.dismiss(examId);
        observer.disconnect();
      }
    });
    observer.observe(node);
    return () => observer.disconnect();
  }, [draft.examId, result?.status, workspaceActive]);
  const resultVersion = result ? `${result.status}:${result.graded_count}:${result.total_score}` : '';
  useEffect(() => {
    if (resultVersion) onResult?.();
  }, [resultVersion, onResult]);
  useEffect(() => {
    const submitted = submittedHere.current;
    if (!submitted || submitted.examId !== draft.examId || !result || isActiveExamStatus(result.status)) return;
    const resume = () => {
      if (submittedHere.current !== submitted) return;
      submittedHere.current = null;
      if (workspaceActive && submitted.conversationId === conversationId && result?.status === 'completed'
        && result.graded_count === questions.length && result.total_questions === questions.length) {
        mobileLearning?.afterPractice(submitted.examId, payload.learning_task_id);
      }
    };
    const pause = () => { submittedHere.current = null; };
    const events = ['pointerdown', 'keydown', 'wheel', 'touchmove', 'visibilitychange'];
    events.forEach(type => document.addEventListener(type, pause, { capture: true, passive: true }));
    const timer = window.setTimeout(() => { if (!document.hidden) resume(); else pause(); }, 3000);
    return () => {
      window.clearTimeout(timer);
      events.forEach(type => document.removeEventListener(type, pause, true));
    };
  }, [result, draft.examId, workspaceActive, conversationId, mobileLearning, payload.learning_task_id, questions.length]);
  const submittedPosition = partial ? answered.findIndex(item => item.id === question?.id) + 1 : position;
  const itemResult = result?.results.find(item => item.position === submittedPosition);
  const hasAnswer = (item: PracticeQuestion) => {
    if (item.id === 0 && draft.examId && itemResult?.answer_files?.length) return true;
    return answerReady(item.controls || [], draft.answers[item.id] || '', item.id === 0 ? files : []);
  };
  const answeredCount = questions.filter(hasAnswer).length;
  const canSubmit = ordinary ? answeredCount > 0 : answeredCount === questions.length;
  const graded = itemResult?.status === 'graded';
  const gradeSource = itemResult?.label_source || result?.label_source || payload.label_source;
  const modelEvaluation = gradeSource === 'model_rubric_grade';
  const modelResult = result?.label_source === 'model_rubric_grade' || result?.label_source === 'mixed' || (!result?.label_source && modelEvaluation);

  const amend = async (change: { assistance: string } | { position: number; reason: string }) => {
    if (inFlight.current) return;
    submittedHere.current = null;
    inFlight.current = true;
    setSubmitting(true);
    setError('');
    try {
      await api.patch('/quizzes/submissions/' + payload.practice_id + '/', change);
      if ('assistance' in change) setDraft(previous => ({ ...previous, assistance: change.assistance }));
      await detail.refetch();
      onResult?.();
    } catch (failure) {
      setError(formatApiErrorToast(failure, t('保存失败，请重试。')));
    } finally { inFlight.current = false; setSubmitting(false); }
  };
  const activate = () => {
    if (!locked) window.dispatchEvent(new CustomEvent('unimind:practice-active', { detail: storageKey }));
  };
  const submit = async () => {
    if (inFlight.current || locked || !canSubmit) return;
    inFlight.current = true;
    setSubmitting(true);
    setActive(false);
    setError('');
    const submitted = { ...draft, submitted: true };
    setDraft(submitted);
    try {
      // 在请求前保留提交状态，刷新或网络重试继续使用同一编号和答案。
      try { localStorage.setItem(storageKey, JSON.stringify(submitted)); } catch { /* 继续提交。 */ }
      const fields = {
        submission_id: payload.practice_id,
        ...(payload.learning_task_id ? { learning_task_id: payload.learning_task_id } : {}),
        ...((ordinary || payload.learning_task_id) && { assistance: draft.assistance }),
      };
      const form = new FormData();
      if (files.length) {
        for (const [key, value] of Object.entries(fields)) form.append(key, value);
        form.append('answer', draft.answers[0] || '');
        for (const { kind, file } of files) form.append(kind, file);
      }
      const { data } = await api.post('/quizzes/submit-exam/', files.length ? form : {
        ...fields, answers: questions.map(item => ({ question_id: item.id, answer: draft.answers[item.id] })),
      }, files.length ? { timeout: 120000 } : undefined);
      const examId = Number(data.exam_id);
      if (!Number.isInteger(examId) || examId <= 0) throw new Error(t('未收到练习结果编号，请重试提交。'));
      if (mobileLearning && !partial) submittedHere.current = { examId, conversationId };
      setDraft(previous => ({ ...previous, examId, continuation: data.continuation }));
      setFiles([]);
      onResult?.();
      useExamActivityStore.getState().start({ examId, total: partial ? answeredCount : questions.length, href: learningUrl(`/tests/results/${examId}`, payload.project_id || null, payload.conversation_id) });
    } catch (failure) {
      setError(formatApiErrorToast(failure, t('提交失败，请重试。')));
      // 超时或 5xx 仍可能已有考试记录。按原提交编号查回结果，再开放编辑。
      await submission.refetch();
    } finally { inFlight.current = false; setSubmitting(false); }
  };

  if (!question) return null;
  if (ordinary && draft.ended && !draft.examId) return <div className="flex items-center gap-3 text-sm">
    <span>{payload.title} · {t('练习已结束')} {answeredCount}/{questions.length}</span>
    <button className="text-primary" onClick={() => { setDraft({ ...draft, ended: false }); activate(); }}>{t('继续练习')}</button>
  </div>;

  return <section data-chat-practice={!!mobileLearning || undefined} data-single-question={questions.length === 1 || undefined} className="um-inline-practice" aria-label={payload.title || t('随堂练习')}
    onPointerDownCapture={() => { submittedHere.current = null; }}
    onKeyDownCapture={() => { submittedHere.current = null; }}
    onFocusCapture={event => {
      if (!(event.target as HTMLElement).closest('[data-practice-toggle]')) activate();
    }}>
    <header className="um-inline-practice-header">
      <div><span className="um-inline-practice-caption">{payload.response_type && payload.response_type !== 'objective' ? t('开放成果') : t('随堂练习')} · {questions.length} {t('项')}</span><h3>{payload.title || t('随堂练习')}</h3></div>
      {ordinary && !locked && <button type="button" className="um-inline-practice-text-button"
        onClick={() => { setActive(false); setDraft({ ...draft, ended: true }); }}>{t('结束练习')}</button>}
      {!locked && <button type="button" data-practice-toggle className="um-inline-practice-text-button" onClick={() => {
        if (active) setActive(false); else activate();
      }}>{active ? t('暂停练习') : t('开始／继续')}</button>}
    </header>
    <div className="um-inline-practice-progress"><span>{t('答题进度')}</span><span role="status">{answeredCount}/{questions.length}</span></div>
    <div className="um-inline-practice-segments" aria-hidden="true">{questions.map(item => <span key={item.id} data-complete={hasAnswer(item)} />)}</div>
    <nav className="um-inline-practice-nav" aria-label={t('切换练习题目')}>{questions.map((item, position) => <button type="button" key={item.id}
      aria-label={t('第 {0} 题{1}', { 0: position + 1, 1: hasAnswer(item) ? t('，已答') : t('，未答') })}
      aria-current={position === index ? 'step' : undefined} data-answered={hasAnswer(item)}
      onClick={() => setDraft(previous => ({ ...previous, index: position }))}>{position + 1}</button>)}</nav>
    <article className="um-inline-practice-question">
      <p className="um-inline-practice-caption">{t('第')} {index + 1} {t('题')}{question.kp_name && ` · ${question.kp_name}`}</p>
      <MarkdownContent content={processMathContent(question.text)} />
      {ordinary && !draft.answers[question.id]?.trim() && <div className="flex gap-3 text-xs text-muted-foreground">
        {draft.skipped?.[question.id] && <span>{draft.skipped[question.id]}</span>}
        {!locked && [t('暂时不会'), t('跳过')].map(label => <button type="button" key={label} className="underline"
          onClick={() => setDraft(previous => ({ ...previous, skipped: { ...previous.skipped, [question.id]: label },
            index: Math.min(index + 1, questions.length - 1) }))}>{label}</button>)}
      </div>}
      {question.q_type === 'objective' ? <div className="um-inline-practice-options" role="group" aria-label={t('选择答案')}>
        {normalizeOptions(question.options).map((option: string, optionIndex: number) => <button type="button" key={optionIndex}
          disabled={locked} aria-pressed={draft.answers[question.id] === option}
          onClick={() => setDraft(previous => ({ ...previous, answers: { ...previous.answers, [question.id]: option } }))}>
          <span>{String.fromCharCode(65 + optionIndex)}</span><MarkdownContent content={processMathContent(option)} />
        </button>)}
      </div> : <>
        {question.controls && !draft.examId && <TaskAnswerFiles controls={question.controls} files={files}
          setFiles={setFiles} locked={locked} setBusy={setPreparing} onError={setError} />}
        {draft.examId && itemResult?.answer_files && <SubmittedFiles examId={draft.examId} kinds={itemResult.answer_files} />}
        {(!draft.examId || !itemResult?.answer_files || draft.answers[question.id]?.trim()) &&
          <textarea className="um-inline-practice-input" aria-label={t('本题答案')}
            placeholder={files.length || question.controls?.some(c => c.kind !== 'text' && c.required)
              ? t('按题目要求补充观察、操作或理由…')
              : payload.response_type === 'code' ? t('粘贴代码，并说明思路、预期行为与已知结果…') : t('写下你的解释、分析或计算过程…')}
            maxLength={payload.learning_task_id ? 20000 : undefined} spellCheck={payload.response_type !== 'code'} disabled={locked}
            value={draft.answers[question.id] || ''} onChange={event => setDraft(previous => ({ ...previous,
              answers: { ...previous.answers, [question.id]: event.target.value } }))} />}
      </>}
    </article>
    <details className="um-inline-practice-notes" key={question.id}>
      <summary>{t('本题草稿')}{draft.notes[question.id] ? t(' · 已记录') : ''}</summary>
      <textarea className="um-inline-practice-input" aria-label={t('本题草稿')} placeholder={t('仅保存在此浏览器，不参与评分。')}
        value={draft.notes[question.id] || ''} onChange={event => setDraft(previous => ({ ...previous,
          notes: { ...previous.notes, [question.id]: event.target.value } }))} />
    </details>
    {draft.examId && <section ref={inlineResult} className="um-inline-practice-result" aria-label={t('练习批改结果')} aria-live="polite">
      {!result ? <p>{detail.isError ? t('暂时无法读取结果。') : t('正在读取批改结果…')}{detail.isError && <button type="button" onClick={() => void detail.refetch()}>{t('重试')}</button>}</p>
        : <>
          {partial && <p>{t('仅批改已提交的 {0} 题', { 0: answeredCount })}</p>}
          <p className="um-inline-practice-score">{isActiveExamStatus(result.status) ? t('批改中 · {0}/{1} 题', { 0: result.graded_count, 1: result.total_questions })
            : `${result.status === 'partial' || result.status === 'failed' ? t('批改未全部完成 · ') : itemResult?.review?.reviewed && result.total_questions === 1 ? t('复核得分 · ') : modelResult ? t('AI 评分参考 · ') : t('本次得分 · ')}${result.total_score}/${result.max_score}`}</p>
          {submittedPosition === 0 ? <p>{t('本题未提交，不计入本次成绩。')}</p> : graded ? <>
            {result.total_questions > 1 && <p>{t('本题')} {itemResult.score}/{itemResult.max_score} {t('分')}</p>}
            {payload.response_type === 'code' && <p className="um-inline-practice-caption">{t('代码仅作文本审阅，未执行或验证测试结果。')}</p>}
            {itemResult.feedback && <MarkdownContent content={processMathContent(itemResult.feedback)} />}
            {(itemResult.correct_answer || itemResult.analysis) && <details key={position} onToggle={event => {
              if (event.currentTarget.open) submittedHere.current = null;
            }}><summary>{t('参考答案与解析')}</summary>
              {itemResult.correct_answer && <MarkdownContent content={processMathContent(itemResult.correct_answer)} />}
              {itemResult.analysis && itemResult.analysis !== itemResult.correct_answer && <MarkdownContent content={processMathContent(itemResult.analysis)} />}
            </details>}
            {quoteMessage && <button type="button" className="um-inline-practice-text-button"
              onClick={() => quoteMessage([question.text, t('原答'), draft.answers[question.id], itemResult.feedback]
                .filter(Boolean).map(text => '> ' + text.replaceAll('\n', '\n> ')).join('\n') + '\n\n' + t('补充理由') + '：')}>{t('补充理由')}</button>}
            {(ordinary || payload.learning_task_id) && (itemResult.review ? <details>
              <summary>{t(itemResult.review.reviewed ? '已复核' : '等待复核')}</summary>
              <p>{itemResult.review.reason}</p>
              <p>{t('原评分')} {itemResult.review.original_score}/{itemResult.max_score} · {itemResult.review.original_feedback}</p>
            </details> : <details key={'review-' + position}>
              <summary>{t('请复核批改')}</summary>
              <form onSubmit={event => {
                event.preventDefault();
                const reason = String(new FormData(event.currentTarget).get('reason')).trim();
                if (reason) void amend({ position: submittedPosition, reason });
              }}>
                <textarea className="um-inline-practice-input" required name="reason" maxLength={1000}
                  aria-label={t('复核理由')} placeholder={t('指出对原答的哪一处批改有疑问。')} />
                <button disabled={submitting} className="um-inline-practice-text-button">{t('提交复核')}</button>
              </form>
            </details>)}
          </> : <p>{itemResult?.status === 'failed' ? t('本题批改未完成，可在逐题复盘中重试。') : t('本题正在批改，请稍候。')}</p>}
          <Link className="um-inline-practice-text-button" to={learningUrl(`/tests/results/${draft.examId}`, payload.project_id || null, payload.conversation_id)}>{t('打开逐题复盘')}</Link>
        </>}
    </section>}
    {(ordinary || payload.learning_task_id) && <details>
      <summary className="text-sm text-muted-foreground">{t(draft.examId ? '核对作答方式' : '作答方式（选填）')}</summary>
      <AnswerAssistance disabled={submitting || (locked && !graded)} value={draft.assistance}
        onChange={assistance => draft.examId ? void amend({ assistance }) : setDraft(previous => ({ ...previous, assistance }))} />
    </details>}
    {error && <p className="um-inline-practice-error" role="alert">{error}</p>}
    {!draft.examId && submission.isPending && <p>{t('正在读取提交状态…')}</p>}
    {!draft.examId && submission.isError && <p role="alert">{t('暂时无法读取提交状态。')}<button type="button" onClick={() => void submission.refetch()}>{t('重试读取')}</button></p>}
    <footer className="um-inline-practice-footer">
      <div><button type="button" className="um-inline-practice-nav-button" disabled={index === 0} onClick={() => setDraft(previous => ({ ...previous, index: index - 1 }))}><CaretLeft size={14} aria-hidden="true" />{t('上一题')}</button>
        <button type="button" className="um-inline-practice-nav-button" disabled={index === questions.length - 1} onClick={() => setDraft(previous => ({ ...previous, index: index + 1 }))}>{t('下一题')}<CaretRight size={14} aria-hidden="true" /></button></div>
      {!draft.examId && <button type="button" className="um-inline-practice-submit" disabled={locked || !canSubmit}
        onClick={() => void submit()}>{submitting ? t('提交中…') : draft.submitted ? t('重试提交') : partial && answeredCount ? t('只提交已答题') : t(mobileLearning ? '提交并继续' : '提交批改')}</button>}
    </footer>
    {ordinary && partial && draft.continuation && <details onToggle={event => setContinuing(event.currentTarget.open)}>
      <summary className="um-inline-practice-text-button">{t('继续未提交的题目')}</summary>
      {continuing && <PracticeQuizCard key={draft.continuation} payload={{ ...payload, practice_id: draft.continuation,
        title: t('剩余题目'), questions: questions.filter(item => !draft.answers[item.id]?.trim()) }} onResult={onResult} />}
    </details>}
  </section>;
}
