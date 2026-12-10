import { useEffect, useId, useRef, useState } from 'react';
import * as Dialog from '@radix-ui/react-dialog';
import { X } from '@phosphor-icons/react';
import { useMutation, useQuery } from '@tanstack/react-query';
import { t, useLocale, type Locale } from '@/i18n';
import { normalizeApiError } from '@/lib/apiError';
import { completeGraphRecharge, prepareGraphRecharge } from '@/lib/knowledgeBuilderApi';
import { useAuthStore } from '@/store/useAuthStore';
import type { GraphRechargeCompleteResult, GraphRechargeQuestion } from '@/types/knowledgeBuilder';
import '@/styles/graph-recharge.css';

type Props = {
  buildId: string;
  dueBlockIds: readonly number[];
  closedBookBlockIds?: readonly number[];
  request?: { blockIds: number[] };
  onOpen: (blockIds: number[]) => void;
  onClose: () => void;
  onComplete: (result: GraphRechargeCompleteResult) => void | Promise<void>;
};

export function GraphRechargeCapsule({ buildId, dueBlockIds, closedBookBlockIds = [], request, onOpen, onClose, onComplete }: Props) {
  const locale = useLocale();
  const noticeId = useId();
  const capsule = useRef<HTMLDivElement>(null);
  const count = dueBlockIds.length;
  const closedBookCount = closedBookBlockIds.length;
  const suggestedBlocks = closedBookCount ? closedBookBlockIds : dueBlockIds;
  const startLabel = t(closedBookCount ? '⚡ 10 秒闭卷回血' : '⚡ 3 分钟一键回血');

  return <>
    {count > 0 && <div ref={capsule} className="kb-recharge-capsule-host">
      <button
        type="button"
        className="kb-recharge-capsule"
        aria-label={startLabel}
        aria-describedby={noticeId}
        aria-haspopup="dialog"
        onClick={() => onOpen(suggestedBlocks.slice(0, 3))}
      >
        <span id={noticeId}>{closedBookCount
          ? t('🔋 {0} 个节点已到闭卷回血时间', { 0: closedBookCount })
          : t('🔋 {0} 个节点正在褪色 · 仅需 {0} 分钟即可满血擦亮', { 0: count })}</span>
        <span className="kb-recharge-capsule-action" aria-hidden="true">{startLabel}</span>
      </button>
    </div>}
    {request && <GraphRechargeSession
      key={`${buildId}:${request.blockIds.join(',')}`}
      buildId={buildId}
      blockIds={request.blockIds}
      locale={locale}
      hasDueBlocks={count > 0}
      closedBook={request.blockIds.some(id => closedBookBlockIds.includes(id))}
      onClose={onClose}
      onComplete={onComplete}
      getCanvas={() => capsule.current?.closest('.kb-canvas-shell')?.querySelector<HTMLElement>('.kb-viewport') ?? null}
    />}
  </>;
}

