import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { NodeEdgeCanvas } from '@/components/stages/canvases/NodeEdgeCanvas';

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
