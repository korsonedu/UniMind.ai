import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { atomMicroLessonStages } from '@/lib/knowledgeBuilderApi';
import {
  getStageSignals, postStageSignal,
  type StageReviewQuestion, type StageSignalContext, type StageSignalPayload,
} from '@/lib/stageSignals';
import { learningKey } from '@/lib/projectLearning';
import type { AtomMicroLessonResponse } from '@/types/knowledgeBuilder';
import type { DuelDraft, StageResult } from './types';

export type StageProgress = {
  index: number;
  visitedThrough: number;
  total: number;
  completed: ReadonlySet<number>;
  onChange: (index: number) => void;
};

type Run = {
  index: number;
  visitedThrough: number;
  results: Record<number, StageResult>;
  duelDrafts: Record<number, DuelDraft>;
  restartToken?: number;
};

const emptyRun: Run = { index: 0, visitedThrough: 0, results: {}, duelDrafts: {} };

export function useProjectBlockStages({
  userId, treeId, blockId, projectId, atomId, lesson, restartToken,
}: {
  userId?: number;
  treeId?: string;
  blockId?: number;
  projectId: number;
  atomId?: number;
  lesson?: AtomMicroLessonResponse;
  restartToken?: number;
}) {
  const client = useQueryClient();
  const stages = atomMicroLessonStages(lesson);
  const version = lesson?.version;
  const context: StageSignalContext | undefined = treeId && blockId !== undefined && atomId !== undefined && version !== undefined
    ? { buildId: treeId, atomId, projectId, blockId, lessonVersion: version } : undefined;
  const scriptKey = `${projectId}:${treeId}:${blockId}:${atomId}:${lesson?.id}:${version}`;
  const signalKey = ['micro-lesson-stage-signals', userId, scriptKey];
  const [runs, setRuns] = useState<Record<string, Run>>({});
  const run = runs[scriptKey] ?? emptyRun;
  if (stages && restartToken !== undefined && run.restartToken !== restartToken) {
    setRuns(previous => ({ ...previous, [scriptKey]: { ...emptyRun, restartToken } }));
  }
  const signalQuery = useQuery({
    queryKey: signalKey,
    enabled: !!stages && !!context,
    queryFn: ({ signal }) => getStageSignals(context!, signal),
  });
  const signalState = signalQuery.data;
  const [reviewAttempt, setReviewAttempt] = useState<{ scriptKey: string; question: StageReviewQuestion }>();
  if (reviewAttempt && reviewAttempt.scriptKey !== scriptKey) setReviewAttempt(undefined);
  const currentQuestion = signalState?.review_status === 'due' ? signalState.review_question : undefined;
  const reviewQuestion = restartToken === undefined
    ? currentQuestion ?? (reviewAttempt?.scriptKey === scriptKey ? reviewAttempt.question : undefined)
    : undefined;

  const { mutateAsync } = useMutation({
    scope: { id: scriptKey },
    mutationFn: ({ context, signal }: { context: StageSignalContext; signal: StageSignalPayload; key: typeof signalKey }) =>
      postStageSignal(context, signal),
    onSuccess: async (state, submission) => {
      await client.cancelQueries({ queryKey: submission.key, exact: true });
      client.setQueryData(submission.key, state);
      if (state.review_due_at || state.review_status === 'mastered') {
        void client.invalidateQueries({ queryKey: learningKey(userId, submission.context.projectId) });
      }
    },
  });

  if (!stages || !lesson) return undefined;
  const showMirror = stages[0]?.kind === 'scenario_duel' &&
    stages.some(stage => stage?.kind === 'spot_the_trap' || stage?.kind === 'asset_sort');
  const progress: StageProgress = {
    index: run.index,
    visitedThrough: run.visitedThrough,
    total: stages.length + Number(showMirror),
    completed: new Set(Object.entries(run.results).flatMap(([index, result]) =>
      result.kind === 'degraded' ? [] : [Number(index)])),
    onChange: index => setRuns(previous => ({
      ...previous,
      [scriptKey]: { ...(previous[scriptKey] ?? emptyRun), index },
    })),
  };
  return {
    key: `${scriptKey}:${run.restartToken ?? ''}`,
    stages,
    lesson,
    showMirror,
    progress,
    run,
    reviewQuestion,
    closedBook: restartToken === undefined &&
      (!!reviewQuestion || (signalQuery.isFetching && (!signalState || signalState.review_status === 'scheduled'))),
    pitfalls: signalState?.pitfalls ?? [],
    reviewDueAt: signalState?.review_due_at,
    reviewStatus: signalState?.review_status,
    async submit(signal: StageSignalPayload) {
      if (!context) throw new Error('Stage lesson version is unavailable.');
      if (signal.action === 'answer_review' && reviewQuestion) {
        setReviewAttempt({ scriptKey, question: reviewQuestion });
      }
      return mutateAsync({ signal, context, key: signalKey });
    },
    saveDuelDraft(index: number, draft: DuelDraft) {
      setRuns(previous => {
        const current = previous[scriptKey] ?? emptyRun;
        return {
          ...previous,
          [scriptKey]: { ...current, duelDrafts: { ...current.duelDrafts, [index]: draft } },
        };
      });
    },
    stepCompleted(index: number, result: StageResult) {
      setRuns(previous => {
        const current = previous[scriptKey] ?? emptyRun;
        const next = Math.min(index + 1, progress.total - 1);
        return {
          ...previous,
          [scriptKey]: {
            ...current,
            index: next,
            visitedThrough: Math.max(current.visitedThrough, next),
            results: { ...current.results, [index]: current.results[index] ?? result },
          },
        };
      });
    },
  };
}

export type StageFlow = NonNullable<ReturnType<typeof useProjectBlockStages>>;
