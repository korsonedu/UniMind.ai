import { useId, useRef, useState } from 'react';
import { skipToken, useQuery, useQueryClient } from '@tanstack/react-query';
import { t } from '@/i18n';
import api from '@/lib/api';
import { formatApiErrorToast } from '@/lib/apiError';
import { blockAssessment, ensureBlockProject } from '@/lib/knowledgeBuilderApi';
import type { LearningTask, ProjectLearning } from '@/lib/projectLearning';
import type { ArchivedStagePitfall } from '@/lib/stageSignals';
import type { PracticeQuestion, PracticeResult } from '@/pages/xiaoyu/visuals/PracticeQuizCard';
import { isActiveExamStatus } from '@/store/useExamActivityStore';
import { useAuthStore } from '@/store/useAuthStore';
import type { BlockAssessment, BlockAssessmentResponse, KnowledgeTreeBuildDetail, LearningBlock } from '@/types/knowledgeBuilder';

type Scope = {
  tree: Pick<KnowledgeTreeBuildDetail, 'id'>;
  block: LearningBlock;
  project?: ProjectLearning;
  projectId?: number | null;
  atomId?: number;
  skippedLearning?: boolean;
  retest?: boolean;
  enabled?: boolean;
};

function hasActiveBlockPath(project: ProjectLearning | undefined, scope: Scope, projectId: number | null) {
  if (!project || project.project_id !== projectId || project.status !== 'active' ||
    !project.plan.knowledge_path?.version_id || project.knowledge?.builder?.build_id !== scope.tree.id) return false;
  const node = project.knowledge.nodes.find(node => node.builder_block_ids?.includes(scope.block.id));
  return !!node && !!project.plan.stages?.some(stage => stage.knowledge_nodes?.includes(node.id));
}

type Run = {
  identity: string | null;
  entry: number;
  index?: number;
  examId?: number;
  snapshot?: BlockAssessmentResponse;
  finished?: boolean;
  pending?: boolean;
  error?: string;
  misses?: ArchivedStagePitfall[];
};

export type ZenAssessmentQuestion = {
  id: number;
  text: string;
  options: PracticeQuestion['options'];
  knowledgePoint?: string;
  responseType?: LearningTask['response_type'];
};

export type ZenAssessmentFeedback = {
  correct: boolean;
  userAnswer: string;
  correctAnswer: string;
  analysis: string;
  feedback?: string;
  examId: number;
  questionId?: number;
  position: number;
  misconceptionLabel?: string;
  projectId: number;
};

export type ZenAssessmentResult = {
  passed: boolean;
  accuracy: number | null;
  reviewDueAt: string | null;
  pitfallCount: number;
  skippedLearning: boolean;
  weakSpots: readonly { atomId: number; label: string }[];
};

export type ZenAssessmentView =
  | { status: 'loading' }
  | { status: 'error'; error: string; onRetry: () => void }
  | {
    status: 'question';
    question: ZenAssessmentQuestion;
    questionKey: string;
    feedback?: ZenAssessmentFeedback;
    pending: boolean;
    error?: string;
    last: boolean;
    onAnswer: (answer: string, assistance: string) => void;
    onNext: () => void;
  }
  | { status: 'complete'; result: ZenAssessmentResult };

function settlement(assessment: BlockAssessment, skippedLearning: boolean): ZenAssessmentResult {
  const missed = assessment.items.flatMap(item => {
    const score = item.task.summary;
    if (!score?.max_score || score.total_score >= score.max_score) return [];
    const ratio = score.total_score / score.max_score;
    return [{ item, ratio, failedCore: item.membership_type === 'core' && ratio < .75 }];
  });
  missed.sort((left, right) => Number(right.failedCore) - Number(left.failedCore) || left.ratio - right.ratio);
  const unique = new Map(missed.map(({ item }) => [item.atom_id, { atomId: item.atom_id, label: item.atom_name }]));
  return {
    passed: assessment.passed,
    accuracy: assessment.accuracy,
    reviewDueAt: assessment.review_due_at ?? null,
    pitfallCount: missed.length,
    skippedLearning,
    weakSpots: [...unique.values()].slice(0, 2),
  };
}

function answerFeedback(
  grade: PracticeResult['results'][number], examId: number, projectId: number,
): ZenAssessmentFeedback {
  return {
    correct: grade.is_correct,
    userAnswer: grade.user_answer ?? '',
    correctAnswer: grade.correct_answer,
    analysis: grade.analysis,
    feedback: grade.feedback,
    examId,
    questionId: grade.question_id ?? undefined,
    position: grade.position,
    misconceptionLabel: grade.misconception_label,
    projectId,
  };
}

