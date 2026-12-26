import '@/styles/practice.css';
import { t, useLocale } from '@/i18n';
import { formatApiErrorToast } from '@/lib/apiError';
import React, { useState, useEffect, useCallback } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { ArrowLeft, ArrowRight, Check, Spinner, CaretLeft, Target, Clock } from '@phosphor-icons/react';
import api from '@/lib/api';
import { MarkdownContent } from '@/components/MarkdownContent';
import { MorphButton } from '@/components/ui/morph-button';
import { WorkspaceToolbar } from '@/components/WorkspaceToolbar';
import { useLearningSession } from '@/hooks/useLearningSession';
import { cachePractice, getCachedPractice, offlineCacheSupported } from '@/lib/offlineData';
import { getServerOrigin } from '@/lib/serverConfig';
import { useAuthStore } from '@/store/useAuthStore';
import { useNotesSidebarAvailability } from '@/components/WorkspaceContext';
import { isNativeOffline, subscribeOffline } from '@/lib/offlineSession';
import axios from 'axios';

interface QuestionItem {
  id: number;
  text: string;
  q_type: string;
  subjective_type?: string;
  options?: string[];
  difficulty_level: string;
  kp_name: string;
  kp_code: string;
  is_review: boolean;
}

interface AnswerEntry {
  question_id: number;
  answer: string;
}

interface PracticeResult {
  question_id: number;
  is_correct: boolean;
  score: number;
  max_score: number;
  feedback: string;
  error_analysis?: {
    type: string;
    reasoning: string;
    suggested_focus: string;
  } | null;
  kp_name: string;
}

interface SubmitResponse {
  total_score: number;
  max_score: number;
  correct_rate: number;
  correct_count: number;
  total_questions: number;
  results: PracticeResult[];
  kp_breakdown: { kp_id: number; kp_name: string; correct_rate: number }[];
  summary_text: string;
}

type Phase = 'loading' | 'answering' | 'submitting' | 'results';

