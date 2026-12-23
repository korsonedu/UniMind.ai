import { useState } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { WorkbenchSourcesPane } from '@/components/workbench/WorkbenchSourcesPane';
import { setLocale, type Locale } from '@/i18n';
import api from '@/lib/api';
import { useWorkbenchSources } from '@/lib/workbenchApi';
import type { ProjectSourceList, ProjectSourceSummary } from '@/types/workbench';

vi.mock('@/lib/api', () => ({ default: { get: vi.fn(), post: vi.fn() } }));

const source: ProjectSourceSummary = {
  id: 'source-1', project_id: 8, title: '金融讲义', source_type: 'pdf', mime_type: 'application/pdf', file_size: 100,
  source_url: '', course_id: null, companion_course_id: null, external_key: '', status: 'ready', error_message: '',
  is_selected: true, summary: '', unit_count: 2, word_count: 40, duration_seconds: 0, metadata: {},
  file_preview_url: null, companion_play_url: null, created_at: '', updated_at: '',
};

function Pane() {
  const [addOpen, setAddOpen] = useState(false);
  const query = useWorkbenchSources(source.project_id);
  return <WorkbenchSourcesPane projectId={source.project_id} query={query} activeAnchor={null}
    addOpen={addOpen} setAddOpen={setAddOpen} onSelect={() => {}} onBack={() => {}} conversationId="conversation" />;
}

async function renderSource(fields: Partial<ProjectSourceSummary>, locale: Locale = 'zh-CN') {
  setLocale(locale);
  const entry = { ...source, ...fields };
  const list: ProjectSourceList = { project_id: source.project_id, sources: [entry], total_count: 1, selected_count: 1,
    ready_count: entry.status === 'ready' ? 1 : 0 };
  vi.mocked(api.get).mockResolvedValue({ data: list });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><Pane /></QueryClientProvider>);
  await screen.findByRole('button', { name: source.title });
}

afterEach(() => cleanup());

it('用当前语言显示已就绪资料的对齐知识点数量', async () => {
  await renderSource({ aligned_atom_count: 4 });
  expect(screen.getByText('已对齐 4 个知识点')).toBeTruthy();
});

it('显示英语的对齐数量标签', async () => {
  await renderSource({ aligned_atom_count: 1 }, 'en');
  expect(screen.getByText('Knowledge points aligned · 1')).toBeTruthy();
});

it.each<[string, Partial<ProjectSourceSummary>]>([
  ['零个对齐结果', { aligned_atom_count: 0 }],
  ['历史接口响应缺少计数', {}],
  ['等待解析', { status: 'pending', aligned_atom_count: 4 }],
  ['正在解析', { status: 'processing', aligned_atom_count: 4 }],
  ['解析失败', { status: 'failed', aligned_atom_count: 4 }],
])('资料为%s时保持原有状态展示', async (_name, fields) => {
  await renderSource(fields);
  expect(screen.queryByText(/已对齐 .* 个知识点/)).toBeNull();
});

it('拖入文件后在资料列表原位显示上传进度', async () => {
  await renderSource({});
  const uploaded = { ...source, id: 'source-2', title: '利率.txt', status: 'processing' as const };
  let finish!: () => void;
  vi.mocked(api.post).mockImplementationOnce(async (_path, _data, config) => {
    config?.onUploadProgress?.({ loaded: 40, total: 100, progress: .4, bytes: 40, lengthComputable: true });
    await new Promise<void>(resolve => { finish = resolve; });
    return { data: { sources: [uploaded] } };
  });
  const target = screen.getByRole('button', { name: '拖放文件到这里上传' });
  const dataTransfer = { types: ['Files'], files: [new File(['固定票息'], uploaded.title)], dropEffect: 'none' };
  fireEvent.dragEnter(target, { dataTransfer });
  expect(target.getAttribute('data-file-drag-active')).toBe('true');
  fireEvent.drop(target, { dataTransfer });
  expect((await screen.findByRole('progressbar', { name: '上传进度' })).getAttribute('aria-valuenow')).toBe('40');
  expect(screen.queryByRole('dialog')).toBeNull();
  vi.mocked(api.get).mockResolvedValue({ data: { project_id: source.project_id, sources: [uploaded, source],
    total_count: 2, selected_count: 2, ready_count: 1 } });
  finish();
  expect(await screen.findByRole('button', { name: uploaded.title })).toBeTruthy();
});