function GraphRechargeSession({ buildId, blockIds, locale, hasDueBlocks, closedBook, onClose, onComplete, getCanvas }: Pick<Props, 'buildId' | 'onClose' | 'onComplete'> & {
  blockIds: number[];
  locale: Locale;
  hasDueBlocks: boolean;
  closedBook: boolean;
  getCanvas: () => HTMLElement | null;
}) {
  const userId = useAuthStore(state => state.user?.id);
  const [position, setPosition] = useState(0);
  const [wrongChoice, setWrongChoice] = useState<number>();
  const trigger = useRef<HTMLElement | null>(null);
  const canvas = useRef<HTMLElement | null>(null);
  const questionHeading = useRef<HTMLHeadingElement>(null);
  const nextButton = useRef<HTMLButtonElement>(null);

  const prepare = useQuery({
    queryKey: ['knowledge-graph-recharge', userId, buildId, blockIds],
    queryFn: () => prepareGraphRecharge(buildId, blockIds),
    staleTime: Infinity,
    gcTime: 0,
    retry: false,
    refetchOnReconnect: false,
    refetchOnWindowFocus: false,
  });
  const complete = useMutation({
    mutationFn: ({ question, index }: { question: GraphRechargeQuestion; index: number }) => completeGraphRecharge(
      buildId, question.block_id, question.review_id === undefined
        ? { passed: true }
        : { review_id: question.review_id, choice_index: index },
    ),
    onSuccess: answer => {
      if (answer.passed !== false) return onComplete(answer);
    },
  });
  const questions = prepare.data?.questions ?? [];
  const question = questions[position];
  const questionId = question?.block_id;
  const failedAttempt = complete.data?.passed === false ? complete.data : undefined;
  const result = complete.data?.passed !== false ? complete.data : undefined;
  const chosenIndex = complete.variables?.index;
  const incorrectIndex = failedAttempt ? chosenIndex : wrongChoice;
  const isLastQuestion = position === questions.length - 1;
  const finishLabel = hasDueBlocks ? '本轮回血完成，返回图谱' : '🏆 全部回血完成，回到满血图谱';

  useEffect(() => {
    questionHeading.current?.focus({ preventScroll: true });
  }, [questionId]);
  useEffect(() => {
    if (result) nextButton.current?.focus({ preventScroll: true });
  }, [result]);

  return <Dialog.Root open onOpenChange={open => { if (!open && !complete.isPending) onClose(); }}>
    <Dialog.Portal>
      <Dialog.Overlay className="kb-recharge-backdrop" />
      <Dialog.Content
        className="kb-recharge-dialog"
        aria-describedby={undefined}
        onOpenAutoFocus={() => {
          canvas.current = getCanvas();
          const active = document.activeElement;
          if (active instanceof HTMLElement && active.closest('.kb-canvas-shell')) trigger.current = active;
        }}
        onCloseAutoFocus={event => {
          event.preventDefault();
          const target = trigger.current?.isConnected ? trigger.current : canvas.current;
          target?.focus({ preventScroll: true });
        }}
      >
        <Dialog.Title className="sr-only">
          {t(closedBook || question?.review_id !== undefined ? '⚡ 10 秒闭卷回血' : '🔋 今日 3 分钟回血胶囊')}
        </Dialog.Title>
        <Dialog.Close asChild>
          <button type="button" className="kb-recharge-close" aria-label={t('关闭')} disabled={complete.isPending}>
            <X size={18} aria-hidden="true" />
          </button>
        </Dialog.Close>

        {prepare.isPending && <p className="kb-recharge-notice" role="status">{t('正在准备回血题…')}</p>}
        {prepare.isError && <div className="kb-recharge-notice" role="alert">
          <p>{normalizeApiError(prepare.error, '回血题暂时无法准备，请重试。').message}</p>
          <button className="kb-recharge-continue" type="button" disabled={prepare.isFetching} onClick={() => void prepare.refetch()}>
            {t('重试')}
          </button>
        </div>}
        {prepare.isSuccess && !question && <p className="kb-recharge-notice" role="status">{t('暂时没有可用的回血题。')}</p>}

        {question && <div className="kb-recharge-step" key={question.block_id}>
          <p className="kb-recharge-progress">{t('回血进度 {0} / {1} · {2}', { 0: position + 1, 1: questions.length, 2: question.block_title })}</p>
          <h2 className="kb-recharge-question" ref={questionHeading} tabIndex={-1}>{question.prompt}</h2>
          <div className="kb-recharge-choices">
            {question.choices.map((choice, index) => <button
              type="button"
              key={index}
              className="kb-recharge-choice"
              data-answer={index === incorrectIndex ? 'wrong' : result && index === chosenIndex ? 'right' : undefined}
              disabled={complete.isPending || !!result}
              onClick={() => {
                if (question.review_id !== undefined || index === question.correct_index) {
                  setWrongChoice(undefined);
                  complete.mutate({ question, index });
                } else {
                  setWrongChoice(index);
                  complete.reset();
                }
              }}
            >{choice}</button>)}
          </div>

          {incorrectIndex !== undefined && <p className="kb-recharge-feedback" data-answer="wrong" role="status">
            {failedAttempt?.feedback || question.choice_feedback?.[incorrectIndex] || t('这次还没选对，再试一次。')}
          </p>}
          {complete.isPending && <p className="kb-recharge-notice" role="status">{t('正在保存…')}</p>}
          {complete.isError && <p className="kb-recharge-feedback" data-answer="wrong" role="alert">
            {normalizeApiError(complete.error, '回血结果暂时无法保存，请重试。').message}
          </p>}
          {result && <>
            <div className="kb-recharge-feedback" data-answer="right" role="status">
              <strong>{t('✨ 已满血点亮（{0}%）', { 0: result.retention })}</strong>
              {result.passed && <p>{t('长期掌握')}</p>}
              {(result.explanation || question.explanation) && <p>{result.explanation || question.explanation}</p>}
              <p>{t('建议 {0} 天后复习', { 0: new Intl.NumberFormat(locale, { maximumFractionDigits: 1 }).format(result.next_review_days) })}</p>
            </div>
            <button className="kb-recharge-continue" type="button" ref={nextButton} onClick={() => {
              if (isLastQuestion) onClose();
              else {
                complete.reset();
                setPosition(position + 1);
              }
            }}>
              {t(isLastQuestion ? finishLabel : '下一个褪色节点 →')}
            </button>
          </>}
        </div>}
        {question && !!prepare.data?.unavailable_block_ids?.length && <p className="kb-recharge-notice">
          {t('部分节点的回血题暂时无法准备。')}
        </p>}
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>;
}