function processMathContent(text: string): string {
  if (!text) return '';
  return text
    .replace(/(?<!\\)\\(?!\()/g, '\\\\')
    .replace(/\\\\(?!\()/g, '\\');
}

const PracticeSession: React.FC = () => {
  const { sessionId } = useParams<{ sessionId: string }>();
  return <PracticeSessionContent key={sessionId} sessionId={sessionId} />;
};

const PracticeSessionContent: React.FC<{ sessionId?: string }> = ({ sessionId }) => {
  useLocale();
  const navigate = useNavigate();
  const userId = useAuthStore(state => state.user?.id);
  const [offline, setOffline] = useState(false);

  const [phase, setPhase] = useState<Phase>('loading');
  const [questions, setQuestions] = useState<QuestionItem[]>([]);
  const progressKey = `practice:${getServerOrigin()}:${userId}:${sessionId}:index`;
  const pendingKey = `practice:${getServerOrigin()}:${userId}:${sessionId}:pending`;
  const [savedIndex, setCurrentIdx] = useState(() => Math.max(0, Number.parseInt(localStorage.getItem(progressKey) || '', 10) || 0));
  const currentIdx = Math.min(savedIndex, Math.max(0, questions.length - 1));
  const [submissionPending, setSubmissionPending] = useState(() => localStorage.getItem(pendingKey) === '1');
  const checking = React.useRef(false);
  const [answers, setAnswers] = useState<Record<number, string>>(() => {
    if (!sessionId) return {};
    const saved = localStorage.getItem(`practice:${getServerOrigin()}:${userId}:${sessionId}:answers`);
    if (!saved) return {};
    try { return JSON.parse(saved); } catch { return {}; }
  });
  const [error, setError] = useState(sessionId ? '' : t('缺少会话 ID'));
  const [submitResult, setSubmitResult] = useState<SubmitResponse | null>(null);
  const [startTime] = useState(Date.now);
  const [isMobile, setIsMobile] = useState(() => window.matchMedia('(max-width: 767px)').matches);
  const [elapsed, setElapsed] = useState(0);
  useNotesSidebarAvailability((questions.length > 0 || !!submitResult?.results.length) && phase !== 'loading');
  useLearningSession({ enabled: phase === 'answering' && !offline && questions.length > 0,
    kind: 'practice', questionIds: questions.map(question => question.id) });
  useEffect(() => {
    if (phase === 'results') return;
    const timer = setInterval(() => setElapsed(Math.floor((Date.now() - startTime) / 1000)), 1000);
    return () => clearInterval(timer);
  }, [phase, startTime]);
  useEffect(() => {
    if (sessionId && questions.length) localStorage.setItem(progressKey, String(currentIdx));
  }, [sessionId, questions.length, currentIdx, progressKey]);

  const recordResult = useCallback((result: SubmitResponse, items: QuestionItem[]) => {
    setSubmitResult(result);
    setSubmissionPending(false);
    setPhase('results');
    setError('');
    localStorage.removeItem(pendingKey);
    localStorage.removeItem(`practice:${getServerOrigin()}:${userId}:${sessionId}:answers`);
    if (userId && sessionId && offlineCacheSupported()) void cachePractice(userId, sessionId, items, result);
  }, [pendingKey, sessionId, userId]);

  // ── Mobile detection ─────────────────────────────────
  useEffect(() => {
    const mq = window.matchMedia('(max-width: 767px)');
    const handler = (e: MediaQueryListEvent) => setIsMobile(e.matches);
    mq.addEventListener('change', handler);
    return () => mq.removeEventListener('change', handler);
  }, []);

  // ── Fetch questions ──────────────────────────────────
  useEffect(() => {
    if (!sessionId) return;
    if (!navigator.onLine && userId && offlineCacheSupported()) {
      void getCachedPractice(userId, sessionId).then(cached => {
        // The cache is already on disk; applying it after the async read is the offline path.
        if (cached) {
          setOffline(true);
          if (cached.result) { setSubmitResult(cached.result as SubmitResponse); setPhase('results'); }
          else if (Array.isArray(cached.questions) && cached.questions.length) { setQuestions(cached.questions as QuestionItem[]); setPhase('answering'); }
          else setError(t('没有找到匹配的题目'));
        } else setError(t('离线，且没有本地缓存。'));
      });
      return;
    }
    api.get(`/ai/practice/session/${sessionId}/`)
      .then((res) => {
        const questions = res.data.questions || [];
        const result = res.data.result || null;
        if (result) {
          recordResult(result, questions);
        } else if (questions.length) {
          if (userId && offlineCacheSupported()) void cachePractice(userId, sessionId, questions, null);
          setQuestions(questions);
          setPhase('answering');
        } else {
          setError(t('没有找到匹配的题目'));
        }
      })
      .catch(async (err) => {
        if (err.response) {
          setError(formatApiErrorToast(err, t('原练习已过期或当前空间无法访问。')));
          return;
        }
        const cached = userId && offlineCacheSupported() ? await getCachedPractice(userId, sessionId) : null;
        if (cached) {
          setOffline(true);
          if (cached.result) { setSubmitResult(cached.result as SubmitResponse); setPhase('results'); }
          else if (Array.isArray(cached.questions) && cached.questions.length) { setQuestions(cached.questions as QuestionItem[]); setPhase('answering'); }
          else setError(t('没有找到匹配的题目'));
          return;
        }
        setError(formatApiErrorToast(err, t('加载题目失败')));
      });
  }, [sessionId, userId, recordResult]);

  // ── Keyboard navigation ──────────────────────────────
  const handleKeyDown = useCallback((e: KeyboardEvent) => {
    if (phase !== 'answering') return;
    if (e.key === 'ArrowLeft' && currentIdx > 0) {
      setCurrentIdx(currentIdx - 1);
    }
    if (e.key === 'ArrowRight' && currentIdx < questions.length - 1) {
      setCurrentIdx(currentIdx + 1);
    }
  }, [phase, currentIdx, questions.length]);

  useEffect(() => {
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [handleKeyDown]);


  // ── Pre-grade on question change ─────────────────────
  const prevIdxRef = React.useRef(currentIdx);
  useEffect(() => {
    if (offline) return;
    const prevIdx = prevIdxRef.current;
    prevIdxRef.current = currentIdx;

    // 离开上一题时，如果已作答，发送异步预批改
    if (prevIdx !== currentIdx && questions[prevIdx]) {
      const qid = questions[prevIdx].id;
      const ans = answers[qid]?.trim();
      if (ans && sessionId) {
        api.post('/ai/practice/pre-grade/', {
          session_id: sessionId,
          question_id: qid,
          answer: ans,
        }).catch(() => {}); // 静默失败，submit 时 fallback
      }
    }
  }, [currentIdx, questions, answers, sessionId, offline]);

  // ── Persist answers to localStorage ──────────────────
  const persistAnswers = (updated: Record<number, string>) => {
    if (!sessionId) return;
    localStorage.setItem(`practice:${getServerOrigin()}:${userId}:${sessionId}:answers`, JSON.stringify(updated));
  };

  // ── Answer handlers ──────────────────────────────────
  const selectOption = (qid: number, option: string) => {
    if (offline) return;
    const updated = { ...answers, [qid]: option };
    setAnswers(updated);
    persistAnswers(updated);
  };

  const setTextAnswer = (qid: number, text: string) => {
    if (offline) return;
    const updated = { ...answers, [qid]: text };
    setAnswers(updated);
    persistAnswers(updated);
  };

  const checkSubmission = useCallback(async () => {
    if (!sessionId || !submissionPending || phase !== 'answering' || checking.current) return;
    checking.current = true;
    setError(t('正在检查提交结果…'));
    try {
      const { data } = await api.get(`/ai/practice/session/${sessionId}/`, { timeout: 10000 });
      setOffline(false);
      if (data.result) {
        recordResult(data.result, questions);
      } else {
        // Leave the idempotent submission under the learner's control.
        localStorage.removeItem(pendingKey);
        setSubmissionPending(false);
        setError(t('暂未查到提交结果，可以重试提交。'));
      }
    } catch {
      setError(t('暂时无法确认提交结果，请联网后再检查。'));
    } finally {
      checking.current = false;
    }
  }, [sessionId, submissionPending, phase, recordResult, questions, pendingKey]);
  useEffect(() => {
    if (!submissionPending || phase !== 'answering') return;
    const reconnect = () => { if (navigator.onLine && !isNativeOffline()) void checkSubmission(); };
    const resume = () => { if (document.visibilityState === 'visible') reconnect(); };
    window.addEventListener('online', reconnect);
    document.addEventListener('visibilitychange', resume);
    const unsubscribe = subscribeOffline(reconnect);
    return () => {
      window.removeEventListener('online', reconnect);
      document.removeEventListener('visibilitychange', resume);
      unsubscribe();
    };
  }, [submissionPending, phase, checkSubmission]);

  const handleSubmit = async () => {
    if (phase !== 'answering' || offline || submissionPending || !sessionId) return;
    localStorage.setItem(pendingKey, '1');
    setSubmissionPending(true);
    setError('');
    setPhase('submitting');
    const answerList: AnswerEntry[] = questions.map((q) => ({
      question_id: q.id,
      answer: answers[q.id] || '',
    }));

    try {
      const res = await api.post('/ai/practice/submit/', {
        session_id: sessionId,
        answers: answerList,
      }, { timeout: Math.max(1, questions.length) * 130000 });
      recordResult(res.data, questions);
    } catch (err: unknown) {
      const status = axios.isAxiosError(err) ? err.response?.status : undefined;
      if (status && status < 500 && status !== 409) {
        localStorage.removeItem(pendingKey);
        setSubmissionPending(false);
        setError(formatApiErrorToast(err, t('提交失败')));
      } else {
        setError(t('暂时无法确认提交结果，请联网后再检查。'));
      }
      setPhase('answering');
    }
  };

  const timeSpent = elapsed;
  const timeStr = t('{0}分{1}秒', { 0: Math.floor(timeSpent / 60), 1: timeSpent % 60 });

  // ── Touch swipe ──────────────────────────────────────
  const touchStartRef = React.useRef<{ x: number; y: number } | null>(null);
  const onTouchStart = (e: React.TouchEvent) => {
    touchStartRef.current = null;
    if (e.touches.length !== 1 || (e.target instanceof Element && e.target.closest('input, textarea, [contenteditable], a'))) return;
    const { clientX: x, clientY: y } = e.touches[0];
    if (x >= 24 && x <= window.innerWidth - 24) touchStartRef.current = { x, y };
  };
  const onTouchEnd = (e: React.TouchEvent) => {
    const start = touchStartRef.current;
    touchStartRef.current = null;
    if (!start || phase !== 'answering') return;
    const diff = start.x - e.changedTouches[0].clientX;
    if (Math.abs(diff) <= Math.abs(start.y - e.changedTouches[0].clientY) * 1.5) return;
    if (diff > 50 && currentIdx < questions.length - 1) setCurrentIdx(currentIdx + 1);
    if (diff < -50 && currentIdx > 0) setCurrentIdx(currentIdx - 1);
  };

  // ── Loading / Error ──────────────────────────────────
  if (phase === 'loading') {
    return (
      <div className="h-full min-h-0 bg-white flex items-center justify-center">
        {error ? (
          <div className="text-center">
            <p className="text-red-500 mb-4">{t(error)}</p>
            <button onClick={() => navigate('/xiaoyu')} className="text-stone-500 underline">
              {t('返回小宇对话')}</button>
          </div>
        ) : (
          <Spinner className="w-8 h-8 animate-spin text-stone-400" />
        )}
      </div>
    );
  }

  // ── Results Phase ────────────────────────────────────
  if (phase === 'results' && submitResult) {
    const { correct_rate, correct_count, total_questions, kp_breakdown, summary_text } = submitResult;
    return (
      <div className="um-xy-practice-results h-full min-h-0 bg-white flex flex-col overflow-auto">
        {isMobile && (
          <WorkspaceToolbar className="um-practice-session-toolbar">
            <span className="um-xy-practice-toolbar-title">{t('练习完成')}</span>
          </WorkspaceToolbar>
        )}
        <div className="um-xy-practice-results-inner flex-1 flex flex-col items-center justify-center px-6 py-10 max-w-md mx-auto w-full">
          {/* Hero */}
          <div className="um-xy-practice-hero-card w-full flex flex-col items-center">
            <div className="um-xy-practice-hero-emoji text-6xl mb-4">🎯</div>
            <h2 className="text-xl font-bold text-stone-800 mb-2">{t('练习完成')}</h2>
            <div className="um-xy-practice-hero-rate text-5xl font-extrabold text-stone-900 mb-1">
              {correct_rate}%
            </div>
            <p className="text-stone-500 mb-2">
              {t('得分率 · 达标题数（{0}/{1}）', { 0: correct_count, 1: total_questions })}
            </p>
            <div className="flex items-center gap-2 text-stone-400 text-sm mb-6">
              <Clock className="w-4 h-4" />
              <span>{questions.length ? t('用时 {0}', { 0: timeStr }) : t('已恢复已完成的练习')}</span>
            </div>
          </div>

          {/* KP breakdown */}
          {kp_breakdown.length > 0 && (
            <div className="um-xy-practice-card w-full bg-stone-50 rounded-xl p-4 mb-6">
              <h3 className="text-sm font-semibold text-stone-700 mb-3">{t('知识点达标情况')}</h3>
              {kp_breakdown.map((kp) => (
                <div key={kp.kp_id} className="flex items-center justify-between py-1.5 text-sm">
                  <span className="text-stone-600 truncate flex-1 mr-2">{kp.kp_name}</span>
                  <div className="flex items-center gap-2">
                    <div className="w-20 h-1.5 bg-stone-200 rounded-full overflow-hidden">
                      <div
                        className={`h-full rounded-full transition-all ${
                          kp.correct_rate >= 80 ? 'bg-emerald-500' :
                          kp.correct_rate >= 60 ? 'bg-amber-400' : 'bg-red-400'
                        }`}
                        style={{ width: `${Math.max(kp.correct_rate, 5)}%` }}
                      />
                    </div>
                    <span className="text-xs text-stone-500 w-10 text-right">{kp.correct_rate}%</span>
                  </div>
                </div>
              ))}
            </div>
          )}

          {/* Summary */}
          <p className="um-xy-practice-summary text-sm text-stone-500 text-center mb-8">{summary_text}</p>

          <div className="um-xy-practice-feedback-list mb-6 w-full space-y-4">
            {submitResult.results.map(result => <article key={result.question_id} className="um-xy-practice-card rounded-xl border border-stone-200 p-4">
              <h3 className="mb-2 text-sm font-medium text-stone-800">{result.kp_name} · {result.score}/{result.max_score} {t('分')}</h3>
              <p className="whitespace-pre-wrap text-sm leading-6 text-stone-600">{result.feedback}</p>
            </article>)}
          </div>

          {/* View analysis button */}
          <button
            onClick={() => navigate('/xiaoyu?practiceDone=1')}
            className="um-xy-practice-cta w-full py-3 bg-stone-900 text-white rounded-xl font-medium hover:bg-stone-800 transition-colors flex items-center justify-center gap-2"
          >
            <Target className="w-4 h-4" />
            {t('查看小宇分析 →')}</button>
        </div>
      </div>
    );
  }

  const submitting = phase === 'submitting';
  const current = questions[currentIdx];
  const isLast = currentIdx === questions.length - 1;

  const allAnswered = questions.every((q) => answers[q.id]?.trim()?.length > 0);

  return (
    <div className="um-xy-practice-shell h-full min-h-0 bg-white flex flex-col overflow-hidden">
      {/* Top bar */}
      {isMobile ? (
        <WorkspaceToolbar className="um-practice-session-toolbar">
          <span className="um-xy-practice-toolbar-title">
            {t('第 {0} / {1} 题', { 0: currentIdx + 1, 1: questions.length })}
          </span>
          <span className="um-xy-practice-toolbar-time">
            <Clock size={13} />
            {timeStr}
          </span>
        </WorkspaceToolbar>
      ) : (
        <div className="flex items-center justify-between px-4 py-3 border-b border-stone-100 shrink-0">
          <button
            onClick={() => navigate('/xiaoyu')}
            disabled={submitting}
            className="flex items-center gap-1 text-stone-400 hover:text-stone-600 text-sm"
          >
            <CaretLeft className="w-4 h-4" />
            <span>{t('退出')}</span>
          </button>
          <span className="text-sm font-medium text-stone-600">
            {t('第 {0} 题，共 {1} 题', { 0: currentIdx + 1, 1: questions.length })}</span>
          <div className="w-12" /> {/* spacer */}
        </div>
      )}

      {/* Progress bar */}
      <div className="um-xy-practice-progress h-1 bg-stone-100 shrink-0">
        <div
          className="h-full bg-stone-800 transition-all duration-[180ms]"
          style={{ width: `${((currentIdx + 1) / questions.length) * 100}%` }}
        />
      </div>

      {offline && <div className="mx-4 mt-3 rounded-xl bg-amber-50 px-4 py-2 text-xs leading-5 text-amber-700" role="status">{t('离线只读：可查看已缓存的题目和结果，暂不能作答或提交。')}</div>}
      {!submitting && (error || submissionPending) && <div className="mx-4 mt-3 text-sm text-muted-foreground" role="status">
        {error || t('上次提交结果待确认。')}
        {submissionPending && <button type="button" className="ml-2 min-h-11 underline" onClick={() => void checkSubmission()}>{t('检查提交结果')}</button>}
      </div>}

      {/* Question area */}
      <div
        className="um-xy-practice-scroll flex-1 overflow-y-auto px-4 py-6"
        onTouchStart={onTouchStart}
        onTouchEnd={onTouchEnd}
        onTouchCancel={() => { touchStartRef.current = null; }}
      >
        <div className="max-w-lg mx-auto">
          {/* KP tag */}
          {current.kp_name && (
            <div className="um-xy-practice-kp inline-block bg-stone-100 text-stone-500 text-xs px-2.5 py-1 rounded-full mb-4">
              {current.kp_name}
              {current.is_review && <span className="ml-1 text-amber-500">{t('· 复习')}</span>}
            </div>
          )}

          {/* Question text */}
          <div className="um-xy-practice-stem text-stone-800 text-lg leading-relaxed mb-6 prose prose-stone max-w-none">
            <MarkdownContent content={processMathContent(current.text)} />
          </div>

          {/* Answer area */}
          {current.q_type === 'objective' && current.options?.length ? (
            <div className="um-xy-practice-options space-y-3">
              {current.options.map((opt, i) => {
                const isSelected = answers[current.id] === opt;
                return (
                  <button
                    key={i}
                    type="button"
                    disabled={offline || submitting}
                    aria-pressed={isSelected}
                    onClick={() => selectOption(current.id, opt)}
                    className={`um-xy-practice-option w-full text-left px-4 py-3 rounded-xl border transition-all disabled:cursor-not-allowed disabled:opacity-70 ${
                      isSelected
                        ? 'border-stone-800 bg-stone-50 text-stone-900 font-medium'
                        : 'border-stone-200 text-stone-600 hover:border-stone-300'
                    }`}
                  >
                    <span className="um-xy-practice-letter inline-block w-6 h-6 rounded-full border-2 border-current text-center leading-5 text-xs mr-3">
                      {String.fromCharCode(65 + i)}
                    </span>
                    <span className="um-xy-practice-opt-text">{opt}</span>
                  </button>
                );
              })}
            </div>
          ) : (
            <textarea
              value={answers[current.id] || ''}
              disabled={offline || submitting}
              onChange={(e) => setTextAnswer(current.id, e.target.value)}
              placeholder={offline ? t('离线只读') : t('输入你的答案...')}
              rows={5}
              className="um-xy-practice-textarea w-full border border-stone-200 rounded-xl px-4 py-3 text-stone-800 placeholder-stone-300 focus:outline-none focus:border-stone-400 resize-none disabled:bg-stone-50 disabled:cursor-not-allowed"
            />
          )}
        </div>
      </div>

      {/* Bottom nav */}
      <div className="um-xy-practice-footer border-t border-stone-100 px-4 py-3 shrink-0">
        <div className="max-w-lg mx-auto flex items-center justify-between gap-2">
          <button
            type="button"
            onClick={() => setCurrentIdx(currentIdx - 1)}
            disabled={currentIdx === 0 || submitting}
            className="um-xy-practice-nav-btn flex items-center gap-1.5 px-3 py-2 text-sm text-stone-500 disabled:text-stone-300 disabled:cursor-not-allowed hover:text-stone-700"
          >
            <ArrowLeft className="w-4 h-4" />
            {!isMobile && t('上一题')}
          </button>

          <div className="um-xy-practice-dots flex gap-1.5 items-center">
            {questions.map((_, i) => (
              <button
                key={i}
                type="button"
                aria-label={t('第 {0} 题', { 0: i + 1 })}
                onClick={() => setCurrentIdx(i)}
                disabled={submitting}
                data-current={i === currentIdx ? 'true' : undefined}
                data-answered={answers[questions[i].id]?.trim() ? 'true' : undefined}
                className={`um-xy-practice-dot w-2 h-2 rounded-full transition-all ${
                  i === currentIdx
                    ? 'bg-stone-800 w-4'
                    : answers[questions[i].id]?.trim()
                      ? 'bg-emerald-400'
                      : 'bg-stone-200'
                }`}
              />
            ))}
          </div>

          {isLast ? (
            <MorphButton type="button" onClick={handleSubmit} disabled={offline || submissionPending || !allAnswered}
              className="um-xy-practice-submit gap-1.5 px-4 py-2 text-sm font-medium rounded-lg"
              status={submitting ? 'loading' : error && !submissionPending ? 'error' : 'idle'}
              idleLabel={<><Check className="w-4 h-4" aria-hidden="true" />{t('提交')}</>}
              loadingLabel={t('正在批改…')} errorLabel={t('重试提交')} />
          ) : (
            <button
              type="button"
              onClick={() => setCurrentIdx(currentIdx + 1)}
              className="um-xy-practice-nav-btn flex items-center gap-1.5 px-3 py-2 text-sm text-stone-500 hover:text-stone-700"
            >
              {!isMobile && t('下一题')}
              <ArrowRight className="w-4 h-4" />
            </button>
          )}
        </div>
      </div>
    </div>
  );
};

export default PracticeSession;
