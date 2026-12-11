import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { BalanceSimStage } from '@/components/stages/BalanceSimStage';
import type { StageProps } from '@/components/stages/types';

type BalanceStage = Extract<StageProps['stage'], { kind: 'balance_sim' }>;

const stageCopy = {
  kind: 'balance_sim',
  title: '切换市场比价',
  subtitle: '官价为 1 金 = 15 银',
  official_label: '1 金 = 15 银',
} as const;

const presetCopy = {
  headline: '观察市场变化',
  hoard_text: '退出流通',
  dominant_text: '继续流通',
};

afterEach(cleanup);

describe('BalanceSimStage', () => {
  it('computes the Gresham premium and reverses the beam across the three reference presets', () => {
    const onStageComplete = vi.fn();
    const stage: BalanceStage = {
      ...stageCopy,
      preset_engine: 'gresham_ratio',
      initial_preset: 1,
      presets: [15, 16, 14].map(market_ratio => ({
        ...presetCopy,
        label: `市场 1:${market_ratio}`,
        params: { official_ratio: 15, market_ratio },
        loss_text: market_ratio === 15 ? '{percent}%（完全均衡）' : '亏 {difference} 份银子（{percent}%）',
      })),
    };
    const { container, rerender } = render(
      <BalanceSimStage stage={stage} stageNumber={2} nextStageKind="spot_the_trap"
        onStageComplete={onStageComplete} onMisconceptionHit={vi.fn()} />,
    );
    const beam = () => container.querySelector<SVGGElement>('.balance-sim-beam')?.style.transform;
    expect(screen.getByRole('button', { name: '市场 1:16' }).getAttribute('aria-pressed')).toBe('true');
    expect(beam()).toBe('rotate(-10deg)');
    expect(screen.getByText('亏 1 份银子（6.7%）')).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: '市场 1:15' }));
    expect(beam()).toBe('rotate(0deg)');
    expect(screen.getByText('0%（完全均衡）')).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: '市场 1:14' }));
    expect(beam()).toBe('rotate(10deg)');
    expect(screen.getByText('亏 1 份银子（7.1%）')).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: /进入第 3 幕/ }));
    const result = { kind: 'balance_sim', presetIndex: 2, presetLabel: '市场 1:14' } as const;
    expect(onStageComplete).toHaveBeenCalledWith(result);

    rerender(<BalanceSimStage key="reopened" stage={stage} stageNumber={2} initialResult={result}
      onStageComplete={onStageComplete} onMisconceptionHit={vi.fn()} />);
    expect(screen.getByRole('button', { name: '市场 1:14' }).getAttribute('aria-pressed')).toBe('true');
    expect(screen.getByText('亏 1 份银子（7.1%）')).toBeTruthy();
  });

  it('calculates linear and multiplier results from engine parameters', () => {
    const linear: BalanceStage = {
      ...stageCopy,
      preset_engine: 'linear_tradeoff',
      presets: [1, 4, 7].map(input => ({
        ...presetCopy, label: `输入 ${input}`, params: { slope: -2, intercept: 10, input },
        loss_text: '结果为 {value}',
      })),
    };
    const multiplier: BalanceStage = {
      ...stageCopy,
      preset_engine: 'multiplier_flow',
      presets: [0.1, 0.2, 0.3].map(reserve_ratio => ({
        ...presetCopy, label: `准备金率 ${reserve_ratio}`,
        params: { reserve_ratio, excess_reserve_ratio: 0.1, cash_ratio: 0.2 },
        loss_text: '乘数为 {value}',
      })),
    };
    const callbacks = { onStageComplete: vi.fn(), onMisconceptionHit: vi.fn() };
    const { rerender } = render(<BalanceSimStage key="linear" stage={linear} stageNumber={1} {...callbacks} />);
    expect(screen.getByText('结果为 8')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: '输入 4' }));
    expect(screen.getByText('结果为 2')).toBeTruthy();

    rerender(<BalanceSimStage key="multiplier" stage={multiplier} stageNumber={1} {...callbacks} />);
    expect(screen.getByText('乘数为 3')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: '准备金率 0.2' }));
    expect(screen.getByText('乘数为 2.4')).toBeTruthy();
  });
});

it('switches generic discrete state metrics and restores the selected state', () => {
  const onStageComplete = vi.fn();
  const stage: BalanceStage = {
    kind: 'balance_sim',
    title: '叶子的数量怎么变？',
    subtitle: '切换三个状态看叶子数。',
    preset_engine: 'discrete_states',
    presets: [
      { label: '起始', values: [2, 0, 1], feedback: '两个叶子。' },
      { label: '加单叉', values: [2, 1, 1], feedback: '叶子数量没变。' },
      { label: '加双叉', values: [3, 1, 2], feedback: '叶子数量增加。' },
    ].map(({ label, values, feedback }) => ({
      label, feedback,
      params: { metrics: ['叶子', '单叉', '双叉'].map((label, index) => ({ label, value: values[index] })) },
    })),
  };
  const props = { stage, stageNumber: 1, onStageComplete, onMisconceptionHit: vi.fn() };
  const { rerender } = render(<BalanceSimStage {...props} />);

  expect(screen.getByText('两个叶子。')).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: '加单叉' }));
  expect(screen.getByText('叶子数量没变。')).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: '加双叉' }));
  expect(screen.getByText('叶子').nextElementSibling?.textContent).toBe('3');
  fireEvent.click(screen.getByRole('button', { name: /继续下一幕/ }));
  const result = { kind: 'balance_sim', presetIndex: 2, presetLabel: '加双叉' } as const;
  expect(onStageComplete).toHaveBeenCalledExactlyOnceWith(result);

  rerender(<BalanceSimStage key="reopened" {...props} initialResult={result} />);
  expect(screen.getByRole('button', { name: '加双叉' }).getAttribute('aria-pressed')).toBe('true');
  expect(screen.getByText('叶子数量增加。')).toBeTruthy();
});