export function useZenBlockAssessment(scope?: Scope) {
  const userId = useAuthStore(state => state.user?.id);
  const queryClient = useQueryClient();
  const hookId = useId();
  const sourceProjectId = scope?.projectId ?? scope?.project?.project_id ?? null;
  const active = !!scope && scope.enabled !== false;
  const identity = active ? JSON.stringify([userId, sourceProjectId, scope.tree.id, scope.block.id]) : null;
  const archiveKey = ['zen-assessment-pitfalls', userId, sourceProjectId, sourceProjectId === null ? scope?.tree.id : null];
  const archive = useQuery<ArchivedStagePitfall[]>({ queryKey: archiveKey, queryFn: skipToken });
  function keepArchive(response: BlockAssessmentResponse) {
    if (response.pitfalls) queryClient.setQueryData(archiveKey, response.pitfalls);
    return response;
  }
  const [run, setRun] = useState<Run>({ identity, entry: 0 });
  if (identity !== run.identity) setRun({ identity, entry: run.entry + 1 });

  const busy = useRef<number | null>(null);
  const updateRun = (changes: Partial<Run>) => {
    setRun(current => current.entry === run.entry ? { ...current, ...changes } : current);
  };
  const queryKey = ['zen-block-assessment', userId, hookId, run.entry];
  const start = useQuery({
    queryKey,
    enabled: active && identity === run.identity,
    retry: false,
    staleTime: Infinity,
    gcTime: 0,
    queryFn: async () => {
      const current = scope!;
      const { tree, block } = current;
      const projectId = sourceProjectId && hasActiveBlockPath(current.project, current, sourceProjectId)
        ? sourceProjectId
        : (await ensureBlockProject(tree.id, block.id, {
          project_id: sourceProjectId,
          atom_id: current.atomId,
          assessment_only: true,
        })).project_id;
      const response = await blockAssessment(tree.id, block.id, {
        project_id: projectId,
        action: 'generate',
        mode: 'objective',
        ...(current.retest ? { retest: true } : {}),
      });
      return { projectId, response: keepArchive(response) };
    },
  });
  const projectId = start.data?.projectId ?? null;
  const read = async () => keepArchive(await blockAssessment(scope!.tree.id, scope!.block.id, {
    project_id: projectId!,
    action: 'read',
  }));
  const preparation = useQuery({
    queryKey: [...queryKey, 'preparation'],
    enabled: active && !!projectId && start.data?.response.preparation?.status === 'pending',
    queryFn: read,
    retry: false,
    refetchOnWindowFocus: false,
    refetchInterval: query => query.state.data?.preparation?.status === 'pending' ? 1200 : false,
  });

  const response = run.snapshot ?? preparation.data ?? start.data?.response;
  const preparing = response?.preparation?.status === 'pending';
  const assessment = preparing ? null : response?.assessment;
  const total = assessment?.items.length ?? 0;
  const firstUnanswered = assessment?.items.findIndex(item => item.task.status !== 'completed') ?? -1;
  const index = run.index ?? Math.max(0, assessment?.complete ? total - 1 : firstUnanswered);
  const item = assessment?.items[index];
  const last = !!assessment && assessment.items.slice(index + 1).every(entry => entry.task.status === 'completed');
  const question = item?.task.payload.questions[0];
  const examId = run.examId ?? item?.task.exam_id;
  const grade = useQuery({
    queryKey: [...queryKey, 'exam', examId],
    enabled: active && !!examId && !run.finished && (!assessment?.complete || run.index !== undefined),
    retry: false,
    queryFn: async ({ signal }) => (await api.get<PracticeResult>(`/quizzes/exams/${examId}/`, { signal })).data,
    refetchInterval: query => query.state.data && isActiveExamStatus(query.state.data.status) ? 1000 : false,
  });
  const graded = grade.data?.results.find(result => result.position === 1 && result.status === 'graded');
  const feedback = !run.finished && graded && examId && projectId ? answerFeedback(graded, examId, projectId) : undefined;
  const gradeSnapshot = useQuery({
    queryKey: [...queryKey, 'recorded-grade', examId],
    enabled: active && !!feedback && !run.finished,
    queryFn: read,
    retry: false,
    staleTime: Infinity,
    refetchInterval: query => query.state.data?.assessment?.items[index]?.task.status === 'processing' ? 500 : false,
  });
  const recordingGrade = !!feedback && (
    (!!grade.data && isActiveExamStatus(grade.data.status)) ||
    gradeSnapshot.data?.assessment?.items[index]?.task.status === 'processing'
  );
  const currentMiss = feedback && !feedback.correct && item ? {
    id: -feedback.examId,
    title: feedback.misconceptionLabel || item.atom_name,
    body: feedback.analysis || feedback.correctAnswer,
  } : undefined;
  const localMisses = [...(run.misses ?? []), ...(currentMiss ? [currentMiss] : [])];
  const archivedPitfalls = archive.data;
  const awaitingArchive = !!currentMiss && !gradeSnapshot.data?.pitfalls;
  const pitfalls = archivedPitfalls
    ? [...archivedPitfalls, ...(awaitingArchive && currentMiss ? [currentMiss] : [])]
    : localMisses;

  function retry() {
    setRun(current => ({ identity, entry: current.entry + 1 }));
  }

  async function submit(answer: string, assistance: string) {
    if (!answer.trim() || !item || !question || !projectId || examId || busy.current === run.entry) return;
    busy.current = run.entry;
    updateRun({ index, pending: true, error: undefined });
    try {
      const { data } = await api.post<{ exam_id: number }>('/quizzes/submit-exam/', {
        submission_id: item.task.payload.practice_id,
        learning_task_id: item.task.id,
        assistance,
        answers: [{ question_id: question.id, answer }],
      });
      if (!Number.isInteger(data.exam_id) || data.exam_id <= 0) {
        throw new Error(t('未收到练习结果编号，请重试提交。'));
      }
      updateRun({ examId: data.exam_id });
    } catch (failure) {
      // The original task may already have an exam if the submission response was interrupted.
      try {
        const saved = await read();
        const recovered = saved.assessment?.items.find(candidate => candidate.task.id === item.task.id)?.task.exam_id;
        if (recovered) updateRun({ examId: recovered });
        else updateRun({ error: formatApiErrorToast(failure, '提交失败，请重试。') });
      } catch {
        updateRun({ error: formatApiErrorToast(failure, '提交失败，请重试。') });
      }
    } finally {
      if (busy.current === run.entry) busy.current = null;
      updateRun({ pending: false });
    }
  }

  async function next() {
    if (!assessment || !feedback || busy.current === run.entry) return;
    busy.current = run.entry;
    updateRun({ pending: true, error: undefined });
    try {
      const snapshot = await queryClient.fetchQuery({
        queryKey: [...queryKey, 'recorded-grade', examId],
        queryFn: read,
        staleTime: Infinity,
        retry: false,
      });
      const latest = snapshot.assessment;
      if (!latest || latest.id !== assessment.id) throw new Error(t('本块检测已更新，请重新打开。'));
      const nextIndex = latest.items.findIndex(entry => entry.task.status !== 'completed');
      if (!latest.complete && nextIndex <= index) throw new Error(t('结算尚未同步，请再试一次。'));
      updateRun({
        snapshot,
        index: latest.complete ? total - 1 : nextIndex,
        examId: undefined,
        misses: localMisses,
        finished: latest.complete,
      });
    } catch (failure) {
      void queryClient.invalidateQueries({ queryKey: [...queryKey, 'recorded-grade', examId], exact: true });
      updateRun({ error: formatApiErrorToast(failure, '暂时无法保存本题结果，请重试。') });
    } finally {
      if (busy.current === run.entry) busy.current = null;
      updateRun({ pending: false });
    }
  }

  async function retryGrading() {
    if (!examId || busy.current === run.entry) return;
    busy.current = run.entry;
    updateRun({ pending: true, error: undefined });
    try {
      if (grade.data && !isActiveExamStatus(grade.data.status)) {
        await api.post(`/quizzes/exams/${examId}/retry/`);
      }
      await grade.refetch();
    } catch (failure) {
      updateRun({ error: formatApiErrorToast(failure, '本题暂时无法完成批改。') });
    } finally {
      if (busy.current === run.entry) busy.current = null;
      updateRun({ pending: false });
    }
  }

  let view: ZenAssessmentView = { status: 'loading' };
  if (start.error || preparation.error) {
    view = { status: 'error', error: formatApiErrorToast(start.error ?? preparation.error), onRetry: retry };
  } else if (response?.preparation?.status === 'failed') {
    view = { status: 'error', error: response.preparation.error || t('暂时无法准备检测题。'), onRetry: retry };
  } else if (assessment?.complete && (run.finished || run.index === undefined)) {
    view = { status: 'complete', result: settlement(assessment, !!scope?.skippedLearning) };
  } else if (response && !preparing && (!item || !question || item.task.status === 'unavailable')) {
    view = { status: 'error', error: t('当前知识块暂时没有可作答的题目。'), onRetry: retry };
  } else if (grade.error || (examId && grade.data && !feedback && !isActiveExamStatus(grade.data.status))) {
    view = {
      status: 'error',
      error: run.error ?? (grade.error ? formatApiErrorToast(grade.error) : t('本题暂时无法完成批改。')),
      onRetry: () => void retryGrading(),
    };
  } else if (item && question) {
    view = {
      status: 'question',
      questionKey: item.task.id,
      question: {
        id: question.id,
        text: question.text,
        options: question.options,
        knowledgePoint: item.atom_name,
        responseType: item.task.response_type,
      },
      feedback,
      pending: !!run.pending || recordingGrade || (!!examId && !feedback),
      error: run.error,
      last,
      onAnswer: (answer, assistance) => void submit(answer, assistance),
      onNext: () => void next(),
    };
  }
  return { view: active ? view : { status: 'loading' } as const, index, total, pitfalls, projectId };
}
