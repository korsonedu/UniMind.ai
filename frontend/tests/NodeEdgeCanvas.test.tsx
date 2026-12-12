import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { NodeEdgeCanvas } from '@/components/stages/canvases/NodeEdgeCanvas';
import { DiagramAnatomyStage } from '@/components/stages/DiagramAnatomyStage';

afterEach(cleanup);

const nodes = [{ id: 'a', label: '根' }, { id: 'b', label: '左' }, { id: 'c', label: '右' }];
const edges = [
  { id: 'ab', source_id: 'a', target_id: 'b' },
  { id: 'ac', source_id: 'a', target_id: 'c' },
];

it('automatically lays out a tree and highlights its nodes and edges', () => {
  const { container } = render(<NodeEdgeCanvas nodes={nodes} edges={edges} highlights={['b', 'ab']} />);
  const [root, left, right] = [...container.querySelectorAll('.stage-graph-node')];
  const [leftLine, rightLine] = [...container.querySelectorAll('line')];
  expect(Number(leftLine.getAttribute('y2'))).toBeGreaterThan(Number(leftLine.getAttribute('y1')));
  expect(Number(leftLine.getAttribute('x2'))).toBeLessThan(Number(rightLine.getAttribute('x2')));
  expect(new Set([root, left, right].map(node => node.getAttribute('transform'))).size).toBe(3);
  expect(left.getAttribute('data-selected')).toBe('true');
  expect(leftLine.getAttribute('data-state')).toBe('focus');
});

it('supports locked and toggled positions with mouse and keyboard', () => {
  const toggle = vi.fn();
  const { container, rerender } = render(<NodeEdgeCanvas nodes={nodes} edges={edges}
    activeIds={['a']} lockedIds={['a']} onToggle={toggle} pointers={[{ item_id: 'b', label: '当前' }]} />);
  const left = screen.getByRole('button', { name: '左' });
  expect(screen.getByRole('button', { name: '根' }).getAttribute('aria-disabled')).toBe('true');
  expect(screen.getByText(/当前/)).toBeTruthy();
  expect(left.getAttribute('aria-pressed')).toBe('false');
  fireEvent.click(screen.getByRole('button', { name: '根' }));
  fireEvent.click(left);
  fireEvent.keyDown(left, { key: 'Enter' });
  expect(toggle.mock.calls).toEqual([['b'], ['b']]);

  rerender(<NodeEdgeCanvas nodes={nodes} edges={edges} activeIds={['a', 'b']} lockedIds={['a']} onToggle={toggle} />);
  expect(left.getAttribute('aria-pressed')).toBe('true');
  expect(container.querySelector('line')?.getAttribute('data-occupied')).toBe('true');
});

it('renders cyclic and disconnected graph data without losing nodes or links', () => {
  const { container } = render(<NodeEdgeCanvas nodes={[...nodes, { id: 'isolated', label: '独立结点' }]}
    edges={[...edges, { id: 'ba', source_id: 'b', target_id: 'a' }, { id: 'cb', source_id: 'c', target_id: 'b' }]} />);
  expect(container.querySelectorAll('circle')).toHaveLength(4);
  expect(container.querySelectorAll('line')).toHaveLength(4);
  expect(new Set([...container.querySelectorAll('.stage-graph-node')].map(node => node.getAttribute('transform'))).size).toBe(4);
});

it('fits full labels in expanded circles and reserves room for siblings and pointers', () => {
  const labels = ['供给替代性', '设备与生产工艺相近度', '转产成本与速度'];
  const { container } = render(<NodeEdgeCanvas nodes={nodes.map((n, i) => ({ ...n, label: labels[i] }))}
    edges={edges} pointers={[{ item_id: 'b', label: '这里' }, { item_id: 'b', label: '当前指针' }]} />);
  const circles = [...container.querySelectorAll('circle')].map(c => Number(c.getAttribute('r')));
  const [left, right] = container.querySelectorAll('line');
  const texts = [...container.querySelectorAll('text:not(.stage-graph-pointer)')];
  expect(texts.map(t => t.textContent)).toEqual(labels);
  expect(texts.every(t => Number(t.getAttribute('font-size')) >= 14)).toBe(true);
  expect(texts[1].children.length).toBeGreaterThan(1);
  expect(circles[1]).toBeGreaterThan(circles[0]);
  expect(Number(right.getAttribute('x2')) - Number(left.getAttribute('x2'))).toBeGreaterThan(circles[1] + circles[2]);
  const pointer = screen.getByText('↓ 这里 · 当前指针');
  const pointerY = Number(left.getAttribute('y2')) + Number(pointer.getAttribute('y'));
  expect(pointerY).toBeGreaterThan(Number(left.getAttribute('y1')) + circles[0]);
  expect(pointerY).toBeLessThan(Number(left.getAttribute('y2')) - circles[1]);
});

it('links sibling dimensions to their explanations without assigning the shared topic to the last part', () => {
  const title = '两周内能否形成供给替代？';
  const { container } = render(<DiagramAnatomyStage stageNumber={1} onStageComplete={vi.fn()}
    onMisconceptionHit={vi.fn()} stage={{
      kind: 'diagram_anatomy', layout: 'node_edge', title, lead: '比较三项条件。',
      canvas_data: {
        nodes: [{ id: 'a', label: title }, { id: 'b', label: '设备工艺相近度' },
          { id: 'c', label: '转产成本与速度' }, { id: 'd', label: '短期新增供给能力' }, { id: 'm', label: '模具' }],
        edges: [...edges, { id: 'ad', source_id: 'a', target_id: 'd' },
          { id: 'bm', source_id: 'b', target_id: 'm' }, { id: 'cm', source_id: 'c', target_id: 'm' }],
      },
      parts: [
        { id: 'tech', label: '设备工艺相近度', highlight_ids: ['b', 'ab', 'm', 'bm'], analogy: '原有设备能否改用？' },
        { id: 'cost', label: '转产成本与速度', highlight_ids: ['c', 'ac', 'm', 'cm'], analogy: '改线要多久？' },
        { id: 'units', label: '短期新增供给能力', highlight_ids: ['d', 'ad'], analogy: '能及时交够货吗？' },
      ],
    }} />);
  const graph = within(screen.getByRole('group', { name: title }));
  const pills = within(screen.getByRole('group', { name: '零件标签' }));
  const topic = graph.getByRole('button', { name: title });
  expect(topic.getAttribute('aria-disabled')).toBe('true');
  fireEvent.click(topic);
  fireEvent.click(graph.getByRole('button', { name: '模具' }));
  expect(screen.getByText('原有设备能否改用？')).toBeTruthy();
  fireEvent.keyDown(graph.getByRole('button', { name: '转产成本与速度' }), { key: ' ' });
  expect(pills.getByRole('button', { name: '转产成本与速度' }).getAttribute('aria-pressed')).toBe('true');
  expect(screen.getByText('改线要多久？')).toBeTruthy();
  fireEvent.click(pills.getByRole('button', { name: '短期新增供给能力' }));
  expect(graph.getByRole('button', { name: '短期新增供给能力' }).getAttribute('aria-pressed')).toBe('true');
  expect(container.querySelectorAll('line')[2].getAttribute('data-state')).toBe('focus');
  expect(screen.getByText('能及时交够货吗？')).toBeTruthy();
});
