import { learningKey } from '@/lib/projectLearning';
import { useAuthStore } from '@/store/useAuthStore';
import { useCallback, useEffect, useRef } from 'react';
import { useIsMutating, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  atomMicroLessonMutationKey, atomMicroLessonQueryKey, generateAtomMicroLesson,
  getAtomMicroLesson, readyAtomMicroLesson,
} from '@/lib/knowledgeBuilderApi';
import { postStageSignal, type StageSignalContext } from '@/lib/stageSignals';
import type { AtomMicroLessonResponse, LearnerLevel, MicroLessonStyle } from '@/types/knowledgeBuilder';

const POLL_INTERVAL_MS = 1_500;
const POLL_TIMEOUT_MS = 75_000;

type CachedMicroLesson = AtomMicroLessonResponse & {
  pollingStartedAt?: number;
  previousLesson?: AtomMicroLessonResponse;
};

function trackGeneration(
  data: AtomMicroLessonResponse,
  previous: CachedMicroLesson | undefined,
  pollingStartedAt = Date.now(),
): CachedMicroLesson {
  if (data.status !== 'generating') return data;
  return {
    ...data,
    pollingStartedAt,
    previousLesson: previous?.previousLesson ?? readyAtomMicroLesson(previous),
  };
}

export function useAtomMicroLessonQuery(
  userId: number | undefined, buildId: string | undefined, atomId: number | undefined,
  level: LearnerLevel | undefined, style: MicroLessonStyle, enabled: boolean,
) {
  const client = useQueryClient();
  const queryKey = atomMicroLessonQueryKey(userId, buildId, atomId, level, style);
  const query = useQuery<CachedMicroLesson>({
    queryKey,
    enabled: enabled && buildId !== undefined && atomId !== undefined,
    staleTime: 60_000,
    queryFn: async ({ signal }) => {
      const state = client.getQueryState<CachedMicroLesson>(queryKey);
      const previous = state?.data;
      if (previous?.status === 'generating') {
        const result = await getAtomMicroLesson(buildId!, atomId!, signal, level, style, true);
        if (result.status === 'ready' || result.status === 'failed') return result;
        return trackGeneration(result.status === 'generating' ? result : previous, previous,
          previous.pollingStartedAt ?? state?.dataUpdatedAt);
      }
      return trackGeneration(await getAtomMicroLesson(buildId!, atomId!, signal, level, style), previous);
    },
    refetchInterval: ({ state }) => state.data?.status === 'generating' ? POLL_INTERVAL_MS : false,
  });
  const pollingStartedAt = query.data?.status === 'generating'
    ? query.data.pollingStartedAt ?? query.dataUpdatedAt : undefined;

  useEffect(() => {
    if (!enabled || pollingStartedAt === undefined) return;
    const key = atomMicroLessonQueryKey(userId, buildId, atomId, level, style);
    const timer = window.setTimeout(async () => {
      const state = client.getQueryState<CachedMicroLesson>(key);
      const pending = state?.data;
      if (pending?.status !== 'generating' || (pending.pollingStartedAt ?? state?.dataUpdatedAt) !== pollingStartedAt) return;
      await client.cancelQueries({ queryKey: key, exact: true });
      client.setQueryData<CachedMicroLesson>(key, current => current === pending ? {
        ...(pending.previousLesson ?? pending),
        previousLesson: undefined,
        pollingStartedAt: undefined,
        status: pending.previousLesson ? 'ready' : 'failed',
        error_message: '等待微课件生成超时，请重试。',
      } : current);
    }, Math.max(0, pollingStartedAt + POLL_TIMEOUT_MS - Date.now()));
    return () => window.clearTimeout(timer);
  }, [atomId, buildId, client, enabled, level, pollingStartedAt, style, userId]);

  return {
    data: query.data,
    lesson: query.data?.previousLesson ?? query.data,
    polling: pollingStartedAt !== undefined,
    isError: query.isError,
    isLoading: query.isLoading,
    isPending: query.isPending,
    refetch: query.refetch,
  };
}

export function useAtomMicroLessonGeneration(
  userId: number | undefined, buildId: string | undefined, atomId: number | undefined,
  level: LearnerLevel | undefined, style: MicroLessonStyle,
) {
  const client = useQueryClient();
  const mutationKey = atomMicroLessonMutationKey(userId, buildId, atomId, level, style);
  const mutationFilter = { mutationKey, exact: true };
  const generating = useIsMutating(mutationFilter) > 0;
  const { mutate, isIdle, isError } = useMutation({
    mutationKey,
    mutationFn: ({ buildId, atomId, regenerate }: { buildId: string; atomId: number; regenerate: boolean | 'restart' }) =>
      generateAtomMicroLesson(buildId, atomId, {
        regenerate: regenerate !== false, ...(regenerate === 'restart' && { restart: true }),
        style, ...(level && { learner_level: level }),
      }),
    onSuccess: async (data, variables) => {
      const queryKey = atomMicroLessonQueryKey(userId, variables.buildId, variables.atomId, level, style);
      await client.cancelQueries({ queryKey, exact: true });
      client.setQueryData<CachedMicroLesson>(queryKey, previous => trackGeneration(data, previous));
    },
  });

  const generate = useCallback((regenerate: boolean | 'restart') => {
    if (buildId === undefined || atomId === undefined) return;
    if (client.isMutating({ mutationKey: atomMicroLessonMutationKey(userId, buildId, atomId, level, style), exact: true })) return;
    mutate({ buildId, atomId, regenerate });
  }, [atomId, buildId, client, level, mutate, style, userId]);

  return { generating, generationIdle: isIdle, generationFailed: isError, generate };
}

export function useStartAtomMicroLesson(context: Partial<StageSignalContext>, visible: boolean, interest = false) {
  const client = useQueryClient();
  const userId = useAuthStore(state => state.user?.id);
  const { buildId, atomId, projectId, blockId, lessonVersion } = context;
  const started = useRef<string>(undefined);

  useEffect(() => {
    if (!visible || !buildId || atomId === undefined || !projectId || blockId === undefined || lessonVersion === undefined) return;
    const key = JSON.stringify([buildId, atomId, projectId, blockId, lessonVersion]);
    if (started.current === key) return;
    started.current = key;
    void postStageSignal({ buildId, atomId, projectId, blockId, lessonVersion }, { action: 'start' }).then(() => {
      if (interest) void client.invalidateQueries({ queryKey: learningKey(userId, projectId) });
    }).catch(() => {
      // Stage interactions also persist the atom's progress.
    });
  }, [atomId, blockId, buildId, client, interest, lessonVersion, projectId, userId, visible]);
}
