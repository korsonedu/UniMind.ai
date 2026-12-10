import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { MarkdownContent } from '@/components/MarkdownContent';
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog';
import { workbenchCitationMarkdown, type WorkbenchCitationContextValue } from '@/components/workbench/workbenchCitations';
import { setLocale } from '@/i18n';
import type { ProjectSourceChunk, ProjectSourceDetail, ProjectSourceSummary, WorkbenchCitation } from '@/types/workbench';

const api = vi.hoisted(() => ({ get: vi.fn() }));
vi.mock('@/lib/api', () => ({ default: api }));

const source: ProjectSourceSummary = {
  id: 'finance-source', project_id: 17, source_type: 'pdf', title: '金融学教材',
  mime_type: 'application/pdf', file_size: 100, source_url: '', course_id: null, companion_course_id: null,
  external_key: '', status: 'ready', error_message: '', is_selected: true, summary: '', unit_count: 24,
  word_count: 2000, duration_seconds: 0, metadata: {}, file_preview_url: null, companion_play_url: null,
  created_at: '', updated_at: '',
};
const quote = '折现率体现了资金的机会成本。';
const chunk: ProjectSourceChunk = {
  id: 23, anchor_type: 'page', locator_label: 'P.12', heading: '货币时间价值', chunk_index: 10,
  page_number: 12, slide_number: null, start_seconds: null, end_seconds: null,
  content: `现值公式适用于确定性现金流。${quote}计算时要核对期限。`,
  token_estimate: 35, metadata: {},
};
const previous = { ...chunk, id: 22, chunk_index: 9, page_number: 11, content: '上一页介绍现金流。' };
const next = { ...chunk, id: 24, chunk_index: 11, page_number: 13, content: '下一页推导年金公式。' };
const detail: ProjectSourceDetail = { ...source, chunks: [previous, chunk, next] };
const citation: WorkbenchCitation = {
  cite_key: 'S1#C10', index: 1, source_id: source.id, source_title: source.title, source_type: source.source_type,
  chunk_id: chunk.id, quote, companion_url: null, anchor_type: chunk.anchor_type, locator_label: chunk.locator_label,
  heading: chunk.heading, chunk_index: chunk.chunk_index, page_number: chunk.page_number, slide_number: null,
  start_seconds: null, end_seconds: null,
};

function renderCitation({
  item = citation,
  context = { projectSources: [source] },
  inDialog = false,
}: {
  item?: WorkbenchCitation;
  context?: Pick<WorkbenchCitationContextValue, 'projectId' | 'projectSources'>;
  inDialog?: boolean;
} = {}) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const onSelect = vi.fn();
  const value = { conversationId: 'conversation-1', onSelect, ...context };
  const message = <MarkdownContent content={`原始回答 [${item.cite_key}]`} {...workbenchCitationMarkdown([item], value)} />;

  render(<QueryClientProvider client={client}>
    <MemoryRouter>
      {inDialog ? <Dialog defaultOpen>
        <DialogContent>
          <DialogTitle>知识块学习</DialogTitle>
          <DialogDescription>已对齐的资料切片</DialogDescription>
          {message}
        </DialogContent>
      </Dialog> : message}
    </MemoryRouter>
  </QueryClientProvider>);
  return { onSelect };
}

function stubBlobUrl(url: string) {
  vi.stubGlobal('URL', class extends URL {
    static createObjectURL = vi.fn(() => url);
    static revokeObjectURL = vi.fn();
  });
}

