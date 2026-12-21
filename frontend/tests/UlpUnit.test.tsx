import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, expect, it, vi } from 'vitest';
import { UlpUnit } from '@/components/UlpUnit';
import { UlpReviewQueue } from '@/components/UlpReviewQueue';
import api from '@/lib/api';

const material = { title: '第二份材料', context: '观察', prompt: '写一段说明', rows: [{ label: '人数', before: 80, after: 72 }] };
const unit = {
  unit: 'u', index: 1, revision: 0, material, available: ['原材料', material.title],
  title: '试学', attempts: [], editing: true, report_first: true, support: [], help_text: [],
};

afterEach(() => { cleanup(); vi.restoreAllMocks(); sessionStorage.clear(); });

it('keeps the open response before revealing calculation fields and records help', async () => {
  vi.spyOn(api, 'get').mockResolvedValue({ data: unit });
  const draft = { report: '初稿', answers: [] };
  const sealed = { ...unit, draft, sealed: draft.report, report_first: false, revision: 1 };
  const post = vi.spyOn(api, 'post').mockResolvedValueOnce({ data: sealed })
    .mockResolvedValueOnce({ data: { ...sealed, revision: 2, support: ['hint'], help_text: ['核对人数'] } });
  const props = { userId: 10, projectId: 8, onBack: vi.fn() };
  const first = render(<UlpUnit {...props} />);
  fireEvent.change(await screen.findByRole('textbox'), { target: { value: draft.report } });
  first.unmount();
  render(<UlpUnit {...props} />);
  await screen.findByDisplayValue(draft.report);
  expect(screen.queryByLabelText('人数变化率')).toBeNull();
  fireEvent.click(screen.getByText('提交初稿'));
  await screen.findByLabelText('人数变化率');
  expect((screen.getByDisplayValue(draft.report) as HTMLTextAreaElement).readOnly).toBe(true);
  fireEvent.click(screen.getByText('看提示'));
  await screen.findByText('核对人数');
  expect(post).toHaveBeenLastCalledWith('/ai/projects/8/learning/ulp/', expect.objectContaining({
    action: 'help', revision: 1, report: draft.report, support: 'hint',
  }));
  expect(screen.queryByRole('checkbox')).toBeNull();
  expect(screen.queryByText('刷新评审')).toBeNull();
  expect(screen.queryByText('仅用题中材料独立完成')).toBeNull();
});

it('sends the two judgements back to the selected version only', async () => {
  const item = { id: 4, student: '甲', material, report: '原稿', answers: ['-10'], checks: [], support: [], at: new Date().toISOString() };
  vi.spyOn(api, 'get').mockResolvedValueOnce({ data: { items: [item], rubric: ['依据', '建议'] } })
    .mockResolvedValue({ data: { items: [] } });
  const post = vi.spyOn(api, 'post').mockResolvedValue({ data: { attempt: 4 } });
  render(<QueryClientProvider client={new QueryClient()}><UlpReviewQueue workspaceId={3} /></QueryClientProvider>);
  fireEvent.click(await screen.findByText(/甲 ·/));
  fireEvent.change(screen.getByLabelText(/依据/), { target: { value: 'causality' } });
  fireEvent.change(screen.getByLabelText(/建议/), { target: { value: 'pending' } });
  fireEvent.change(screen.getByLabelText('给学生的批注'), { target: { value: '核对' } });
  fireEvent.click(screen.getByText('提交本版评审'));
  await waitFor(() => expect(post).toHaveBeenCalledWith('/ai/ulp/reviews/', {
    attempt: 4, evidence: 'causality', decision: 'pending', note: '核对', quote: '',
  }));
  await screen.findByText('暂无待评作品。');
});
