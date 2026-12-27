import { getLLMConfig, hasInstanceLocalCodex } from '@/lib/llmConfig';
import { spaceStorageKey } from '@/lib/activeWorkspace';
import { getServerOrigin } from '@/lib/serverConfig';
import { useAuthStore } from '@/store/useAuthStore';
import { MobileDismissHandle } from '@/components/MobileDismissHandle';
import { DeferredDelete } from '@/components/ui/deferred-delete';
import { useDeferredDelete } from '@/components/ui/use-deferred-delete';
import { useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore, type KeyboardEvent } from 'react';
import * as Dialog from '@radix-ui/react-dialog';
import { ArrowLeft, ArrowRight, ChatCircleText, Exam, FileText, NotePencil, Star } from '@phosphor-icons/react';
import { toast } from 'sonner';
import { AlertDialog, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle, AlertDialogTrigger } from '@/components/ui/alert-dialog';
import { MorphButton, type MorphButtonStatus } from '@/components/ui/morph-button';
import { SegmentedControl } from '@/components/ui/segmented-control';
import { Disclosure } from '@/components/ui/collapse';
import { t } from '@/i18n';
import { normalizeApiError } from '@/lib/apiError';
import { isQuestionBankProcessing, useWorkbenchQuestionBank } from '@/lib/workbenchQuestionBankApi';
import type {
  ProjectQuestionExamDetail, ProjectQuestionItemDetail, ProjectQuestionType, QuestionAnswerValue, SourceAnchor,
} from '@/types/workbench';
import { AnswerSheetPanel } from './AnswerSheetPanel';
import { ExamSummaryView } from './ExamSummaryView';
import { QuestionAnswerInput } from './QuestionAnswerInput';
import { QuestionBankExport, QuestionBankProgress } from './QuestionBankControls';
import { QuestionBankConfirm } from './QuestionBankDialog';
import { QuestionCard, QuestionExplanation } from './QuestionCard';
import { QuestionEditorDialog } from './QuestionEditorDialog';
import {
  answerTokens, buildXiaoYuQuestionPrompt, examAnswers, filterQuestions, formatExamDuration,
  questionOptions, questionProgressStats, questionTypes, type QuestionDrafts, type QuestionFilter, type QuestionMode,
} from './questionBankPractice';
import './questionBank.css';

const modes = { practice: '刷题模式', memorize: '背题模式', exam: '模考模式' } satisfies Record<QuestionMode, string>;
const filters = { all: '全部', unanswered: '未做', wrong: '错题', favorite: '收藏' } satisfies Record<QuestionFilter, string>;
const mobileQuery = '(max-width: 767px)';

function subscribeToViewport(onChange: () => void) {
  const query = window.matchMedia(mobileQuery);
  query.addEventListener('change', onChange);
  return () => query.removeEventListener('change', onChange);
}
const isMobile = () => window.matchMedia(mobileQuery).matches;

type ExamClock = { elapsed: number; startedAt: number | null };
function elapsedMilliseconds(clock: ExamClock, now: number) {
  return clock.elapsed + (clock.startedAt === null ? 0 : Math.max(0, now - clock.startedAt));
}

function ExamTimer({ clock }: { clock: ExamClock }) {
  const [now, setNow] = useState(0);
  useEffect(() => {
    if (clock.startedAt === null) return;
    const id = window.setInterval(() => setNow(performance.now()), 250);
    return () => window.clearInterval(id);
  }, [clock.startedAt]);
  return <time aria-label={t('模考用时')}>{formatExamDuration(Math.floor(elapsedMilliseconds(clock, now) / 1000))}</time>;
}

