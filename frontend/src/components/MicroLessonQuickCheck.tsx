import { useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { t } from '@/i18n';
import { reportLearnerSignal } from '@/lib/knowledgeBuilderApi';
import { useAuthStore } from '@/store/useAuthStore';
import type { MicroLessonQuickCheck as QuickCheck } from '@/types/knowledgeBuilder';

type Calibration = {
  buildId: string;
  blockCode: string;
  atomCode: string;
  stepIndex: number;
  lessonVersion?: number;
};

export function MicroLessonQuickCheck({ check, calibration }: { check: QuickCheck; calibration?: Calibration }) {
  const userId = useAuthStore(state => state.user?.id);
  const client = useQueryClient();
  const [localAnswer, setLocalAnswer] = useState<string>();
  const answerKey = ['micro-lesson-quick-check', userId, calibration?.buildId, calibration?.atomCode, calibration?.lessonVersion];
  const { data: firstAnswer } = useQuery<string>({ queryKey: answerKey, enabled: false });
  const selectedAnswer = calibration ? firstAnswer : localAnswer;

  function answer(option: QuickCheck['options'][number]) {
    if (!calibration) {
      setLocalAnswer(option.key);
      return;
    }
    if (client.getQueryData(answerKey)) return;
    client.setQueryData(answerKey, option.key);
    const correct = option.key === check.answer;
    void reportLearnerSignal(calibration.buildId, {
      block_code: calibration.blockCode,
      event: correct ? 'quick_check_first_try_pass' : 'misconception',
      detail: {
        source: 'quick_check',
        atom_code: calibration.atomCode,
        step_index: calibration.stepIndex,
        lesson_version: calibration.lessonVersion,
        ...(correct ? {} : { tag: option.label.slice(0, 120) }),
      },
    }).catch(() => {});
  }

  return <details className="rounded-xl border bg-muted/20 p-3.5" open>
    <summary className="cursor-pointer text-sm font-semibold">
      ⚡ {t('30 秒快检题')}
      {selectedAnswer && (
        <span className={`ml-2 text-xs ${selectedAnswer === check.answer ? 'text-emerald-600' : 'text-rose-600'}`}>
          {selectedAnswer === check.answer ? `✓ ${t('答对了')}` : `✕ ${t('正确答案 {answer}', { answer: check.answer })}`}
        </span>
      )}
    </summary>
    <div className="mt-2.5 space-y-2.5">
      <p className="text-sm leading-relaxed">{check.question}</p>
      <div className="grid gap-1.5">
        {check.options.map(option => {
          const picked = selectedAnswer === option.key;
          const correct = option.key === check.answer;
          let style = 'border bg-background hover:bg-muted/60';
          if (selectedAnswer && correct) style = 'border-emerald-500 bg-emerald-50 text-emerald-950 dark:bg-emerald-950/40 dark:text-emerald-100';
          else if (selectedAnswer && picked) style = 'border-rose-500 bg-rose-50 text-rose-950 dark:bg-rose-950/40 dark:text-rose-100';
          return <button key={option.key} type="button"
            className={`w-full rounded-lg px-3 py-2 text-left text-sm transition ${style}`}
            disabled={!!calibration && !!selectedAnswer} onClick={() => answer(option)}>
            <strong className="mr-2">{option.key}.</strong>
            <span>{option.label}</span>
          </button>;
        })}
      </div>
      {selectedAnswer && <p className="rounded-lg bg-muted/60 px-3 py-2 text-xs leading-relaxed" role="status">
        <strong>{t('解析：')}</strong>{check.explanation}
      </p>}
    </div>
  </details>;
}
