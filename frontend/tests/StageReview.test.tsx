import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { StageReview } from '@/components/stages/StageReview';
import { setLocale } from '@/i18n';
import type { StageReviewQuestion, StageSignalsResponse } from '@/lib/stageSignals';

const choice = {
  kind: 'choice',
  prompt: '居民会藏起哪种货币？',
  options: [{ id: 'a', label: '银币' }, { id: 'b', label: '金币' }],
} satisfies StageReviewQuestion;

beforeEach(() => setLocale('zh-CN'));
afterEach(cleanup);

it('shows long-term mastery only after receiving confirmed mastery from the server', async () => {
  const onAnswer = vi.fn(async (): Promise<StageSignalsResponse> => ({
    review_status: 'mastered', review_due_at: null, review_outcome: 'correct', pitfalls: [],
  }));
  const onBack = vi.fn();
  render(<StageReview question={choice} onAnswer={onAnswer} onBack={onBack} />);
  const submit = screen.getByRole<HTMLButtonElement>('button', { name: '提交复测' });

  expect(submit.disabled).toBe(true);
  fireEvent.click(screen.getByRole('radio', { name: '金币' }));
  expect(submit.disabled).toBe(false);
  expect(screen.queryByText('长期掌握')).toBeNull();
  fireEvent.click(submit);

  expect(onAnswer).toHaveBeenCalledWith({ option_id: 'b' });
  expect(await screen.findByRole('heading', { name: '闭卷复测通过' })).toBeTruthy();
  expect(screen.getByText('长期掌握')).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: '返回知识图谱' }));
  expect(onBack).toHaveBeenCalledOnce();
});

it('shows the next review time after the server reschedules an incorrect answer', async () => {
  const onAnswer = vi.fn(async (): Promise<StageSignalsResponse> => ({
    review_status: 'scheduled',
    review_due_at: '2026-12-15T00:00:00Z',
    review_outcome: 'incorrect',
    pitfalls: [],
  }));
  render(<StageReview question={choice} onAnswer={onAnswer} onBack={vi.fn()} />);
  fireEvent.click(screen.getByRole('radio', { name: '银币' }));
  fireEvent.click(screen.getByRole('button', { name: '提交复测' }));

  expect(await screen.findByRole('heading', { name: '本次闭卷复测未通过' })).toBeTruthy();
  expect(screen.getByText(/下次复测时间为/)).toBeTruthy();
  expect(screen.queryByText('长期掌握')).toBeNull();
  expect(screen.queryByRole('button', { name: '提交复测' })).toBeNull();
});

it('submits every asset placement together and keeps inferred answers out of the question', async () => {
  const onAnswer = vi.fn(async (): Promise<StageSignalsResponse> => ({
    review_status: 'mastered', review_due_at: null, review_outcome: 'correct', pitfalls: [],
  }));
  render(<StageReview
    question={{
      kind: 'sort',
      prompt: '分别为这些资产选择货币层次',
      items: [{ id: 'cash', label: '流通现金' }, { id: 'deposit', label: '定期存款' }],
      buckets: [{ id: 'm0', title: 'M0', sub: '可直接支付的现金' }, { id: 'm2', title: 'M2', sub: '含定存' }],
    }}
    onAnswer={onAnswer}
    onBack={vi.fn()}
  />);
  const submit = screen.getByRole<HTMLButtonElement>('button', { name: '提交复测' });
  expect(screen.queryByText('可直接支付的现金')).toBeNull();
  fireEvent.change(screen.getByRole('combobox', { name: '流通现金' }), { target: { value: 'm0' } });
  expect(submit.disabled).toBe(true);
  fireEvent.change(screen.getByRole('combobox', { name: '定期存款' }), { target: { value: 'm2' } });
  fireEvent.click(submit);

  expect(onAnswer).toHaveBeenCalledWith({ placements: { cash: 'm0', deposit: 'm2' } });
  expect(await screen.findByRole('heading', { name: '闭卷复测通过' })).toBeTruthy();
});