function QuestionNote({ note, busy, onSave }: { note: string; busy: boolean; onSave: (note: string) => Promise<boolean> }) {
  const [draft, setDraft] = useState<string>();
  const [status, setStatus] = useState<MorphButtonStatus>('idle');
  const value = draft ?? note;
  useEffect(() => {
    if (status !== 'success') return;
    const timer = window.setTimeout(() => setStatus('idle'), 1300);
    return () => window.clearTimeout(timer);
  }, [status]);
  return <Disclosure className="qbank-material qbank-note" label={t('个人备注')}>
    <form className="qbank-form" onSubmit={async event => {
      event.preventDefault();
      if (busy || value === note) return;
      setStatus('loading');
      const saved = await onSave(value);
      if (saved) setDraft(undefined);
      setStatus(saved ? 'success' : 'error');
    }}>
      <textarea className="um-wb-studio-input" rows={3} aria-label={t('个人备注')} value={value}
        disabled={busy} onChange={event => { setDraft(event.target.value); setStatus('idle'); }} />
      <MorphButton type="submit" variant="outline" status={status} disabled={busy || value === note}
        idleLabel={t('保存备注')} loadingLabel={t('保存中…')} successLabel={t('已保存')} errorLabel={t('重试保存')} />
    </form>
  </Disclosure>;
}

