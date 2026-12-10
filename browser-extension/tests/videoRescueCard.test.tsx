// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { VideoRescueCard } from '../src/components/VideoRescueCard';
import { createApiClient } from '../src/lib/api';
import { useVideoRescue } from '../src/lib/useVideoRescue';
import type { VideoRescueLesson } from '../src/lib/videoRescueApi';
import type { ActiveVideoDescriptor } from '../src/shared/types';

vi.mock('../src/lib/useVideoRescue', () => ({ useVideoRescue: vi.fn() }));

const video: ActiveVideoDescriptor = {
  platform: 'bilibili',
  external_id: 'BVfixture',
  part: 2,
  video_key: 'bilibili:BVfixture:p2',
  url: 'https://www.bilibili.com/video/BVfixture?p=2',
  title: '边想边查',
};

const lesson: VideoRescueLesson = {
  range_label: '29:18 – 34:18',
  concept_title: '边想边查，才有依据',
  analogy: '像去超市买菜，先想缺什么，再查货架，最后按找到的东西改菜单。',
  flow_steps: ['想清楚查什么', '去查事实', '根据结果调整'],
  quick_check: {
    question: '只在脑子里想，最容易踩什么坑？',
    options: [
      { key: 'A', text: '靠脑补填上缺失的事实', is_correct: true, nudge: '有真实结果，下一步推理才有依据。' },
      { key: 'B', text: '反复调用外部工具', is_correct: false, nudge: '只在脑子里想时，没有调用外部工具。' },
    ],
  },
  summary_markdown: '先想清楚要查什么，再用查到的事实修正下一步。',
};

const props = {
  video,
  tabId: 12,
  api: createApiClient({ serverOrigin: 'http://localhost:8000', token: 'fixture-token' }),
  projectId: 17,
  onAuthError: vi.fn(),
};

function rescueState() {
  return {
    positionLabel: '34:18',
    rangeLabel: lesson.range_label,
    mode: 'full' as const,
    lesson: null,
    loading: false,
    error: '',
    notice: '',
    transcriptUnavailable: false,
    paused: false,
    resuming: false,
    resumed: false,
    saving: false,
    saved: false,
    bookmarking: false,
    conqueredCount: 0,
    start: vi.fn(),
    resume: vi.fn(),
    save: vi.fn(),
    bookmark: vi.fn(),
  };
}

afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

it('显示两幕微课，答错可重选，答对后可以继续播放和收录', () => {
  const state = rescueState();
  vi.mocked(useVideoRescue).mockReturnValue(state);
  const view = render(<VideoRescueCard {...props} />);

  expect(screen.getByText(/字幕同步中 34:18/)).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: /刚才这 5 分钟没听懂，帮我拆开讲/ }));
  expect(state.start).toHaveBeenCalledWith('full');

  vi.mocked(useVideoRescue).mockReturnValue({ ...state, loading: true, paused: true });
  view.rerender(<VideoRescueCard {...props} />);
  expect(screen.getByText('正在抓取 29:18 – 34:18 字幕并拆解为微课…')).toBeTruthy();

  vi.mocked(useVideoRescue).mockReturnValue({ ...state, lesson, paused: true });
  view.rerender(<VideoRescueCard {...props} />);
  expect(screen.getByText(/第 1 幕 · 30 秒大白话拆解/)).toBeTruthy();
  expect(screen.getByRole('heading', { name: lesson.concept_title })).toBeTruthy();
  expect(screen.getByText(lesson.analogy)).toBeTruthy();
  for (const step of lesson.flow_steps) expect(screen.getByText(step)).toBeTruthy();
  expect(screen.getByText(/第 2 幕 · 5 秒防坑确认/)).toBeTruthy();
  expect(screen.getByRole('heading', { name: lesson.quick_check.question })).toBeTruthy();
  expect(screen.queryByRole('button', { name: /听懂了，继续播视频/ })).toBeNull();

  const [correct, incorrect] = lesson.quick_check.options;
  const incorrectButton = screen.getByRole('button', { name: new RegExp(incorrect.text) });
  fireEvent.click(incorrectButton);
  expect(incorrectButton.getAttribute('aria-pressed')).toBe('true');
  expect(screen.getByText(incorrect.nudge)).toBeTruthy();
  expect(screen.queryByRole('button', { name: /收入我的 UniMind/ })).toBeNull();

  fireEvent.click(screen.getByRole('button', { name: new RegExp(correct.text) }));
  expect(incorrectButton.getAttribute('aria-pressed')).toBe('false');
  expect(screen.queryByText(incorrect.nudge)).toBeNull();
  expect(screen.getByText(correct.nudge)).toBeTruthy();
  expect(screen.getByText(/这 5 分钟彻底打通！/)).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: /听懂了，继续播视频/ }));
  expect(state.resume).toHaveBeenCalledWith(true);
  fireEvent.click(screen.getByRole('button', { name: /收入我的 UniMind/ }));
  expect(state.save).toHaveBeenCalledOnce();

  vi.mocked(useVideoRescue).mockReturnValue({ ...state, lesson, resumed: true, conqueredCount: 1, saved: true });
  view.rerender(<VideoRescueCard {...props} />);
  expect(screen.getByText(/本次观看已攻克 1 个难点/)).toBeTruthy();
  expect((screen.getByRole('button', { name: /已沉淀至 UniMind/ }) as HTMLButtonElement).disabled).toBe(true);
});

it('可以仅标记时间戳，直接出题时只显示第二幕', () => {
  const state = rescueState();
  vi.mocked(useVideoRescue).mockReturnValue(state);
  const view = render(<VideoRescueCard {...props} />);

  fireEvent.click(screen.getByRole('button', { name: /仅标记时间戳/ }));
  expect(state.bookmark).toHaveBeenCalledOnce();
  expect(state.start).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: /直接考我一道防坑题/ }));
  expect(state.start).toHaveBeenCalledWith('quiz_only');

  vi.mocked(useVideoRescue).mockReturnValue({ ...state, mode: 'quiz_only', lesson, paused: true });
  view.rerender(<VideoRescueCard {...props} />);
  expect(screen.queryByRole('heading', { name: lesson.concept_title })).toBeNull();
  expect(screen.queryByText(lesson.analogy)).toBeNull();
  expect(screen.getByRole('heading', { name: lesson.quick_check.question })).toBeTruthy();
});

it('视频已暂停但没有字幕时，显示提示并允许直接恢复播放', () => {
  const state = rescueState();
  const error = '这 5 分钟没有可用字幕。';
  vi.mocked(useVideoRescue).mockReturnValue({ ...state, paused: true, error, transcriptUnavailable: true });
  render(<VideoRescueCard {...props} />);

  expect(screen.getByText('暂未读取到字幕 34:18')).toBeTruthy();
  expect(screen.getByRole('alert').textContent).toBe(error);
  fireEvent.click(screen.getByRole('button', { name: '▶ 继续播放视频' }));
  expect(state.resume).toHaveBeenCalledWith(false);
});