beforeEach(() => {
  setLocale('zh-CN');
  api.get.mockReset().mockResolvedValue({ data: detail });
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe('原文切片浮窗', () => {
  it('用引用已有的文字立即高亮，详情回来后只显示命中的切片', async () => {
    const response = Promise.withResolvers<{ data: ProjectSourceDetail }>();
    api.get.mockReturnValue(response.promise);
    const { onSelect } = renderCitation();

    fireEvent.click(screen.getByRole('button', { name: /金融学教材/ }));
    const peek = screen.getByRole('dialog', { name: /金融学教材/ });
    expect(within(peek).getByText(quote, { selector: 'mark' })).toBeTruthy();
    expect(screen.getByText('原始回答')).toBeTruthy();
    expect(onSelect).not.toHaveBeenCalled();
    expect(api.get).toHaveBeenCalledWith('/ai/projects/17/sources/finance-source/', expect.objectContaining({
      signal: expect.any(AbortSignal),
    }));

    await act(async () => response.resolve({ data: detail }));
    expect(await within(peek).findByText(/现值公式适用于确定性现金流/)).toBeTruthy();
    expect(within(peek).getByText(quote, { selector: 'mark' })).toBeTruthy();
    expect(within(peek).queryByText(previous.content)).toBeNull();
    expect(within(peek).queryByText(next.content)).toBeNull();
    fireEvent.click(within(peek).getByRole('button', { name: '查看下一段' }));
    expect(within(peek).getByText(next.content)).toBeTruthy();
    expect(within(peek).queryByText(previous.content)).toBeNull();
  });

  it('没有引文文字时只高亮切片内的指定行', async () => {
    const content = `先介绍现值。\n${quote}\n最后给出例题。`;
    api.get.mockResolvedValue({ data: { ...source, chunks: [{ ...chunk, content }] } });
    renderCitation({ item: { ...citation, quote: '', line: 16, chunk_line: 2 } });

    fireEvent.click(screen.getByRole('button', { name: /金融学教材/ }));
    const peek = screen.getByRole('dialog', { name: /金融学教材/ });
    expect(await within(peek).findByText(quote, { selector: 'mark' })).toBeTruthy();
    expect(peek.querySelectorAll('mark')).toHaveLength(1);
  });

  it('点击浮窗外部立即关闭并把焦点还给引用胶囊', async () => {
    renderCitation();
    const trigger = screen.getByRole('button', { name: /金融学教材/ });
    fireEvent.click(trigger);
    expect(screen.getByRole('dialog', { name: /金融学教材/ })).toBeTruthy();

    const outside = screen.getByText('原始回答');
    fireEvent.pointerDown(outside, { button: 0, pointerType: 'mouse' });
    fireEvent.click(outside);
    expect(screen.queryByRole('dialog', { name: /金融学教材/ })).toBeNull();
    await waitFor(() => expect(document.activeElement).toBe(trigger));
  });

  it('在知识块弹窗内按 Esc 只关闭切片，并把焦点还给触发按钮', async () => {
    renderCitation({ inDialog: true });
    const study = screen.getByRole('dialog', { name: '知识块学习' });
    const trigger = within(study).getByRole('button', { name: /金融学教材/ });
    fireEvent.click(trigger);
    const peek = screen.getByRole('dialog', { name: /金融学教材/ });
    const expand = within(peek).getByRole('button', { name: '在完整资料源中展开 →' });
    act(() => expand.focus());
    expect(document.activeElement).toBe(expand);

    fireEvent.keyDown(expand, { key: 'Escape' });
    expect(screen.queryByRole('dialog', { name: /金融学教材/ })).toBeNull();
    expect(screen.getByRole('dialog', { name: '知识块学习' })).toBe(study);
    await waitFor(() => expect(document.activeElement).toBe(trigger));
  });

  it('项目视频引用先显示时间戳和字幕，可从该时间点播放', async () => {
    const between = '然后用一个例子再讲一遍。';
    const timedChunk: ProjectSourceChunk = {
      ...chunk, anchor_type: 'timestamp', locator_label: '34:00', page_number: null, start_seconds: 2040, end_seconds: 2080,
      content: `${quote} ${between} ${quote}`,
      metadata: { segments: [
        { start_time: 2040, text: quote },
        { start_time: 2049, text: between },
        { start_time: 2058, text: quote },
      ] },
    };
    const video = { ...source, title: '现值课程', source_type: 'course', companion_play_url: '/course/19' } satisfies ProjectSourceSummary;
    const item: WorkbenchCitation = {
      ...citation, cite_key: 'S1#C10T2058', source_type: 'course', source_title: video.title, companion_url: '/course/19',
      anchor_type: 'timestamp', locator_label: '34:18', page_number: null,
      start_seconds: 2058, end_seconds: timedChunk.end_seconds,
    };
    api.get.mockResolvedValue({ data: { ...video, chunks: [timedChunk] } });
    const { onSelect } = renderCitation({ item, context: { projectId: video.project_id } });

    fireEvent.click(screen.getByRole('button', { name: /现值课程/ }));
    const peek = screen.getByRole('dialog', { name: /现值课程/ });
    expect(within(peek).getByText('[34:18]')).toBeTruthy();
    const play = await within(peek).findByRole('link', { name: '定位播放该片段 (34:18)' });
    expect(play.getAttribute('href')).toBe('/course/19?t=2058&conversation=conversation-1');
    await waitFor(() => expect(peek.querySelector('mark')?.previousSibling?.textContent).toBe(`${quote} ${between} `));
    expect(onSelect).not.toHaveBeenCalled();
  });

  it('上传音频点击后才加载，从引用时间点播放并在关闭时停止', async () => {
    stubBlobUrl('blob:audio-preview');
    const play = vi.spyOn(HTMLMediaElement.prototype, 'play').mockResolvedValue();
    const pause = vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(() => {});
    const file = '/ai/projects/17/sources/finance-source/file/';
    const audioSource: ProjectSourceSummary = {
      ...source, title: '现值讲解录音', source_type: 'uploaded_media', mime_type: 'audio/mpeg',
      duration_seconds: 2400, file_preview_url: `/api${file}`,
    };
    const audioChunk: ProjectSourceChunk = {
      ...chunk, anchor_type: 'timestamp', page_number: null, start_seconds: 2040, end_seconds: 2080,
    };
    const item: WorkbenchCitation = {
      ...citation, cite_key: 'S1#C10T2058', source_type: audioSource.source_type, source_title: audioSource.title,
      anchor_type: 'timestamp', page_number: null, start_seconds: 2058, end_seconds: audioChunk.end_seconds,
    };
    api.get.mockResolvedValueOnce({ data: { ...audioSource, chunks: [audioChunk] } })
      .mockResolvedValueOnce({ data: new Blob(['audio'], { type: audioSource.mime_type }) });
    const { onSelect } = renderCitation({ item, context: { projectSources: [audioSource] } });

    fireEvent.click(screen.getByRole('button', { name: /现值讲解录音/ }));
    const peek = screen.getByRole('dialog', { name: /现值讲解录音/ });
    const locate = await within(peek).findByRole('button', { name: '定位播放该片段 (34:18)' });
    expect(peek.querySelector('audio')).toBeNull();
    expect(api.get).not.toHaveBeenCalledWith(file, expect.anything());
    fireEvent.click(locate);
    expect(api.get).toHaveBeenCalledWith(file, expect.objectContaining({ responseType: 'blob' }));
    await waitFor(() => expect(peek.querySelector('audio')?.getAttribute('src')).toBe('blob:audio-preview'));
    const audio = peek.querySelector('audio')!;
    Object.defineProperty(audio, 'duration', { value: audioSource.duration_seconds });
    fireEvent.loadedMetadata(audio);

    expect(audio.currentTime).toBe(2058);
    expect(play).toHaveBeenCalledOnce();
    expect(onSelect).not.toHaveBeenCalled();
    fireEvent.keyDown(peek, { key: 'Escape' });
    expect(screen.queryByRole('dialog', { name: /现值讲解录音/ })).toBeNull();
    expect(pause).toHaveBeenCalledOnce();
  });

  it('点击原页预览后通过资料文件接口加载对应 PDF 页', async () => {
    stubBlobUrl('blob:pdf-preview');
    const file = '/ai/projects/17/sources/finance-source/file/';
    const pdfSource = { ...source, file_preview_url: `/api${file}` };
    api.get.mockResolvedValueOnce({ data: { ...detail, ...pdfSource } })
      .mockResolvedValueOnce({ data: new Blob(['pdf'], { type: 'application/pdf' }) });
    renderCitation({ context: { projectSources: [pdfSource] } });

    fireEvent.click(screen.getByRole('button', { name: /金融学教材/ }));
    const peek = screen.getByRole('dialog', { name: /金融学教材/ });
    const preview = within(peek).getByRole('button', { name: '原页预览' });
    expect(within(peek).queryByTitle(source.title)).toBeNull();
    expect(api.get).not.toHaveBeenCalledWith(file, expect.anything());
    fireEvent.click(preview);
    expect(api.get).toHaveBeenCalledWith(file, expect.objectContaining({ responseType: 'blob' }));
    const frame = await within(peek).findByTitle(source.title);
    expect(frame.getAttribute('src')).toMatch(/^blob:pdf-preview#page=12(?:&|$)/);

    fireEvent.click(preview);
    expect(within(peek).queryByTitle(source.title)).toBeNull();
    expect(within(peek).getByText(quote, { selector: 'mark' })).toBeTruthy();
  });

  it('主动展开时用引用的定位信息打开完整资料', async () => {
    const { onSelect } = renderCitation();
    fireEvent.click(screen.getByRole('button', { name: /金融学教材/ }));
    const peek = screen.getByRole('dialog', { name: /金融学教材/ });
    await within(peek).findByText(/现值公式适用于确定性现金流/);
    fireEvent.click(within(peek).getByRole('button', { name: '在完整资料源中展开 →' }));

    expect(onSelect).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
      sourceId: source.id, chunkId: chunk.id, chunkIndex: chunk.chunk_index, pageNumber: 12, quote,
    }));
    await waitFor(() => expect(screen.queryByRole('dialog', { name: /金融学教材/ })).toBeNull());
  });

  it('缺少项目时沿用引用原有的点击行为', () => {
    const { onSelect } = renderCitation({ context: {} });
    fireEvent.click(screen.getByRole('button', { name: /金融学教材/ }));
    expect(onSelect).toHaveBeenCalledOnce();
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(api.get).not.toHaveBeenCalled();
  });

  it('只有外部视频链接时保留原本的定位链接', () => {
    const item: WorkbenchCitation = {
      ...citation, cite_key: 'V1#T2058', source_id: '', source_title: '外部视频', source_type: 'external_video',
      anchor_type: 'timestamp', start_seconds: 2058, companion_url: 'https://www.youtube.com/watch?v=example',
    };
    const { onSelect } = renderCitation({ item });
    expect(screen.getByRole('link', { name: /外部视频/ }).getAttribute('href'))
      .toBe('https://www.youtube.com/watch?v=example&t=2058s');
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(onSelect).not.toHaveBeenCalled();
    expect(api.get).not.toHaveBeenCalled();
  });
});
