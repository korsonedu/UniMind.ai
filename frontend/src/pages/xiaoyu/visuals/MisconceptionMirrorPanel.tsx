import { useEffect, useId, useRef, useState } from 'react';
import { useMutation, useQuery, useQueryClient, type QueryFilters } from '@tanstack/react-query';
import { isAxiosError } from 'axios';
import { MarkdownContent } from '@/components/MarkdownContent';
import { t, useLocale } from '@/i18n';
import api, { backgroundRequest } from '@/lib/api';
import { processMathContent } from '@/lib/utils';
import { useAuthStore } from '@/store/useAuthStore';
import '@/styles/misconception-mirror.css';

export interface MisconceptionBugSummary {
  bug_id: string;
  bug_name: string;
}

export interface MisconceptionResolution {
  active_bugs: MisconceptionBugSummary[];
  cleared_bugs: MisconceptionBugSummary[];
  note_saved: boolean;
  anti_pitfall_rule?: string;
}

interface RematchOption {
  key: string;
  text: string;
  is_correct: boolean;
  feedback: string;
}

interface Diagnosis extends MisconceptionBugSummary {
  challenge_id: number;
  mind_read: string;
  old_mental_model: string;
  correct_boundary: string;
  anti_pitfall_rule: string;
  cleared: boolean;
  note_saved: boolean;
  rematch: { question: string; options: RematchOption[] };
}

interface Props {
  questionId?: number;
  examId: number;
  position: number;
  projectId?: number;
  questionText: string;
  userAnswer: string;
  correctAnswer: string;
  analysis: string;
  misconceptionLabel?: string;
  compact?: boolean;
  onDetected?: (bug: MisconceptionBugSummary, cleared: boolean) => void;
  onResolved?: (result: MisconceptionResolution) => void;
}

