import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { StageRegistry } from '@/components/stages/StageRegistry';
import type { StageItem } from '@/components/stages/types';

const atom = { id: 'atom', label: '原子核' };
const electron = { id: 'electron', label: '电子' };

function renderStage(stage: StageItem) {
  const events = { onStageComplete: vi.fn(), onMisconceptionHit: vi.fn() };
  render(<StageRegistry stage={stage} stageNumber={1} {...events} />);
  return events;
}

function button(name: string | RegExp) {
  return screen.getByRole<HTMLButtonElement>('button', { name });
}

function click(name: string | RegExp) {
  fireEvent.click(button(name));
}

afterEach(cleanup);

describe('Golden Stage Registry', () => {
  it('explores diagram parts with synced labels and records which parts were seen', () => {
    const events = renderStage({
      kind: 'diagram_anatomy', layout: 'slots', title: '认识原子的两个部位', lead: '点选部位看组成。',
      canvas_data: { slots: [{ ...atom, label: '核' }, { ...electron, label: '电子云' }] },
      parts: [
        { id: 'inner', label: '原子核', highlight_ids: [atom.id], analogy: '像把质量集中在中心的小球。' },
        { id: 'outer', label: '电子', highlight_ids: [electron.id], analogy: '像环绕中心的一片薄云。' },
      ],
    });

    expect(screen.getByText('像把质量集中在中心的小球。')).toBeTruthy();
    click('电子');
    expect(screen.getByText('像环绕中心的一片薄云。')).toBeTruthy();
    expect(screen.getByText('已认识 2 / 2 个零件')).toBeTruthy();
    click(/继续下一幕/);
    expect(events.onStageComplete).toHaveBeenCalledExactlyOnceWith({
      kind: 'diagram_anatomy', activePartId: 'outer', seenPartIds: ['inner', 'outer'],
    });
  });

  it('keeps locked slots occupied and reveals terminology only after the exact set is built', () => {
    const events = renderStage({
      kind: 'slot_builder', layout: 'slots', prompt: '按顺序填满前两个座位',
      slots: [
        { id: 'one', label: '1 号座' },
        { id: 'two', label: '2 号座' },
        { id: 'three', label: '3 号座' },
      ],
      locked_ids: ['one'], target_ids: ['one', 'two'],
      reveal_term: '连续占座', reveal_note: '从 1 号起，中间没有空座。',
      wrong_hint: '2 号位置还没坐人。',
    });

    expect(screen.queryByText(/拼装完成/)).toBeNull();
    expect(button(/继续下一幕/).disabled).toBe(true);
    click(/3 号座/);
    expect(screen.getByText('2 号位置还没坐人。')).toBeTruthy();
    expect(button(/继续下一幕/).disabled).toBe(true);
    click(/3 号座/);
    click(/2 号座/);
    expect(screen.getByText(/拼装完成 · 连续占座/)).toBeTruthy();
    click(/继续下一幕/);
    expect(events.onStageComplete).toHaveBeenCalledExactlyOnceWith({ kind: 'slot_builder', occupiedIds: ['one', 'two'] });
  });

  it('steps forward and back, plays again, and completes after viewing the final frame', () => {
    const events = renderStage({
      kind: 'step_trace', layout: 'slots', title: '冒泡排序走两步', lead: '跟着指针看交换。',
      frames: [
        {
          items: [{ id: 'first', label: '5' }, { id: 'second', label: '2' }],
          pointers: [{ item_id: 'first', label: 'i' }],
          highlights: [{ item_id: 'first', state: 'focus' }], caption: '比较 5 和 2。',
        },
        {
          items: [{ id: 'first', label: '2' }, { id: 'second', label: '5' }],
          pointers: [{ item_id: 'second', label: 'j' }],
          highlights: [{ item_id: 'second', state: 'sorted' }], caption: '最大值 5 已经就位。',
        },
      ],
    });

    expect(button(/上一步/).disabled).toBe(true);
    expect(button(/继续下一幕/).disabled).toBe(true);
    click(/推进下一步/);
    expect(screen.getByText('最大值 5 已经就位。')).toBeTruthy();
    click(/上一步/);
    expect(screen.getByText('比较 5 和 2。')).toBeTruthy();
    click(/推进下一步/);
    click(/重新演示/);
    expect(screen.getByText('步骤 1 / 2')).toBeTruthy();
    click(/继续下一幕/);
    expect(events.onStageComplete).toHaveBeenCalledExactlyOnceWith({ kind: 'step_trace', frameIndex: 1 });
  });

  it('keeps the gap and downstream expression hidden until the correct derivation', () => {
    const events = renderStage({
      kind: 'faded_derivation', title: '补一步链式求导', lead: '令 u = 2x + 1。',
      steps: [
        { label: '外层求导', expr: 'dy/du = 1/u' },
        { label: '乘内层导数', expr: 'du/dx = 2', is_gap: true },
        { label: '合并', expr: 'dy/dx = 2/(2x + 1)' },
      ],
      gap_options: [
        { id: 'skip', label: '不用乘', is_correct: false, feedback: '记得内层也在变化。', misconception_tag: '漏乘内层导数' },
        { id: 'multiply', label: '再乘 2', is_correct: true, feedback: '推导闭环。' },
      ],
    });

    expect(screen.queryByText('du/dx = 2')).toBeNull();
    expect(screen.queryByText('dy/dx = 2/(2x + 1)')).toBeNull();
    click('不用乘');
    expect(events.onMisconceptionHit).toHaveBeenCalledExactlyOnceWith({
      id: 'skip', title: '漏乘内层导数', detail: '记得内层也在变化。',
    });
    expect(button(/继续下一幕/).disabled).toBe(true);
    click('再乘 2');
    expect(screen.getByText('du/dx = 2')).toBeTruthy();
    expect(screen.getByText('dy/dx = 2/(2x + 1)')).toBeTruthy();
    click(/继续下一幕/);
    expect(events.onStageComplete).toHaveBeenCalledExactlyOnceWith({ kind: 'faded_derivation', answerId: 'multiply' });
  });

  it('opens clues individually and records the diagnosis after a wrong attempt', () => {
    const events = renderStage({
      kind: 'decision_probe', title: '判断请求超时的原因', lead: '按线索找出故障位置。',
      clues: [
        { title: '现象', body: '浏览器请求超时。' },
        { title: '本地检查', body: 'IP 可以访问，域名无法解析。' },
      ],
      options: [
        { id: 'link', label: '链路中断', is_correct: false, feedback: '链路正常。' },
        { id: 'dns', label: '域名解析异常', is_correct: true, feedback: 'DNS 查询失败。' },
      ],
    });

    expect(screen.getByText('浏览器请求超时。')).toBeTruthy();
    expect(screen.queryByText('IP 可以访问，域名无法解析。')).toBeNull();
    click(/本地检查/);
    expect(screen.getByText('IP 可以访问，域名无法解析。')).toBeTruthy();
    click('链路中断');
    expect(events.onMisconceptionHit).toHaveBeenCalledExactlyOnceWith({
      id: 'link', title: '链路中断', detail: '链路正常。',
    });
    click('域名解析异常');
    expect(screen.getByText('DNS 查询失败。')).toBeTruthy();
    click(/继续下一幕/);
    expect(events.onStageComplete).toHaveBeenCalledExactlyOnceWith({ kind: 'decision_probe', answerId: 'dns' });
  });

  it('rejects decoys and builds the skeleton from picked arguments', () => {
    const events = renderStage({
      kind: 'feynman_skeleton', title: '解释同一课题的两种观察', lead: '点选核心论证。',
      blocks: [
        { id: 'cause', text: '先有原因', is_required: true },
        { id: 'bad', text: '无关年份', is_required: false, decoy_reason: '年份解释不了这次变化。' },
        { id: 'result', text: '再解释结果', is_required: true },
        { id: 'extra', text: '无关地名', is_required: false },
      ],
      model_answer_note: '把原因和结果连成完整句子。',
    });

    click('无关年份');
    expect(screen.getByText('年份解释不了这次变化。')).toBeTruthy();
    expect(events.onMisconceptionHit).toHaveBeenCalledExactlyOnceWith({
      id: 'bad', title: '无关年份', detail: '年份解释不了这次变化。',
    });
    click('先有原因');
    expect(button(/继续下一幕/).disabled).toBe(true);
    click('再解释结果');
    const skeleton = screen.getByRole('list', { name: '答题骨架' });
    expect(within(skeleton).getAllByRole('listitem').map(item => item.textContent)).toEqual(['先有原因', '再解释结果']);
    expect(screen.getByText('把原因和结果连成完整句子。')).toBeTruthy();
    click(/继续下一幕/);
    expect(events.onStageComplete).toHaveBeenCalledExactlyOnceWith({ kind: 'feynman_skeleton', blockIds: ['cause', 'result'] });
  });
});
