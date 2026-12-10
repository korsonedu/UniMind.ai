import { useEffect, useMemo, useRef, useState } from 'react';
import { ApiError, type ApiClient } from './api';
import {
  requestVideoRescue, type VideoRescueLesson, type VideoRescueMode,
} from './videoRescueApi';
import { saveVideoRescueNote } from './videoRescueNotes';
import {
  sendTabMessage, TIMELINE_MARK_CONQUERED, VIDEO_COLLECT_RESCUE_TRANSCRIPT,
  VIDEO_GET_PLAYBACK, VIDEO_PAUSE, VIDEO_RESUME,
} from '../shared/bridge';
import type { ActiveVideoDescriptor } from '../shared/types';

const WINDOW_SECONDS = 300;
const MAX_TRANSCRIPT_CHARACTERS = 3500;
const PLAYBACK_POLL_MS = 1000;

export interface UseVideoRescueOptions {
  video: ActiveVideoDescriptor | null;
  tabId: number | undefined;
  api: ApiClient;
  projectId: number | null;
  onAuthError?: (error: unknown) => void;
}

interface RescueAttempt {
  controller: AbortController;
  video: ActiveVideoDescriptor;
  seconds: number | null;
  lesson: VideoRescueLesson | null;
  loading: boolean;
  resuming: boolean;
  playbackResumed: boolean;
  restorePlaybackOnAuthError: boolean;
  marked: boolean;
  saving: boolean;
  saved: boolean;
}

interface RescueScope {
  attempt: RescueAttempt | null;
  bookmarking: boolean;
  playbackRevision: number;
}

const initialView = {
  mode: 'full' as VideoRescueMode,
  rangeLabel: '',
  lesson: null as VideoRescueLesson | null,
  loading: false,
  error: '',
  bookmarkError: '',
  notice: '',
  paused: false,
  transcriptUnavailable: false,
  resuming: false,
  resumed: false,
  saving: false,
  saved: false,
  bookmarking: false,
};

interface PlaybackStatus {
  scope: RescueScope;
  seconds: number | null;
  conqueredCount: number;
}

function formatTime(seconds: number): string {
  const time = Math.floor(seconds);
  const hours = Math.floor(time / 3600);
  const minutes = String(Math.floor(time % 3600 / 60)).padStart(2, '0');
  const remainder = String(time % 60).padStart(2, '0');
  return hours ? `${hours}:${minutes}:${remainder}` : `${minutes}:${remainder}`;
}

function formatRange(seconds: number): string {
  return `${formatTime(Math.max(0, seconds - WINDOW_SECONDS))} – ${formatTime(seconds)}`;
}