export function MisconceptionBugRadar({ bugs }: { bugs: (MisconceptionBugSummary & { cleared: boolean })[] }) {
  useLocale();
  if (!bugs.length) return null;

  return (
    <div className="um-misconception-radar" role="status">
      <span className="um-misconception-radar-title"><span aria-hidden="true">🧬 </span>{t('思维 Bug 雷达')}</span>
      <ul className="um-misconception-bugs">
        {bugs.map(({ bug_id, bug_name, cleared }) => (
          <li className="um-misconception-chip" data-cleared={cleared} key={bug_id}>
            <span aria-hidden="true">{cleared ? '✓ ' : '🔴 '}</span>
            {cleared ? t('已清除') : t('捕获 Bug')} <span className="um-misconception-bug-name">{bug_name}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

export function MisconceptionMirrorPanel({
  questionId, examId, position, projectId, questionText, userAnswer, correctAnswer,
  analysis, misconceptionLabel, compact, onDetected, onResolved,
}: Props) {
  const locale = useLocale();
  const userId = useAuthStore(state => state.user?.id);
  const queryClient = useQueryClient();
  const [rematchOpen, setRematchOpen] = useState(false);
  const [choice, setChoice] = useState<RematchOption>();
  const headingId = useId();
  const rematchHeadingId = useId();
  const rematchHeading = useRef<HTMLHeadingElement>(null);

  const diagnosisKey = ['practice-misconception-mirror', userId, examId, position, locale] as const;
  const diagnosisQuery = useQuery({
    queryKey: diagnosisKey,
    queryFn: async ({ signal }) => (await api.post<Diagnosis>('/quizzes/misconceptions/diagnose/', {
      question_id: questionId,
      exam_id: examId,
      position,
      project_id: projectId,
      question_text: questionText,
      user_answer: userAnswer,
      correct_answer: correctAnswer,
    }, { ...backgroundRequest, signal })).data,
    enabled: !!userId,
    staleTime: 30_000,
    retry: false,
    refetchOnWindowFocus: false,
  });
  const diagnosis = diagnosisQuery.data;
  const errorBug = isAxiosError<Partial<MisconceptionBugSummary>>(diagnosisQuery.error)
    ? diagnosisQuery.error.response?.data : undefined;
  const bugId = diagnosis?.bug_id ?? errorBug?.bug_id;
  const bugName = diagnosis?.bug_name ?? errorBug?.bug_name ?? misconceptionLabel;
  const cleared = diagnosis?.cleared === true;

  useEffect(() => {
    if (bugId && bugName) onDetected?.({ bug_id: bugId, bug_name: bugName }, cleared);
  }, [bugId, bugName, cleared, onDetected]);

  useEffect(() => {
    if (rematchOpen) rematchHeading.current?.focus();
  }, [rematchOpen]);

  const resolve = useMutation({
    mutationFn: async ({ attempt, optionKey }: { attempt: Diagnosis; optionKey: string }) => (
      await api.post<MisconceptionResolution>('/quizzes/misconceptions/resolve/', {
        bug_id: attempt.bug_id,
        bug_name: attempt.bug_name,
        challenge_id: attempt.challenge_id,
        option_key: optionKey,
        question_id: questionId,
        exam_id: examId,
        position,
        anti_pitfall_rule: attempt.anti_pitfall_rule,
        save_note: true,
      }, backgroundRequest)
    ).data,
    onSuccess: async (result, { attempt }) => {
      const markCleared = (previous?: Diagnosis) => previous && {
        ...previous,
        cleared: true,
        note_saved: result.note_saved,
        anti_pitfall_rule: (result.note_saved && result.anti_pitfall_rule) || previous.anti_pitfall_rule,
      };
      if (result.cleared_bugs.some(bug => bug.bug_id === attempt.bug_id)) {
        const sameBug: QueryFilters = {
          queryKey: ['practice-misconception-mirror', userId],
          predicate: query => (query.state.data as Diagnosis | undefined)?.bug_id === attempt.bug_id,
        };
        await queryClient.cancelQueries(sameBug);
        queryClient.setQueriesData<Diagnosis>(sameBug, markCleared);
      } else {
        const currentQuestion = { queryKey: diagnosisKey, exact: true };
        await queryClient.cancelQueries(currentQuestion);
        queryClient.setQueryData<Diagnosis>(diagnosisKey, markCleared);
      }
      onResolved?.(result);
    },
  });

  function chooseOption(option: RematchOption) {
    if (!diagnosis || cleared || resolve.isPending) return;
    setChoice(option);
    if (option.is_correct) resolve.mutate({ attempt: diagnosis, optionKey: option.key });
  }

  return (
    <section className="um-misconception-mirror" aria-labelledby={headingId}>
      <header className="um-misconception-heading">
        <h4 id={headingId}><span aria-hidden="true">🔮 </span>{t('小宇读心诊断')}</h4>
        {bugName && <span className="um-misconception-chip" data-cleared={cleared}>{t('Bug · {0}', { 0: bugName })}</span>}
      </header>
      {!diagnosis && compact && (analysis || correctAnswer) && (
        <div className="um-misconception-status">
          <strong>{t('关键解析')}</strong>
          <MarkdownContent content={processMathContent(analysis || correctAnswer)} />
        </div>
      )}
      {!diagnosis && (diagnosisQuery.isError ? (
        <div className="um-misconception-status" role="alert">
          <span>{t('暂时无法生成读心诊断。')}</span>
          <button type="button" className="um-misconception-link" onClick={() => void diagnosisQuery.refetch()}>{t('重试')}</button>
        </div>
      ) : <p className="um-misconception-status" role="status">{t('正在分析你的解题思路…')}</p>)}
      {diagnosis && (
        <>
          <blockquote className="um-misconception-quote">{diagnosis.mind_read}</blockquote>
          <div className="um-misconception-diff">
            <div data-model="old">
              <h5><span aria-hidden="true">✕ </span>{t('你刚才脑子里的隐形公式')}</h5>
              <MarkdownContent content={processMathContent(diagnosis.old_mental_model)} />
            </div>
            <div data-model="correct">
              <h5><span aria-hidden="true">✓ </span>{t('真正的底层分界线')}</h5>
              <MarkdownContent content={processMathContent(diagnosis.correct_boundary)} />
            </div>
          </div>
          {!rematchOpen && !cleared && (
            <button type="button" className="um-misconception-start" onClick={() => setRematchOpen(true)}>
              <span aria-hidden="true">⚡ </span>{compact ? t('10 秒换壳再战') : t('懂了，10 秒换壳再考我一次')}<span aria-hidden="true"> →</span>
            </button>
          )}
        </>
      )}
      {analysis && (!compact || diagnosis) && (
        <details className="um-misconception-analysis">
          <summary>{t('查看传统详细解析')} <span aria-hidden="true">▾</span></summary>
          <MarkdownContent className="um-misconception-analysis-text" content={processMathContent(analysis)} />
        </details>
      )}
      {diagnosis && rematchOpen && (
        <section className="um-misconception-rematch" aria-labelledby={rematchHeadingId}>
          <h5 id={rematchHeadingId} ref={rematchHeading} tabIndex={-1}>
            <span aria-hidden="true">⚡ </span>{t('10 秒换壳再战')}
          </h5>
          <MarkdownContent className="um-misconception-rematch-question" content={processMathContent(diagnosis.rematch.question)} />
          <div className="um-misconception-options" role="group" aria-label={t('选择答案')}>
            {diagnosis.rematch.options.map(option => {
              const chosen = choice?.key === option.key;
              const result = chosen ? option.is_correct ? 'correct' : 'wrong' : undefined;
              return (
                <button type="button" className="um-misconception-option" key={option.key} disabled={cleared || resolve.isPending}
                  aria-pressed={chosen} data-result={result} onClick={() => chooseOption(option)}>
                  <span className="um-misconception-option-key">{option.key}</span><span>{option.text}</span>
                </button>
              );
            })}
          </div>
          {choice && !choice.is_correct && (
            <p className="um-misconception-hint" role="status"><strong>{t('小宇拉你一把')}</strong> {choice.feedback}</p>
          )}
          {resolve.isPending && <p className="um-misconception-status" role="status">{t('正在记录本次通关…')}</p>}
          {!cleared && choice?.is_correct && resolve.isError && (
            <div className="um-misconception-status" role="alert">
              <span>{t('暂时无法清除这个 Bug。')}</span>
              <button type="button" className="um-misconception-link" onClick={() => chooseOption(choice)}>{t('重试')}</button>
            </div>
          )}
        </section>
      )}
      {diagnosis && cleared && (
        <div className="um-misconception-victory" role="status">
          <h5><span aria-hidden="true">🏆 </span>{t('扳回一城！思维 Bug「{0}」已清除', { 0: diagnosis.bug_name })}</h5>
          {choice?.is_correct && <p>{choice.feedback}</p>}
          <div className="um-misconception-rule">
            <strong>{t('防坑口诀')}</strong>
            {diagnosis.note_saved && <span className="um-misconception-note"><span aria-hidden="true">✓ </span>{t('已保存到你的个人笔记')}</span>}
            <p>{diagnosis.anti_pitfall_rule}</p>
          </div>
        </div>
      )}
    </section>
  );
}
