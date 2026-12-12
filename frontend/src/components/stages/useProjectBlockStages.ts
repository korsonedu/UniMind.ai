import { useRef, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { atomMicroLessonStages } from '@/lib/knowledgeBuilderApi';
import {
  getStageSignals, postStageSignal,
  type StageReviewQuestion, type StageSignalContext, type StageSignalPayload,
} from '@/lib/stageSignals';
import { learningKey } from '@/lib/projectLearning';
import type { AtomMicroLessonResponse, LearnerLevel } from '@/types/knowledgeBuilder';
import type { DuelDraft, StageResult } from './types';

export type StageProgress = {
  index: number;
  visitedThrough: number;
  total: number;
  completed: ReadonlySet<number>;
  skipped?: ReadonlySet<number>;
  onChange: (index: number) => void;
};

type Run = {
  index: number;
  visitedThrough: number;
  results: Record<number, StageResult>;
  duelDrafts: Record<number, DuelDraft>;
  restartToken?: number;
  level?: LearnerLevel;
};

type LearningSignal = Extract<StageSignalPayload, { action: 'complete' | 'pitfall' }>;
type StageSaves = { pending: number; failed: LearningSignal[] };

const emptyRun: Run = { index: 0, visitedThrough: 0, results: {}, duelDrafts: {} };
const emptySaves: StageSaves = { pending: 0, failed: [] };

export function useProjectBlockStages({
  userId, treeId, blockId, projectId, atomId, lesson, restartToken, learnerLevel = 'novice', waitForReview = false, interest = false,
}: {
  userId?: number;
  treeId?: string;
  blockId?: number;
  projectId: number;
  atomId?: number;
  lesson?: AtomMicroLessonResponse;
  restartToken?: number;
  learnerLevel?: LearnerLevel;
  waitForReview?: boolean;
  interest?: boolean;
}) {
  const client = useQueryClient();
  const stages = atomMicroLessonStages(lesson);
  const version = lesson?.version;
  const context: StageSignalContext | undefined = treeId && blockId !== undefined && atomId !== undefined && version !== undefined
    ? { buildId: treeId, atomId, projectId, blockId, lessonVersion: version } : undefined;
  const scriptKey = JSON.stringify([projectId, treeId, blockId, atomId, lesson?.id, version,
    stages?.map(stage => stage.stage_id ?? stage.kind),
  ]);
  const signalKey = ['micro-lesson-stage-signals', userId, scriptKey];
  const [runs, setRuns] = useState<Record<string, Run>>({});
  const [saves, setSaves] = useState<Record<string, StageSaves>>({});
  const saving = useRef(new Set<string>());
  const firstCoreIndex = stages?.findIndex(stage => stage.kind !== 'diagram_anatomy' && stage.kind !== 'slot_builder') ?? -1;
  const scaffoldLength = Math.max(0, firstCoreIndex);
  // A model plan already accounts for the learner's level and may start with a required comparison.
  const reviewStart = learnerLevel === 'review' && !lesson?.teaching_plan ? scaffoldLength : 0;
  const saved = runs[scriptKey];
  let run = saved ?? emptyRun;
  if (stages && (!saved || (restartToken !== undefined && run.restartToken !== restartToken))) {
    run = { ...emptyRun, index: reviewStart, visitedThrough: reviewStart, restartToken, level: learnerLevel };
    setRuns(previous => ({ ...previous, [scriptKey]: run }));
  } else if (stages && run.level !== learnerLevel) {
    const index = learnerLevel === 'review' ? Math.max(run.index, reviewStart) : scaffoldLength ? 0 : run.index;
    run = { ...run, index, level: learnerLevel, visitedThrough: Math.max(run.visitedThrough, index) };
    setRuns(previous => ({ ...previous, [scriptKey]: run }));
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
  const reviewQuestion = !interest && restartToken === undefined
    ? currentQuestion ?? (reviewAttempt?.scriptKey === scriptKey ? reviewAttempt.question : undefined)
    : undefined;

  const { mutateAsync } = useMutation({
    scope: { id: scriptKey },
    mutationFn: ({ context, signal }: { context: StageSignalContext; signal: StageSignalPayload; key: typeof signalKey }) =>
      postStageSignal(context, signal),
    onSuccess: async (state, submission) => {
      await client.cancelQueries({ queryKey: submission.key, exact: true });
      client.setQueryData(submission.key, state);
      if (submission.signal.action === 'complete' || state.review_due_at || state.review_status === 'mastered') {
        void client.invalidateQueries({ queryKey: learningKey(userId, submission.context.projectId) });
      }
    },
  });

  if (!stages || !lesson) return undefined;
  const runKey = `${scriptKey}:${run.restartToken ?? ''}`;
  const { pending, failed } = saves[runKey] ?? emptySaves;

  async function submit(signal: StageSignalPayload) {
    if (!context) throw new Error('Stage lesson version is unavailable.');
    if (signal.action === 'answer_review' && reviewQuestion) {
      setReviewAttempt({ scriptKey, question: reviewQuestion });
    }
    return mutateAsync({ signal, context, key: signalKey });
  }

  function updateSaves(update: (current: StageSaves) => StageSaves) {
    setSaves(previous => ({ ...previous, [runKey]: update(previous[runKey] ?? emptySaves) }));
  }

  async function saveSignal(signal: LearningSignal) {
    const payload = JSON.stringify(signal);
    const key = `${runKey}:${payload}`;
    if (saving.current.has(key)) return;
    saving.current.add(key);
    updateSaves(current => ({
      pending: current.pending + 1,
      failed: current.failed.filter(event => JSON.stringify(event) !== payload),
    }));
    try {
      await submit(signal);
    } catch {
      updateSaves(current => ({ ...current, failed: [...current.failed, signal] }));
    } finally {
      saving.current.delete(key);
      updateSaves(current => ({ ...current, pending: current.pending - 1 }));
    }
  }

  const showMirror = stages.some(stage => stage.kind === 'scenario_duel') &&
    stages.some(stage => stage?.kind === 'spot_the_trap' || stage?.kind === 'asset_sort');
  const skipped = new Set(Array.from({ length: reviewStart }, (_, index) => index));
  const pendingScaffold = learnerLevel === 'novice'
    ? stages.slice(0, scaffoldLength).findIndex((_, index) => !(index in run.results)) : -1;
  const visitedThrough = pendingScaffold >= 0 ? Math.min(pendingScaffold, run.visitedThrough) : run.visitedThrough;
  const progress: StageProgress = {
    index: run.index,
    visitedThrough,
    total: stages.length + Number(showMirror),
    completed: new Set(Object.entries(run.results).flatMap(([index, result]) =>
      result.kind === 'degraded' ? [] : [Number(index)])),
    skipped,
    onChange: index => {
      if (index < reviewStart || index > visitedThrough) return;
      setRuns(previous => ({ ...previous, [scriptKey]: { ...previous[scriptKey], index } }));
    },
  };
  return {
    key: runKey,
    stages,
    signalContext: context,
    lesson,
    showMirror,
    learnerLevel,
    progress,
    run,
    reviewQuestion,
    closedBook: restartToken === undefined &&
      (!!reviewQuestion || (waitForReview && signalQuery.isFetching && (!signalState || signalState.review_status === 'scheduled'))),
    pitfalls: signalState?.pitfalls ?? [],
    interest,
    reviewDueAt: interest ? undefined : signalState?.review_due_at,
    reviewStatus: interest ? undefined : signalState?.review_status,
    submit,
    saveSignal,
    isSaving: pending > 0,
    saveFailed: failed.length > 0,
    retrySave() {
      for (const signal of failed) void saveSignal(signal);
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
            results: { ...current.results, [index]: result },
          },
        };
      });
    },
  };
}

export type StageFlow = NonNullable<ReturnType<typeof useProjectBlockStages>>;