export function useVideoRescue({ video, tabId, api, projectId, onAuthError }: UseVideoRescueOptions) {
  const videoKey = video?.video_key;
  const scope = useMemo<RescueScope>(() => ({
    attempt: null, bookmarking: false, playbackRevision: 0,
  }), [tabId, videoKey, api]);
  const currentScope = useRef<RescueScope | null>(scope);
  currentScope.current = scope;
  const [viewState, setViewState] = useState({ scope, value: initialView });
  const [status, setStatus] = useState<PlaybackStatus | null>(null);
  const { bookmarkError, ...view } = viewState.scope === scope ? viewState.value : initialView;
  const latestSeconds = status?.scope === scope ? status.seconds : null;
  const conqueredCount = status?.scope === scope ? status.conqueredCount : 0;

  function patch(value: Partial<typeof initialView>) {
    if (currentScope.current !== scope) return;
    setViewState(previous => ({
      scope,
      value: { ...(previous.scope === scope ? previous.value : initialView), ...value },
    }));
  }

  function isCurrent(attempt: RescueAttempt): boolean {
    return currentScope.current === scope && scope.attempt === attempt && !attempt.controller.signal.aborted;
  }

  function updatePlaybackStatus(value: Partial<Omit<PlaybackStatus, 'scope'>>) {
    scope.playbackRevision++;
    setStatus(previous => ({
      ...(previous?.scope === scope ? previous : { scope, seconds: null, conqueredCount: 0 }),
      ...value,
    }));
  }

  function reportFailure(attempt: RescueAttempt, error: unknown, fallback: string) {
    if (!isCurrent(attempt)) return;
    patch({ error: error instanceof ApiError ? error.message : fallback });
    if (!(error instanceof ApiError) || error.status !== 401 || !onAuthError) return;
    // A sign-in reset unmounts the recovery button. Restore only a playback that rescue interrupted.
    if (attempt.restorePlaybackOnAuthError && !attempt.playbackResumed && tabId !== undefined) {
      void sendTabMessage(tabId, VIDEO_RESUME, { videoKey: attempt.video.video_key }).catch(() => undefined);
    }
    onAuthError(error);
  }

  useEffect(() => {
    currentScope.current = scope;
    let active = true;
    let pending = false;
    async function updatePosition(id: number, key: string) {
      if (pending) return;
      pending = true;
      const revision = scope.playbackRevision;
      try {
        const state = await sendTabMessage(id, VIDEO_GET_PLAYBACK, { videoKey: key });
        if (!active || currentScope.current !== scope || revision !== scope.playbackRevision || !state) return;
        const seconds = Math.floor(state.currentTime);
        const { conqueredCount } = state;
        setStatus(previous => previous?.scope === scope && previous.seconds === seconds && previous.conqueredCount === conqueredCount
          ? previous : { scope, seconds, conqueredCount });
      } catch {
        // The video route can appear before its player or bridge is ready.
      } finally { pending = false; }
    }

    let timer: ReturnType<typeof setInterval> | undefined;
    if (tabId !== undefined && videoKey) {
      void updatePosition(tabId, videoKey);
      timer = setInterval(() => { void updatePosition(tabId, videoKey); }, PLAYBACK_POLL_MS);
    }
    return () => {
      active = false;
      clearInterval(timer);
      scope.attempt?.controller.abort();
      if (currentScope.current === scope) currentScope.current = null;
    };
  }, [scope, tabId, videoKey]);

  async function start(mode: VideoRescueMode) {
    if (tabId === undefined || !video || currentScope.current !== scope || scope.bookmarking) return;
    const previous = scope.attempt;
    if (previous?.loading || previous?.resuming || previous?.saving) return;
    previous?.controller.abort();
    const attempt: RescueAttempt = {
      controller: new AbortController(), video, seconds: null, lesson: null,
      loading: true, resuming: false, playbackResumed: false,
      restorePlaybackOnAuthError: !!previous?.restorePlaybackOnAuthError && !previous.playbackResumed,
      marked: false, saving: false, saved: false,
    };
    scope.attempt = attempt;
    const playbackWasPaused = view.paused;
    patch({
      ...initialView, mode, loading: true, paused: playbackWasPaused,
      rangeLabel: latestSeconds === null ? '' : formatRange(latestSeconds),
    });
    try {
      const playback = await sendTabMessage(tabId, VIDEO_PAUSE, { videoKey: video.video_key }).catch(() => null);
      if (!isCurrent(attempt)) return;
      if (!playback?.ok) {
        patch({ error: '暂时无法暂停当前视频，请等播放器加载后重试。' });
        return;
      }

      const seconds = playback.currentTime;
      const endSec = Math.floor(seconds);
      const startSec = Math.max(0, endSec - WINDOW_SECONDS);
      attempt.seconds = seconds;
      if (playback.wasPaused === false) attempt.restorePlaybackOnAuthError = true;
      patch({ paused: true, rangeLabel: formatRange(seconds) });
      updatePlaybackStatus({ seconds: endSec });
      const captured = await sendTabMessage(tabId, VIDEO_COLLECT_RESCUE_TRANSCRIPT, {
        videoKey: video.video_key, seconds,
      }).catch(() => null);
      if (!isCurrent(attempt)) return;
      if (!captured) {
        patch({ error: '暂时无法读取当前视频的字幕，请重试。' });
        return;
      }

      const text = captured.segments.map(cue => cue.text).join('\n').trim();
      if (!text) {
        patch({
          transcriptUnavailable: true,
          error: '这段暂未采集到字幕。可以打开播放器字幕后重试，或用下方对话继续提问。',
        });
        return;
      }
      const lesson = await requestVideoRescue(api, {
        video_title: video.title, video_url: video.url, video_key: video.video_key,
        start_sec: startSec, end_sec: endSec, transcript_window: Array.from(text).slice(-MAX_TRANSCRIPT_CHARACTERS).join(''),
        mode, project_id: projectId,
      }, attempt.controller.signal);
      if (!isCurrent(attempt)) return;
      attempt.lesson = lesson;
      patch({ lesson });
    } catch (error) {
      reportFailure(attempt, error, '微课暂时无法生成，请重试。');
    } finally {
      attempt.loading = false;
      if (isCurrent(attempt)) patch({ loading: false });
    }
  }

  async function resume(conquered: boolean) {
    const attempt = scope.attempt;
    if (tabId === undefined || !attempt || !isCurrent(attempt) || attempt.loading || attempt.resuming) return;
    const { lesson, seconds } = attempt;
    if (conquered && (!lesson || seconds === null || attempt.marked)) return;
    if (!conquered && attempt.playbackResumed) return;
    const videoKey = attempt.video.video_key;
    attempt.resuming = true;
    patch({ resuming: true, bookmarkError: '', ...(conquered && { error: '' }) });
    try {
      if (!attempt.playbackResumed) {
        const playback = await sendTabMessage(tabId, VIDEO_RESUME, { videoKey }).catch(() => null);
        if (!isCurrent(attempt)) return;
        if (!playback?.ok) {
          patch({ error: '暂时无法恢复播放，可以在播放器上继续。' });
          return;
        }
        attempt.playbackResumed = true;
        patch({ paused: false });
      }
      if (conquered && lesson && seconds !== null) {
        const marker = await sendTabMessage(tabId, TIMELINE_MARK_CONQUERED, {
          videoKey, seconds, conceptTitle: lesson.concept_title,
        }).catch(() => null);
        if (!isCurrent(attempt)) return;
        if (!marker?.ok) {
          patch({ error: '视频已继续播放，进度条暂时无法标记。可以再点一次重试。' });
          return;
        }
        attempt.marked = true;
        updatePlaybackStatus({ conqueredCount: marker.conqueredCount });
        patch({ resumed: true });
      }
    } finally {
      attempt.resuming = false;
      if (isCurrent(attempt)) patch({ resuming: false });
    }
  }

  async function save() {
    const attempt = scope.attempt;
    if (!attempt || !isCurrent(attempt) || attempt.saving || attempt.saved) return;
    const { lesson, seconds } = attempt;
    if (!lesson || seconds === null) return;
    attempt.saving = true;
    patch({ saving: true, error: '', bookmarkError: '' });
    try {
      await saveVideoRescueNote(api, {
        video: attempt.video, seconds, projectId,
        conceptTitle: lesson.concept_title, summaryMarkdown: lesson.summary_markdown,
      }, attempt.controller.signal);
      if (!isCurrent(attempt)) return;
      attempt.saved = true;
      patch({ saved: true });
    } catch (error) {
      reportFailure(attempt, error, '微课暂时无法收入 UniMind，请重试。');
    } finally {
      attempt.saving = false;
      if (isCurrent(attempt)) patch({ saving: false });
    }
  }

  async function bookmark() {
    if (tabId === undefined || !videoKey || currentScope.current !== scope || scope.bookmarking) return;
    scope.bookmarking = true;
    patch({ bookmarking: true, notice: '', bookmarkError: '' });
    try {
      const playback = await sendTabMessage(tabId, VIDEO_GET_PLAYBACK, { videoKey }).catch(() => null);
      if (currentScope.current !== scope) return;
      if (!playback) {
        patch({ bookmarkError: '暂时无法读取当前播放时间，请重试。' });
        return;
      }
      const marker = await sendTabMessage(tabId, TIMELINE_MARK_CONQUERED, {
        videoKey, seconds: playback.currentTime, conceptTitle: '稍后复习', kind: 'bookmark',
      }).catch(() => null);
      if (currentScope.current !== scope) return;
      if (!marker?.ok) {
        patch({ bookmarkError: '暂时无法标记当前时间，请重试。' });
        return;
      }
      updatePlaybackStatus({ conqueredCount: marker.conqueredCount });
      patch({ notice: `已标记 ${formatTime(playback.currentTime)}` });
    } finally {
      scope.bookmarking = false;
      patch({ bookmarking: false });
    }
  }

  return {
    ...view, error: [view.error, bookmarkError].filter(Boolean).join(' '), conqueredCount,
    positionLabel: latestSeconds === null ? '--:--' : formatTime(latestSeconds),
    start, resume, save, bookmark,
  };
}

export type VideoRescueState = ReturnType<typeof useVideoRescue>;
export type { VideoRescueMode };
