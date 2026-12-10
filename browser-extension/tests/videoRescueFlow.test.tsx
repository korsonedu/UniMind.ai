// @vitest-environment jsdom
import { act, cleanup, renderHook, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { createApiClient } from '../src/lib/api';
import { useVideoRescue } from '../src/lib/useVideoRescue';
import {
  TIMELINE_MARK_CONQUERED, VIDEO_COLLECT_RESCUE_TRANSCRIPT, VIDEO_GET_PLAYBACK, VIDEO_PAUSE, VIDEO_RESUME,
  type BridgeMessage,
} from '../src/shared/bridge';
import type { ActiveVideoDescriptor, TranscriptSegmentItem } from '../src/shared/types';

const video: ActiveVideoDescriptor = {
  platform: 'bilibili', external_id: 'BVfixture', part: 2, video_key: 'bilibili:BVfixture:p2',
  url: 'https://www.bilibili.com/video/BVfixture?p=2', title: '折现课第二节', has_native_subtitle: true,
};
const otherVideo = { ...video, part: 3, video_key: 'bilibili:BVfixture:p3', url: 'https://www.bilibili.com/video/BVfixture?p=3' };
const lesson = {
  range_label: '29:18 – 34:18',
  concept_title: '同一笔钱不能直接比',
  analogy: '把明年的购物券换算成今天能买多少东西。换算到同一天之后，再比较两张券。',
  flow_steps: ['确定日期', '换算价值', '比较结果'],
  quick_check: {
    question: '两笔钱在不同时间到账时，应该先做什么？',
    options: [
      { key: 'A', text: '换算到同一天', is_correct: true, nudge: '先统一比较的日期。' },
      { key: 'B', text: '直接比金额', is_correct: false, nudge: '金额相同，到账日期也可能影响价值。' },
    ],
  },
  summary_markdown: '## 折现\n把不同时点到账的金额换算到同一日期。',
};
const cues = [
  { start_time: 1780, end_time: 1782, text: '确定要把金额换算到哪一天。' },
  { start_time: 2040, end_time: 2050, text: '比较换算后的金额。' },
];
const tabId = 41;
const projectId = 23;
const api = createApiClient({ serverOrigin: 'https://example.org', token: 'fixture-token' });

interface BrowserFixtureOptions {
  currentTime?: number;
  segments?: TranscriptSegmentItem[];
  markedSeconds?: number[];
  wasPaused?: boolean;
  pauseResult?: Promise<{ ok: true; currentTime: number; wasPaused: boolean }>;
  response?: () => Promise<Response>;
}

function json(data: unknown, status = 200): Response {
  return new Response(JSON.stringify(data), { status });
}

function stubBrowser({ currentTime = 2058, segments = cues, markedSeconds = [], wasPaused = false, pauseResult, response }: BrowserFixtureOptions = {}) {
  const conquered = new Set(markedSeconds);
  const sendMessage = vi.fn(async (_tab: number, message: BridgeMessage) => {
    switch (message.type) {
      case VIDEO_GET_PLAYBACK: return { currentTime: currentTime + 1, paused: wasPaused, conqueredCount: conquered.size };
      case VIDEO_PAUSE: return pauseResult ?? { ok: true, currentTime, wasPaused };
      case VIDEO_COLLECT_RESCUE_TRANSCRIPT: return { segments };
      case VIDEO_RESUME: return { ok: true };
      case TIMELINE_MARK_CONQUERED:
        if (message.payload.kind !== 'bookmark') conquered.add(Math.floor(message.payload.seconds));
        return { ok: true, conqueredCount: conquered.size };
      default: throw new Error(`Unexpected bridge message: ${message.type}`);
    }
  });
  const fetch = vi.fn(async (url: string, request: RequestInit) => {
    expect(request.method).toBe('POST');
    expect(new Headers(request.headers).get('Authorization')).toBe('Token fixture-token');
    switch (new URL(url).pathname) {
      case '/api/ai/video-rescue/': return response ? response() : json(lesson);
      case '/api/ai/projects/24/notes/': return json({ id: 4 }, 201);
      case '/api/notes/items/': return json({ id: 3 }, 201);
      default: return json({ detail: `Unexpected request: ${url}` }, 404);
    }
  });
  vi.stubGlobal('chrome', { tabs: { sendMessage } });
  vi.stubGlobal('fetch', fetch);
  return { sendMessage, fetch };
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it('先暂停播放器，再用实际暂停位置截取最近五分钟并请求微课', async () => {
  const pause = Promise.withResolvers<{ ok: true; currentTime: number; wasPaused: boolean }>();
  const { sendMessage, fetch } = stubBrowser({ pauseResult: pause.promise });
  const { result } = renderHook(() => useVideoRescue({ video, tabId, api, projectId }));
  let starting: Promise<void> | void;

  act(() => { starting = result.current.start('full'); });
  expect(sendMessage).toHaveBeenCalledWith(tabId, { type: VIDEO_PAUSE, payload: { videoKey: video.video_key } });
  expect(sendMessage.mock.calls.some(([, message]) => message.type === VIDEO_COLLECT_RESCUE_TRANSCRIPT)).toBe(false);
  expect(fetch).toHaveBeenCalledTimes(0);

  await act(async () => {
    pause.resolve({ ok: true, currentTime: 2058, wasPaused: false });
    await starting;
  });
  expect(sendMessage).toHaveBeenCalledWith(tabId, {
    type: VIDEO_COLLECT_RESCUE_TRANSCRIPT, payload: { videoKey: video.video_key, seconds: 2058 },
  });
  expect(fetch).toHaveBeenCalledTimes(1);
  const [url, request] = fetch.mock.calls[0]!;
  expect(new URL(url).pathname).toBe('/api/ai/video-rescue/');
  const body = JSON.parse(String(request.body));
  expect(body).toMatchObject({
    video_title: video.title, video_url: video.url, video_key: video.video_key,
    start_sec: 1758, end_sec: 2058, mode: 'full', project_id: projectId,
  });
  for (const cue of cues) expect(body.transcript_window).toContain(cue.text);
  expect(result.current.lesson).toEqual(lesson);
});

it('防坑题模式在视频开头从零截取，并且只发一次生成请求', async () => {
  const earlyCue = { start_time: 5, end_time: 10, text: '先确认折现的日期。' };
  const { fetch } = stubBrowser({ currentTime: 59, segments: [earlyCue] });
  const { result } = renderHook(() => useVideoRescue({ video, tabId, api, projectId: null }));

  await act(async () => {
    await result.current.start('quiz_only');
  });

  expect(fetch).toHaveBeenCalledTimes(1);
  expect(JSON.parse(String(fetch.mock.calls[0]![1].body))).toMatchObject({
    start_sec: 0, end_sec: 59, mode: 'quiz_only',
  });
  expect(result.current.mode).toBe('quiz_only');
  expect(result.current.lesson?.quick_check).toEqual(lesson.quick_check);
});

it.each([
  { transition: '切换视频', next: { video: otherVideo, tabId } },
  { transition: '切换标签页', next: { video, tabId: tabId + 1 } },
])('$transition 后旧视频的模型响应不会写入侧栏', async ({ next }) => {
  const response = Promise.withResolvers<Response>();
  const { fetch } = stubBrowser({ response: () => response.promise });
  const { result, rerender } = renderHook(current => useVideoRescue({ ...current, api, projectId }), {
    initialProps: { video, tabId },
  });
  let starting: Promise<void> | void;

  act(() => { starting = result.current.start('full'); });
  await waitFor(() => expect(fetch).toHaveBeenCalledTimes(1));
  expect(result.current.rangeLabel).toBe('29:18 – 34:18');
  expect(result.current.loading).toBe(true);
  const signal = fetch.mock.calls[0]![1].signal;
  rerender(next);
  expect(signal?.aborted).toBe(true);
  await act(async () => {
    response.resolve(json(lesson));
    await starting;
  });

  expect(result.current.lesson).toBeNull();
  expect(result.current.loading).toBe(false);
  expect(result.current.conqueredCount).toBe(0);
});

it('当前窗口没有字幕时显示提示，恢复播放不会打攻克标记', async () => {
  const { sendMessage, fetch } = stubBrowser({ segments: [] });
  const { result } = renderHook(() => useVideoRescue({ video, tabId, api, projectId }));

  await act(async () => {
    await result.current.start('full');
  });
  expect(result.current.error).toMatch(/字幕/);
  expect(result.current.paused).toBe(true);
  expect(fetch).toHaveBeenCalledTimes(0);

  await act(async () => {
    await result.current.resume(false);
  });
  expect(sendMessage).toHaveBeenCalledWith(tabId, { type: VIDEO_RESUME, payload: { videoKey: video.video_key } });
  expect(sendMessage.mock.calls.some(([, message]) => message.type === TIMELINE_MARK_CONQUERED)).toBe(false);
  expect(result.current.conqueredCount).toBe(0);
});

it('继续播放将攻克点打在暂停位置，收藏使用此位置和最新选择的项目', async () => {
  const { sendMessage, fetch } = stubBrowser();
  const { result, rerender } = renderHook(selected => useVideoRescue({ video, tabId, api, projectId: selected }), {
    initialProps: projectId as number | null,
  });

  await act(async () => {
    await result.current.start('full');
  });
  await act(async () => {
    await result.current.resume(true);
  });
  expect(sendMessage).toHaveBeenCalledWith(tabId, { type: VIDEO_RESUME, payload: { videoKey: video.video_key } });
  expect(sendMessage).toHaveBeenCalledWith(tabId, expect.objectContaining({
    type: TIMELINE_MARK_CONQUERED, payload: expect.objectContaining({
      videoKey: video.video_key, seconds: 2058, conceptTitle: lesson.concept_title,
    }),
  }));
  expect(result.current.conqueredCount).toBe(1);

  rerender(24);
  await act(async () => {
    await result.current.save();
  });
  expect(result.current.saved).toBe(true);
  const [url, request] = fetch.mock.calls[1]!;
  expect(new URL(url).pathname).toBe('/api/ai/projects/24/notes/');
  expect(JSON.parse(String(request.body))).toEqual({
    title: lesson.concept_title,
    content: `${lesson.summary_markdown}\n\n[回到视频 34:18](https://www.bilibili.com/video/BVfixture?p=2&t=2058)`,
  });

  await act(async () => {
    await result.current.resume(true);
    await result.current.save();
  });
  expect(fetch).toHaveBeenCalledTimes(2);
  expect(sendMessage.mock.calls.filter(([, message]) => message.type === TIMELINE_MARK_CONQUERED)).toHaveLength(1);
  expect(result.current.conqueredCount).toBe(1);
});

it('仅标记时间戳使用当时的播放位置，且不暂停、不算作攻克', async () => {
  const { sendMessage, fetch } = stubBrowser();
  const { result } = renderHook(() => useVideoRescue({ video, tabId, api, projectId }));

  await act(async () => {
    await result.current.bookmark();
  });

  expect(sendMessage).toHaveBeenCalledWith(tabId, expect.objectContaining({
    type: TIMELINE_MARK_CONQUERED, payload: expect.objectContaining({
      videoKey: video.video_key, seconds: 2059, kind: 'bookmark',
    }),
  }));
  expect(sendMessage.mock.calls.some(([, message]) => message.type === VIDEO_PAUSE || message.type === VIDEO_RESUME)).toBe(false);
  expect(fetch).toHaveBeenCalledTimes(0);
  expect(result.current.conqueredCount).toBe(0);
});

it('重开侧栏时显示播放器当前已有的攻克数', async () => {
  stubBrowser({ markedSeconds: [1840, 1985] });
  const { result } = renderHook(() => useVideoRescue({ video, tabId, api, projectId }));
  await waitFor(() => expect(result.current.conqueredCount).toBe(2));
});

it.each([
  { initial: '原来在播放', wasPaused: false, resumes: 1 },
  { initial: '原来已暂停', wasPaused: true, resumes: 0 },
])('登录过期时恢复播放前的状态（$initial）', async ({ wasPaused, resumes }) => {
  const { sendMessage } = stubBrowser({
    wasPaused, response: async () => json({ detail: '登录已过期，请重新登录。' }, 401),
  });
  const onAuthError = vi.fn();
  const { result } = renderHook(() => useVideoRescue({ video, tabId, api, projectId, onAuthError }));

  await act(async () => {
    await result.current.start('full');
  });

  expect(onAuthError).toHaveBeenCalledWith(expect.objectContaining({ status: 401 }));
  expect(sendMessage.mock.calls.filter(([, message]) => message.type === VIDEO_RESUME)).toHaveLength(resumes);
});
