import { fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { expect, it, vi } from 'vitest';
import { ToolStepGroup } from '@/components/AgentStepCard';
import type { AgentStep } from '@/types/toolRun';

vi.mock('@/components/ToolStepSphere', () => ({ ToolStepSphere: () => null }));

it('shows one live batch count and keeps retries in the expandable details', () => {
  const first: AgentStep = {
    run_id: 'run', call_id: 'first', round: 1, name: 'search_workbench_sources',
    label: '检索本轮选中的项目资料', status: 'failed', batch_index: 1, batch_size: 5,
  };
  const third: AgentStep = {
    ...first, call_id: 'third', status: 'running', batch_index: 3, retry_of: 'first',
  };
  const { container } = render(
    <MemoryRouter><ToolStepGroup steps={[first, third]} live /></MemoryRouter>,
  );
  const details = container.querySelector('details')!;
  const summary = details.querySelector('summary')!;
  expect(within(summary).getByText('(3/5)')).toBeTruthy();
  expect(details.open).toBe(false);
  fireEvent.click(summary);
  expect(details.open).toBe(true);
  expect(screen.getByText(/^(\(重试\)|\(Retry\))$/)).toBeTruthy();
});
