import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { SlotStripCanvas } from '@/components/stages/canvases/SlotStripCanvas';

afterEach(cleanup);

it('shows pointers and the focus, swap and sorted states beside their positions', () => {
  render(<SlotStripCanvas items={[
    { id: 'a', label: '5', tone: 'focus' },
    { id: 'b', label: '2', tone: 'swap' },
    { id: 'c', label: '7', tone: 'sorted' },
  ]} pointers={[{ item_id: 'a', label: 'i' }, { item_id: 'b', label: 'j' }]} />);

  expect(screen.getByText('i').closest('.stage-slot-item')?.textContent).toContain('5');
  expect(screen.getByText('j').closest('.stage-slot-item')?.textContent).toContain('[1]');
  expect(screen.getByText('5').getAttribute('data-state')).toBe('focus');
  expect(screen.getByText('2').getAttribute('data-state')).toBe('swap');
  expect(screen.getByText('7').getAttribute('data-state')).toBe('sorted');
});

it('keeps locked positions occupied and reports other clicks by id', () => {
  const toggle = vi.fn();
  render(<SlotStripCanvas items={[{ id: 'a', label: '甲' }, { id: 'b', label: '乙' }]}
    activeIds={['a']} lockedIds={['a']} onToggle={toggle} />);

  const locked = screen.getByRole('button', { name: '甲' }) as HTMLButtonElement;
  expect(locked.disabled).toBe(true);
  expect(locked.getAttribute('aria-pressed')).toBe('true');
  fireEvent.click(locked);
  const empty = screen.getByRole('button', { name: '乙' });
  expect(empty.getAttribute('aria-pressed')).toBe('false');
  fireEvent.click(empty);
  expect(toggle).toHaveBeenCalledExactlyOnceWith('b');
});
