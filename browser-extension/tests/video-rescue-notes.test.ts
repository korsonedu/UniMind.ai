import { afterEach, expect, it, vi } from 'vitest';
import { createApiClient } from '../src/lib/api';
import { saveVideoRescueNote } from '../src/lib/videoRescueNotes';
import type { ActiveVideoDescriptor } from '../src/shared/types';

const api = createApiClient({ serverOrigin: 'http://localhost:8000', token: 'fixture-token' });
const conceptTitle = '边想边查';
const summaryMarkdown = '- 先想清楚要查什么，再根据查到的结果调整下一步。';

const bilibili: ActiveVideoDescriptor = {
  platform: 'bilibili',
  external_id: 'BVfixture',
  video_key: 'bilibili:BVfixture:p2',
  part: 2,
  url: 'https://www.bilibili.com/video/BVfixture?share_source=copy_web&t=18',
  title: '智能体课程',
};

const youtube: ActiveVideoDescriptor = {
  platform: 'youtube',
  external_id: 'fixture1234',
  video_key: 'youtube:fixture1234:p1',
  part: 1,
  url: 'https://www.youtube.com/shorts/fixture1234?t=18',
  title: '智能体课程',
};

function stubResponse(status: number, payload: unknown) {
  const fetch = vi.fn<(url: string, init?: RequestInit) => Promise<Response>>()
    .mockResolvedValue(new Response(JSON.stringify(payload), { status }));
  vi.stubGlobal('fetch', fetch);
  return fetch;
}

afterEach(() => vi.unstubAllGlobals());

it('将微课保存为所选项目的笔记，并在跳转链接中保留 B 站分集', async () => {
  const fetch = stubResponse(201, { id: 3 });

  await saveVideoRescueNote(api, { video: bilibili, seconds: 2058.9, projectId: 123, conceptTitle, summaryMarkdown });

  expect(fetch).toHaveBeenCalledTimes(1);
  const [url, request] = fetch.mock.calls[0] ?? [];
  expect(url).toBe('http://localhost:8000/api/ai/projects/123/notes/');
  expect(request?.method).toBe('POST');
  const payload = JSON.parse(String(request?.body)) as { title: string; content: string };
  expect(payload).toEqual({ title: conceptTitle, content: expect.stringContaining(summaryMarkdown) });
  const timestampLink = payload.content.match(/\[回到视频 34:18\]\((https:\/\/[^)]+)\)/)?.[1];
  const timestampUrl = new URL(timestampLink ?? '');
  expect(timestampUrl.origin + timestampUrl.pathname).toBe('https://www.bilibili.com/video/BVfixture');
  expect(timestampUrl.searchParams.get('p')).toBe('2');
  expect(timestampUrl.searchParams.get('share_source')).toBe('copy_web');
  expect(timestampUrl.searchParams.getAll('t')).toEqual(['2058']);
});

it('未选项目时创建个人笔记，为 YouTube Shorts 保存带时间戳的观看链接', async () => {
  const fetch = stubResponse(201, { id: 3 });

  await saveVideoRescueNote(api, { video: youtube, seconds: 125, projectId: null, conceptTitle, summaryMarkdown });

  expect(fetch).toHaveBeenCalledTimes(1);
  const [url, request] = fetch.mock.calls[0] ?? [];
  expect(url).toBe('http://localhost:8000/api/notes/items/');
  expect(request?.method).toBe('POST');
  const payload = JSON.parse(String(request?.body)) as { title: string; content: string };
  expect(payload).toEqual({ title: conceptTitle, content: expect.stringContaining(summaryMarkdown) });
  expect(payload.content).toContain('[回到视频 02:05](https://www.youtube.com/watch?v=fixture1234&t=125s)');
});

it('项目笔记保存失败时返回服务提示', async () => {
  const fetch = stubResponse(403, { detail: '你无权在这个项目中新增笔记。' });

  await expect(saveVideoRescueNote(api, { video: bilibili, seconds: 320, projectId: 123, conceptTitle, summaryMarkdown }))
    .rejects.toThrow('你无权在这个项目中新增笔记。');
  expect(fetch).toHaveBeenCalledTimes(1);
});