export function QuestionBankModal({ projectId, bankId, title, onClose, onSelectSource, onAskXiaoYu }: {
  projectId: number;
  bankId: string;
  title: string;
  onClose: (restoreFocus?: boolean) => void;
  onSelectSource: (anchor: SourceAnchor) => void;
  onAskXiaoYu: (prompt: string) => void;
}) {
  const deletion = useDeferredDelete(`${projectId}:${bankId}`);
  const draftKey = spaceStorageKey(['exam', getServerOrigin(), useAuthStore.getState().user?.id, projectId, bankId].join(':'));
  type Paper = { id: string; items: ProjectQuestionItemDetail[] };
  const [resume] = useState(() => {
    try {
      const saved = JSON.parse(localStorage.getItem(draftKey) || 'null');
      if (saved?.paperId) {
        return saved as { paperId: string; answers: QuestionDrafts; elapsed: number; currentId?: string };
      }
    } catch { /* Storage may be unavailable. */ }
  });
  const bankQuery = useWorkbenchQuestionBank(projectId, bankId, resume?.paperId);
  const { data: bank } = bankQuery.detail;
  const [newPaper, setPaper] = useState<Paper | null>();
  const restored = bankQuery.resumeExam.data;
  const restoring = !!resume && !restored;
  const [mode, setMode] = useState<QuestionMode>(resume ? 'exam' : 'practice');
  const [filter, setFilter] = useState<QuestionFilter>('all');
  const [type, setType] = useState<ProjectQuestionType | ''>('');
  const [currentId, setCurrentId] = useState<string | undefined>(resume?.currentId);
  const [jump, setJump] = useState<{ id: string }>();
  const [favoriteFeedback, setFavoriteFeedback] = useState<{ id: string; active: boolean }>();
  const [practiceDraft, setPracticeDraft] = useState<{ id: string; answer: QuestionAnswerValue }>();
  const [redoId, setRedoId] = useState<string>();
  const [redoWrong, setRedoWrong] = useState(false);
  const [autoNext, setAutoNext] = useState(false);
  const autoAdvance = useRef<number>(undefined);
  const mobile = useSyncExternalStore(subscribeToViewport, isMobile);
  const [sheetOpen, setSheetOpen] = useState(() => !isMobile());
  const [editorId, setEditorId] = useState<string>();
  const [editorError, setEditorError] = useState<string>();
  const [examClock, setClock] = useState<ExamClock | undefined>(resume && { elapsed: resume.elapsed, startedAt: null });
  const [examDrafts, setExamDrafts] = useState<QuestionDrafts>(resume?.answers ?? {});
  const [selectedExam, setExam] = useState<ProjectQuestionExamDetail>();
  const [confirmExam, setConfirmExam] = useState(false);
  const [review, setReview] = useState(false);
  const [leaveExam, setLeaveExam] = useState<QuestionMode>();
  const scroll = useRef<HTMLDivElement>(null);
  const sheetToggle = useRef<HTMLButtonElement>(null);

  const paper = newPaper === undefined ? restored?.paper : newPaper;
  const clock = paper ? examClock : undefined;
  const exam = selectedExam ?? (newPaper === undefined ? restored?.attempt : undefined);
  useEffect(() => {
    if (restored && !restored.paper && newPaper === undefined) {
      try { localStorage.removeItem(draftKey); } catch { /* Storage unavailable. */ }
    }
  }, [restored, newPaper, draftKey]);

  const examActive = mode === 'exam' && !!clock;
  const examSummary = mode === 'exam' && !examActive && !review;
  const examReview = mode === 'exam' && review;
  const items = examActive ? paper?.items ?? [] : (examReview ? exam?.items : undefined) ?? bank?.items ?? [];
  const estimated = confirmExam && getLLMConfig().mode === 'platform' && !hasInstanceLocalCodex()
    ? examAnswers(items, examDrafts).filter(answer => items.some(row => row.id === answer.item_id &&
      row.question_type === 'subjective' && (row.has_official_answer || row.rubric.length))).length : 0;

  useEffect(() => {
    if (!paper || !clock) return;
    const save = () => {
      try {
        localStorage.setItem(draftKey, JSON.stringify({ paperId: paper.id, answers: examDrafts, currentId,
          elapsed: elapsedMilliseconds(clock, performance.now()) }));
      } catch { /* Continue the exam in memory. */ }
    };
    save();
    window.addEventListener('pagehide', save);
    return () => window.removeEventListener('pagehide', save);
  }, [draftKey, paper, clock, currentId, examDrafts]);

  function clearDraft() {
    setPaper(null);
    try { localStorage.removeItem(draftKey); } catch { /* Unavailable storage. */ }
  }

  const viewItems = mode === 'exam' ? items : filterQuestions(items, filter, type);
  const item = items.find(row => row.id === currentId) ?? viewItems[0];
  const editorItem = items.find(row => row.id === editorId);
  const index = viewItems.indexOf(item);
  const orderById = new Map(items.map((row, position) => [row.id, position]));
  const nextIndex = index < 0 && item
    ? viewItems.findIndex(row => orderById.get(row.id)! > orderById.get(item.id)!)
    : index + 1;
  const prior = nextIndex < 0 ? viewItems.at(-1) : viewItems[index < 0 ? nextIndex - 1 : index - 1];
  const next = viewItems[nextIndex];
  const stats = questionProgressStats(items);
  const types = [...new Set(items.map(row => row.question_type))];
  const processing = bank && isQuestionBankProcessing(bank);
  const busy = bankQuery.answer.isPending || bankQuery.edit.isPending || bankQuery.remove.isPending ||
    bankQuery.startExam.isPending || bankQuery.submitExam.isPending || bankQuery.reset.isPending || !!deletion.pending;
  const willGrade = item && (item.has_official_answer || item.rubric.length > 0);
  const saved = item && item.progress.attempt_count > 0 && redoId !== item.id;
  const answered = mode === 'practice' && saved;
  const result = examReview ? exam?.results.find(row => row.item_id === item?.id) : undefined;
  const draft = item && practiceDraft?.id === item.id ? practiceDraft.answer : null;
  const official = examReview ? (result ? result.correct_answer : item?.correct_answer) ?? null : item?.correct_answer ?? null;
  const value = !item ? null : examReview ? result?.answer ?? null
    : examActive ? examDrafts[item.id] ?? null : answered ? item.progress.last_answer : draft;
  const readOnly = mode === 'memorize' || examReview || !!answered;

  useEffect(() => () => window.clearTimeout(autoAdvance.current), []);
  useLayoutEffect(() => { if (scroll.current) scroll.current.scrollTop = 0; }, [item?.id, mode, examSummary, jump]);

  function selectQuestion(id?: string, retryWrong = redoWrong) {
    window.clearTimeout(autoAdvance.current);
    setCurrentId(id);
    setPracticeDraft(undefined);
    setRedoId(retryWrong && items.some(row => row.id === id && row.progress.is_correct === false) ? id : undefined);
  }

  useEffect(() => {
    if (!jump) return;
    const timer = window.setTimeout(() => setJump(undefined), 1400);
    return () => window.clearTimeout(timer);
  }, [jump]);

  function jumpToQuestion(id: string) {
    selectQuestion(id);
    setJump({ id });
  }

  function changeFilter(nextFilter: QuestionFilter, nextType = type) {
    setFilter(nextFilter);
    setType(nextType);
    setRedoWrong(false);
    selectQuestion(undefined, false);
  }

  function changeMode(nextMode: QuestionMode) {
    setMode(nextMode);
    if (nextMode === 'exam') {
      setExam(bank?.recent_exams[0]);
      setReview(false);
    }
    changeFilter('all', '');
  }

  function requestMode(nextMode: QuestionMode) {
    if (busy || mode === nextMode) return;
    if (examActive) setLeaveExam(nextMode);
    else changeMode(nextMode);
  }

  function requestClose() {
    if (busy) return;
    onClose();
  }

  function reportError(cause: unknown, message: string) {
    toast.error(normalizeApiError(cause, t(message)).message);
  }

  function grade(answer: QuestionAnswerValue, selfCorrect?: boolean) {
    if (!item || busy || mode !== 'practice') return;
    window.clearTimeout(autoAdvance.current);
    setCurrentId(item.id);
    setPracticeDraft({ id: item.id, answer });
    bankQuery.answer.mutate({ id: item.id, body: { answer, self_correct: selfCorrect } }, {
      onSuccess: response => {
        setRedoId(undefined);
        if (response.is_correct === true && autoNext && next) {
          autoAdvance.current = window.setTimeout(() => selectQuestion(next.id), 850);
        }
      },
      onError: cause => reportError(cause, '作答未保存，请重试。'),
    });
  }

  function changeAnswer(answer: QuestionAnswerValue) {
    if (!item || busy || readOnly) return;
    setCurrentId(item.id);
    if (examActive) setExamDrafts(previous => ({ ...previous, [item.id]: answer }));
    else setPracticeDraft({ id: item.id, answer });
  }

  useEffect(() => {
    if (!favoriteFeedback) return;
    const timer = window.setTimeout(() => setFavoriteFeedback(undefined), 300);
    return () => window.clearTimeout(timer);
  }, [favoriteFeedback]);

  function toggleFavorite() {
    if (!item || busy) return;
    setCurrentId(item.id);
    bankQuery.edit.mutate({ id: item.id, body: { is_favorite: !item.progress.is_favorite } }, {
      onSuccess: savedItem => setFavoriteFeedback({ id: savedItem.id, active: savedItem.progress.is_favorite }),
      onError: cause => reportError(cause, '收藏状态未保存，请重试。'),
    });
  }

  function handleKey(event: KeyboardEvent<HTMLDivElement>) {
    const target = event.target;
    if (busy || event.defaultPrevented || event.nativeEvent.isComposing || event.metaKey || event.ctrlKey || event.altKey ||
      !(target instanceof HTMLElement) || target.closest('input, textarea, select, [contenteditable], [role="menu"], [role="alertdialog"]') ||
      target.closest('[role="dialog"]') !== event.currentTarget || examSummary) return;
    const key = event.key.toUpperCase();
    if (key === 'ARROWLEFT' || key === 'ARROWRIGHT') {
      const step = key === 'ARROWLEFT' ? prior : next;
      if (step) selectQuestion(step.id);
      event.preventDefault();
      return;
    }
    if (!item || event.repeat) return;
    if (key === 'F') {
      event.preventDefault();
      toggleFavorite();
      return;
    }
    if (readOnly || (examActive && clock.startedAt === null) ||
      (item.question_type !== 'single_choice' && item.question_type !== 'multiple_choice')) return;
    const options = questionOptions(item);
    const option = /^[1-5]$/.test(key) ? options[Number(key) - 1] : /^[A-E]$/.test(key) ? options.find(row => row.key === key) : undefined;
    if (!option) return;
    event.preventDefault();
    if (item.question_type === 'multiple_choice') {
      const selected = answerTokens(value);
      changeAnswer(selected.includes(option.key) ? selected.filter(key => key !== option.key) : [...selected, option.key]);
    } else if (examActive) changeAnswer(option.key);
    else grade(option.key);
  }

  function startExam() {
    bankQuery.startExam.mutate(undefined, {
      onSuccess: snapshot => {
        bankQuery.submitExam.reset();
        setPaper(snapshot);
        selectQuestion();
        setExamDrafts({});
        setReview(false);
        setClock({ elapsed: 0, startedAt: performance.now() });
      },
      onError: cause => reportError(cause, '暂时无法开考，请重试。'),
    });
  }

  function submitExam() {
    if (!clock || !paper || busy) return;
    const elapsed = elapsedMilliseconds(clock, performance.now());
    setClock({ elapsed, startedAt: null });
    bankQuery.submitExam.mutate({ paper_id: paper.id, duration_seconds: Math.floor(elapsed / 1000), answers: examAnswers(items, examDrafts) }, {
      onSuccess: attempt => {
        clearDraft();
        setConfirmExam(false);
        setClock(undefined);
        setExam(attempt);
        setExamDrafts({});
        setReview(false);
        if (mobile) setSheetOpen(false);
      },
    });
  }

  function reset() {
    bankQuery.reset.mutate(undefined, {
      onSuccess: () => {
        changeMode('practice');
        clearDraft();
        setExam(undefined);
        if (mobile) setSheetOpen(false);
      },
      onError: cause => reportError(cause, '未能清空进度，请重试。'),
    });
  }

  function openSource(question: ProjectQuestionItemDetail) {
    if (!question.source_id) return;
    onClose(false);
    onSelectSource({
      sourceId: question.source_id, chunkId: question.source_chunk_id ?? undefined,
      pageNumber: question.source_page, quote: question.source_quote,
    });
  }

  const sheet = <AnswerSheetPanel items={items} currentId={item?.id} busy={busy}
    drafts={examActive ? examDrafts : undefined} onReset={reset} onClose={() => setSheetOpen(false)} onPick={id => {
      if (busy) return;
      if (!viewItems.some(row => row.id === id)) {
        setFilter('all');
        setType('');
      }
      jumpToQuestion(id);
      if (mobile) setSheetOpen(false);
    }} />;
  const favoriteLabel = t(item?.progress.is_favorite ? '取消收藏' : '收藏');
  const favorite = <button type="button" className="um-agent-button qbank-favorite-label" disabled={!item || busy}
    aria-label={favoriteLabel} aria-pressed={item?.progress.is_favorite ?? false} onClick={toggleFavorite}>
    <Star size={17} weight={item?.progress.is_favorite ? 'fill' : 'regular'} aria-hidden="true"
      data-favorite-feedback={favoriteFeedback && favoriteFeedback.id === item?.id ? (favoriteFeedback.active ? 'added' : 'removed') : undefined} />{t('收藏')}
  </button>;

  return <Dialog.Root open onOpenChange={open => { if (!open) requestClose(); }}>
    <Dialog.Portal>
      <Dialog.Overlay className="qbank-overlay" />
      <Dialog.Content className="um-native-agent qbank-modal" aria-describedby={undefined} onKeyDown={handleKey}
        onCloseAutoFocus={event => event.preventDefault()}>
        <header className="qbank-header">
          <div className="qbank-header-inner">
            <Dialog.Close asChild>
              <button className="um-agent-icon-button qbank-back" type="button" aria-label={t('返回工具箱')} disabled={busy}><ArrowLeft size={21} /></button>
            </Dialog.Close>
            <div className="qbank-header-title">
              <Dialog.Title>{bank?.title ?? title}</Dialog.Title>
              {bank && <small>{t('{0} 道题', { 0: items.length })}</small>}
            </div>
            {bank && !restoring && <SegmentedControl className="qbank-mode-switch" ariaLabel={t('答题模式')}
              value={mode} onChange={requestMode}
              options={(Object.keys(modes) as QuestionMode[]).map(value => ({ value, label: t(modes[value]), disabled: busy }))} />}
            {bank && !examActive && <QuestionBankExport projectId={projectId} bank={bank} />}
          </div>
        </header>
        {bank && (processing || bank.status === 'partial' || bank.status === 'failed') && <div className="qbank-banner">
          <QuestionBankProgress bank={bank} />
          <span>{processing ? t('解析完成的题目已可练习。') : bank.error_message || t('可在工具箱中重试解析。')}</span>
        </div>}
        {examActive && paper && <div className="qbank-exam-bar">
          <ExamTimer clock={clock} />
          <button type="button" className="um-agent-button" disabled={busy} onClick={() => {
            const now = performance.now();
            setClock({ elapsed: elapsedMilliseconds(clock, now), startedAt: clock.startedAt === null ? now : null });
          }}>{t(clock.startedAt === null ? '继续计时' : '暂停计时')}</button>
          <AlertDialog open={confirmExam} onOpenChange={open => {
            if (!bankQuery.submitExam.isPending) setConfirmExam(open);
          }}>
            <AlertDialogTrigger asChild>
              <button type="button" className="um-agent-button um-agent-button-primary" disabled={busy}>{t('交卷')}</button>
            </AlertDialogTrigger>
            <AlertDialogContent onEscapeKeyDown={event => { if (bankQuery.submitExam.isPending) event.preventDefault(); }}>
              <AlertDialogHeader>
                <AlertDialogTitle>{t('现在交卷？')}</AlertDialogTitle>
                <AlertDialogDescription>{t('已作答 {0}/{1} 题，交卷后可查看成绩和解析。', { 0: examAnswers(items, examDrafts).length, 1: items.length })}{estimated > 0 && t('本次最多使用 {0} 次平台额度。', { 0: estimated })}</AlertDialogDescription>
              </AlertDialogHeader>
              {bankQuery.submitExam.isError && <p role="alert" className="text-sm text-destructive">
                {t('交卷失败，作答已保留，请重试。')}
              </p>}
              <AlertDialogFooter>
                <AlertDialogCancel disabled={bankQuery.submitExam.isPending}>{t('取消')}</AlertDialogCancel>
                <MorphButton type="button" status={bankQuery.submitExam.isPending ? 'loading' : bankQuery.submitExam.isError ? 'error' : 'idle'}
                  disabled={busy} idleLabel={t('确认交卷')} loadingLabel={t('正在批改…')} errorLabel={t('重试交卷')} onClick={submitExam} />
              </AlertDialogFooter>
            </AlertDialogContent>
          </AlertDialog>
        </div>}
        <div className="qbank-layout" data-sheet-open={!examSummary && !mobile && sheetOpen && items.length > 0}>
          <div className="qbank-reading" ref={scroll}>
            <div className="qbank-reading-inner">
              {restoring && bankQuery.resumeExam.isError && <button type="button" className="um-agent-button"
                onClick={() => void bankQuery.resumeExam.refetch()}>{t('重新读取本场模考')}</button>}
              {(bankQuery.detail.isPending || (restoring && bankQuery.resumeExam.isPending)) && <p role="status" className="qbank-empty">{t('正在读取题库…')}</p>}
              {bankQuery.detail.isError && <div className="qbank-empty">
                <p role="alert">{t('题库读取失败。')}</p>
                <button className="um-agent-button" type="button" onClick={() => void bankQuery.detail.refetch()}>{t('重试')}</button>
              </div>}
              {bank && !restoring && (examSummary ? <ExamSummaryView exam={exam} recentExams={bank.recent_exams} items={exam?.items ?? items}
                onReview={id => { jumpToQuestion(id); setReview(true); }} onSelect={setExam} onRestart={startExam}
                canStart={items.length > 0 && !processing} busy={busy} />
                : <>
                  {mode !== 'exam' && items.length > 0 && <div className="qbank-filters">
                    <div role="group" aria-label={t('筛选题目')} className="qbank-pills">
                      {(Object.keys(filters) as QuestionFilter[]).map(key => {
                        const count = key === 'wrong' ? stats.wrong : key === 'favorite' ? stats.favorites : undefined;
                        return <button type="button" key={key} aria-pressed={key === filter} disabled={busy} onClick={() => changeFilter(key)}>
                          {t(filters[key])}{count !== undefined && ` (${count})`}
                        </button>;
                      })}
                    </div>
                    {types.length > 1 && <select className="um-wb-studio-input" aria-label={t('按题型筛选')}
                      value={type} disabled={busy} onChange={event => changeFilter(filter, event.target.value as typeof type)}>
                      <option value="">{t('全部题型')}</option>
                      {types.map(key => <option key={key} value={key}>{t(questionTypes[key])}</option>)}
                    </select>}
                    {stats.wrong > 0 && <button type="button" className="um-agent-button" disabled={busy} onClick={() => {
                      setMode('practice');
                      setType('');
                      setFilter('wrong');
                      setRedoWrong(true);
                      selectQuestion(filterQuestions(items, 'wrong', '')[0].id, true);
                    }}>{t('重刷错题')}</button>}
                  </div>}
                  {examReview && <button type="button" className="um-agent-button" onClick={() => setReview(false)}><ArrowLeft size={16} />{t('返回成绩单')}</button>}
                  {item && deletion.pending?.id === item.id
                    ? <DeferredDelete state={deletion.pending} onUndo={deletion.undo} />
                    : item ? <>
                    <div className="qbank-position">
                      {index >= 0 && <span>{t('第 {0} / {1} 题', { 0: index + 1, 1: viewItems.length })}</span>}
                      {mode === 'practice' && <label><input type="checkbox" checked={autoNext} onChange={event => {
                        setAutoNext(event.target.checked);
                        if (!event.target.checked) window.clearTimeout(autoAdvance.current);
                      }} />{t('答对自动跳下一题')}</label>}
                    </div>
                    <QuestionCard key={item.id} item={item} highlighted={jump?.id === item.id}>
                      {!examActive && !item.has_official_answer && !readOnly && <p className="qbank-badge" data-tone="warning">{t('原卷未附标准答案')}</p>}
                      <QuestionAnswerInput item={item} value={value} official={official} showResult={readOnly} readOnly={readOnly}
                        disabled={busy || (examActive && clock.startedAt === null)} exam={examActive} onChange={changeAnswer} onSubmit={grade} />
                      {readOnly && <QuestionExplanation item={item} official={official} answer={value}
                        feedback={examReview ? result?.feedback : answered ? item.progress.last_feedback : undefined}
                        score={examReview ? result?.score : answered ? item.progress.last_score : undefined}
                        maxScore={examReview ? result?.max_score : undefined}
                        correct={examReview ? result?.is_correct : answered ? item.progress.is_correct : undefined}
                        verdict={examReview && !result ? t('本场无作答记录') : undefined} />}
                      {mode === 'practice' && (answered || !willGrade) && <div className="qbank-actions">
                        {!item.has_official_answer && (!answered || item.progress.last_grading_method !== 'self_check') && <>
                          <button className="um-agent-button" type="button" disabled={busy} onClick={() => grade(value, true)}>{t('我做对了')}</button>
                          <button className="um-agent-button" type="button" disabled={busy} onClick={() => grade(value, false)}>{t('我做错了')}</button>
                        </>}
                        {answered && <button className="um-agent-button" type="button" disabled={busy} onClick={() => {
                          window.clearTimeout(autoAdvance.current);
                          setCurrentId(item.id);
                          setRedoId(item.id);
                          setPracticeDraft(undefined);
                        }}>{t('重新作答')}</button>}
                      </div>}
                      {bankQuery.answer.isPending && <p role="status" className="um-wb-muted">{t(willGrade ? '正在批改…' : '正在保存作答…')}</p>}
                      {!examActive && <>
                        <div className="qbank-actions qbank-question-tools">
                          {favorite}
                          {item.source_id && <button type="button" className="um-agent-button" disabled={busy} onClick={() => openSource(item)}>
                            <FileText size={16} />{t('核对原卷')}{item.source_locator && ` · ${item.source_locator}`}
                          </button>}
                          <button type="button" className="um-agent-button" disabled={busy} onClick={() => {
                            onClose(false);
                            onAskXiaoYu(buildXiaoYuQuestionPrompt(item, mode === 'memorize' ? item.progress.last_answer : value, official));
                          }}><ChatCircleText size={16} />{t('问小宇讲这题')}</button>
                          <button type="button" className="um-agent-button" disabled={busy} onClick={() => {
                            window.clearTimeout(autoAdvance.current);
                            setEditorError(undefined);
                            setEditorId(item.id);
                          }}><NotePencil size={16} />{t('纠错编辑')}</button>
                        </div>
                        <QuestionNote note={item.progress.user_note} busy={busy} onSave={async user_note => {
                          try {
                            await bankQuery.edit.mutateAsync({ id: item.id, body: { user_note } });
                            return true;
                          } catch (cause) {
                            reportError(cause, '备注未保存，请重试。');
                            return false;
                          }
                        }} />
                      </>}
                    </QuestionCard>
                  </> : <p className="qbank-empty">{t(items.length ? '没有符合筛选条件的题目' : processing ? '正在等待首批题目' : '题库暂无题目')}</p>}
                </>)}
            </div>
          </div>
          {!examSummary && !mobile && sheetOpen && items.length > 0 &&
            <aside className="qbank-sheet" aria-label={t('答题卡')}>{sheet}</aside>}
        </div>
        {items.length > 0 && !examSummary && <footer className="qbank-footer">
          <div className="qbank-footer-inner">
            <button type="button" className="um-agent-button" disabled={!prior || busy} onClick={() => prior && selectQuestion(prior.id)}>
              <ArrowLeft size={16} />{t('上一题')}
            </button>
            <button ref={sheetToggle} type="button" className="um-agent-button" aria-expanded={sheetOpen} onClick={() => setSheetOpen(open => !open)}>
              <Exam size={17} />{t('答题卡')}
            </button>
            <div className="qbank-footer-favorite">{favorite}</div>
            <button type="button" className="um-agent-button um-agent-button-primary" disabled={!next || busy} onClick={() => next && selectQuestion(next.id)}>
              {t('下一题')}<ArrowRight size={16} />
            </button>
          </div>
        </footer>}
        {mobile && sheetOpen && !examSummary && items.length > 0 && <Dialog.Root open onOpenChange={open => { if (!open) setSheetOpen(false); }}>
          <Dialog.Portal>
            <Dialog.Overlay className="qbank-overlay qbank-nested-overlay" />
            <Dialog.Content className="um-native-agent qbank-sheet qbank-sheet-mobile" aria-describedby={undefined} onCloseAutoFocus={event => {
              event.preventDefault();
              sheetToggle.current?.focus({ preventScroll: true });
            }}>
              <MobileDismissHandle onDismiss={() => setSheetOpen(false)} />
              <Dialog.Title className="sr-only">{t('答题卡')}</Dialog.Title>{sheet}
            </Dialog.Content>
          </Dialog.Portal>
        </Dialog.Root>}
        {editorItem && <QuestionEditorDialog key={editorItem.id} item={editorItem} busy={busy} error={editorError}
          onClose={() => setEditorId(undefined)}
          onSave={body => {
            setEditorError(undefined);
            bankQuery.edit.mutate({ id: editorItem.id, body }, {
              onSuccess: () => setEditorId(undefined),
              onError: cause => setEditorError(normalizeApiError(cause, t('修改未保存，请重试。')).message),
            });
          }}
          onDelete={() => {
            setEditorError(undefined);
            setEditorId(undefined);
            window.clearTimeout(autoAdvance.current);
            setCurrentId(editorItem.id);
            deletion.schedule(editorItem.id, t('第 {0} 题', { 0: editorItem.number_label || editorItem.order_index + 1 }), async () => {
              try {
                await bankQuery.remove.mutateAsync(editorItem.id);
                selectQuestion((next ?? prior)?.id);
              } catch (cause) {
                reportError(cause, '删除失败，请重试。');
              }
            });
          }} />}
        {leaveExam && <QuestionBankConfirm destructive title={t('退出本场模考？')} description={t('本场尚未交卷的作答将被清除。')}
          action={t('退出模考')} onCancel={() => setLeaveExam(undefined)} onConfirm={() => {
            setClock(undefined);
            setExamDrafts({});
            clearDraft();
            setLeaveExam(undefined);
            changeMode(leaveExam);
          }} />}
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>;
}
