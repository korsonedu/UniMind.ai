import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { ProjectKnowledgeGraph } from '@/components/ProjectKnowledgeGraph';
import { setLocale } from '@/i18n';
import api from '@/lib/api';
import { learningKey, type ProjectLearning } from '@/lib/projectLearning';
import type { KnowledgeTreeBuildDetail, LearningBlock } from '@/types/knowledgeBuilder';

const reviewedAt = '2026-12-09T14:00:00Z';
const block: LearningBlock = {
  id: 10, code: 'B10', short_title: '债券久期', narrative_summary: '', core_question: '',
  structure_type: '', intra_lines: [], layer: 1, contraction_group: '', is_entry_block: true, node_shape: {}, order: 1,
  steps: [{ id: 101, step_index: 1, step_title: '久期计算', step_role: '', branch_condition: '', intra_lines: [], step_atoms: [] }],
};
const tree: KnowledgeTreeBuildDetail = {
  id: 'finance-build', subject: '金融学', status: 'COMPLETED', can_resume: false, current_stage: 'done',
  archetype: 'institution_mechanism_theory', dispatch_profile: {}, requirements: {}, build_track: 'ungrounded',
  grounding_mode: 'ungrounded', project_id: 17, parent_build_id: null, source_ids: [], version: 1,
  stats: {}, error_message: '', created_at: '', updated_at: '', completed_at: '',
  modules: [], atoms: [], atom_edges: [], block_edges: [], interfaces: [], blocks: [block],
};
const project: ProjectLearning = {
  project_id: 17, revision: 5, name: '金融学复习', conversation_id: null, instructions: '', server_time: reviewedAt,
  planning_enabled: false, reminders_enabled: false, status: 'active', plan: {}, resources: [], current_stage: '',
  feedback: '', next_action: '', pending_plan: {}, followup_at: null, followup_text: '', resume_at: null, events: [],
  knowledge: {
    algorithm: '', builder: { build_id: tree.id }, version_id: 29, path: null, recommendations: [],
    nodes: [{
      id: 'kb_10', title: block.short_title, outcome: '', prerequisites: [], builder_block_ids: [block.id], learning_status: 'supported',
      citation: { resource_id: 1, revision: 1, quote: '', url: '', title: '', read_at: reviewedAt },
    }],
  },
};
const endpoint = `/knowledge-builder/${tree.id}/`;
const question = {
  block_id: block.id, block_title: block.short_title, prompt: '利率上升时，固定利率债券价格通常如何变化？',
  choices: ['下降', '上升'], correct_index: 0, explanation: '折现率上升会降低未来现金流的现值。',
};
const startLabel = '⚡ 3 分钟一键回血';

beforeEach(() => {
  setLocale('zh-CN');
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} });
  vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(760);
  vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockReturnValue(460);
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function renderGraph(readRetention: () => unknown) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  vi.spyOn(api, 'get').mockImplementation(async url => {
    if (url === endpoint) return { data: tree };
    if (url === `${endpoint}retention/`) return { data: await readRetention() };
    throw new Error(`Unexpected GET ${url}`);
  });
  const view = render(<QueryClientProvider client={client}>
    <ProjectKnowledgeGraph buildId={tree.id} project={project} mode="workbench" onProposal={vi.fn()} onOpenBlockChat={vi.fn()} />
  </QueryClientProvider>);
  return { ...view, client };
}

it.each([
  { state: 'fresh', retention: 85, label: '✓ 满血 85%' },
  { state: 'fading', retention: 64, label: '⏳ 褪色 64%' },
  { state: 'rusty', retention: 39, label: '🌫️ 生锈 39%' },
])('按 $state 记忆状态渲染卡片，并在需要回血时显示胶囊', async ({ state, retention, label }) => {
  const isDue = state !== 'fresh';
  renderGraph(() => ({
    blocks: { [block.id]: { state, retention, stability_days: 5, last_reviewed_at: reviewedAt } },
    due_block_ids: isDue ? [block.id] : [], streak_days: 0,
  }));

  const card = await screen.findByRole('article');
  await waitFor(() => expect(card.dataset.retentionState).toBe(state));
  expect(card.textContent).not.toContain(label);
  const capsuleButton = screen.queryByRole('button', { name: startLabel });
  if (isDue) {
    expect(capsuleButton).toBeTruthy();
    expect(screen.getByRole('button', { name: /10 秒回血.*债券久期/ }).title).toBe('10 秒回血');
  } else {
    expect(capsuleButton).toBeNull();
    expect(screen.queryByRole('button', { name: /10 秒回血.*债券久期/ })).toBeNull();
  }
});

it('点击单块回血时，只为该节点准备一道微题', async () => {
  const post = vi.spyOn(api, 'post').mockResolvedValue({ data: { questions: [question] } });
  renderGraph(() => ({
    blocks: { [block.id]: { state: 'rusty', retention: 39, stability_days: 5, last_reviewed_at: reviewedAt } },
    due_block_ids: [block.id], streak_days: 0,
  }));

  fireEvent.click(await screen.findByRole('button', { name: /10 秒回血.*债券久期/ }));
  const dialog = within(await screen.findByRole('dialog'));
  expect(await dialog.findByText(question.prompt)).toBeTruthy();
  expect(post.mock.calls[0]?.slice(0, 2)).toEqual([`${endpoint}recharge/`, { action: 'prepare', block_ids: [block.id] }]);
});

it('选错后可以立即重选，答对后无需等待刷新就能擦亮节点并收起胶囊', async () => {
  const updated = { state: 'fresh', retention: 100, stability_days: 9, last_reviewed_at: '2026-12-10T00:00:00Z' };
  const refreshed = Promise.withResolvers<unknown>();
  const readRetention = vi.fn().mockReturnValueOnce({
    blocks: { [block.id]: { state: 'fading', retention: 64, stability_days: 5, last_reviewed_at: reviewedAt } },
    due_block_ids: [block.id], streak_days: 0,
  }).mockReturnValue(refreshed.promise);
  const post = vi.spyOn(api, 'post').mockImplementation(async (url, payload) => {
    if (url === `${endpoint}recharge/` && payload.action === 'prepare') return { data: { questions: [question] } };
    if (url === `${endpoint}recharge/` && payload.action === 'complete') {
      return { data: { block_id: block.id, ...updated, next_review_days: 2, streak_days: 1 } };
    }
    throw new Error(`Unexpected POST ${url}`);
  });
  const { container } = renderGraph(readRetention);

  const card = (await screen.findByRole('button', { name: /10 秒回血.*债券久期/ })).closest('article');
  fireEvent.click(await screen.findByRole('button', { name: startLabel }));
  const dialog = within(await screen.findByRole('dialog'));
  expect(await dialog.findByText(question.prompt)).toBeTruthy();
  expect(post.mock.calls[0]?.[1]).toMatchObject({ action: 'prepare' });

  fireEvent.click(dialog.getByRole('button', { name: '上升' }));
  expect(await dialog.findByText('这次还没选对，再试一次。')).toBeTruthy();
  expect(post).toHaveBeenCalledTimes(1);
  expect(card?.dataset.retentionState).toBe('fading');

  fireEvent.click(dialog.getByRole('button', { name: '下降' }));
  expect(await dialog.findByText(/建议 2 天后复习/)).toBeTruthy();
  expect(post.mock.calls[1]?.[1]).toEqual({ action: 'complete', block_id: block.id, passed: true });
  expect(card?.dataset.retentionState).toBe('fresh');
  expect(card?.classList.contains('kb-retention-bloom')).toBe(true);
  expect(card?.textContent).not.toContain('10 秒回血');
  expect(container.querySelector('.kb-recharge-capsule')).toBeNull();

  await waitFor(() => expect(readRetention).toHaveBeenCalledTimes(2));
  fireEvent.click(dialog.getByRole('button', { name: '🏆 全部回血完成，回到满血图谱' }));
  expect(screen.queryByRole('dialog')).toBeNull();
  await act(async () => refreshed.resolve({ blocks: { [block.id]: updated }, due_block_ids: [], streak_days: 1 }));
  expect(screen.queryByRole('button', { name: startLabel })).toBeNull();
  expect(card?.dataset.retentionState).toBe('fresh');
});

it('通关后的闭卷回血由服务端逐次判分，答对后刷新项目长期掌握状态', async () => {
  const verifiedQuestion = {
    block_id: block.id, block_title: block.short_title, prompt: question.prompt, choices: question.choices, review_id: 42,
  };
  const updated = { state: 'fresh', retention: 100, stability_days: 9, last_reviewed_at: reviewedAt };
  const readRetention = vi.fn()
    .mockReturnValueOnce({
      blocks: { [block.id]: { state: 'fading', retention: 64, stability_days: 5, last_reviewed_at: reviewedAt } },
      due_block_ids: [block.id], assessment_due_block_ids: [block.id], streak_days: 0,
    })
    .mockReturnValue({ blocks: { [block.id]: updated }, due_block_ids: [], assessment_due_block_ids: [], streak_days: 1 });
  const post = vi.spyOn(api, 'post').mockImplementation(async (url, payload) => {
    if (url === `${endpoint}recharge/` && payload.action === 'prepare') return { data: { questions: [verifiedQuestion] } };
    if (url === `${endpoint}recharge/` && payload.action === 'complete') {
      if (payload.choice_index === 1) return { data: { passed: false, feedback: '想想折现率的方向。' } };
      return { data: {
        ...updated, passed: true, block_id: block.id, explanation: question.explanation, next_review_days: 2, streak_days: 1,
      } };
    }
    throw new Error(`Unexpected POST ${url}`);
  });
  const { client } = renderGraph(readRetention);
  const projectKey = learningKey(undefined, project.project_id, 'zh-CN');
  client.setQueryData(projectKey, project);

  expect(await screen.findByRole('button', { name: '⚡ 10 秒闭卷回血' })).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: /债券久期.*待闭卷回血.*闭卷回血/ }));
  const dialog = within(await screen.findByRole('dialog', { name: '⚡ 10 秒闭卷回血' }));
  expect(await dialog.findByText(question.prompt)).toBeTruthy();
  expect(dialog.queryByText(question.explanation)).toBeNull();

  fireEvent.click(dialog.getByRole('button', { name: '上升' }));
  expect(await dialog.findByText('想想折现率的方向。')).toBeTruthy();
  expect(post.mock.calls[1]?.[1]).toEqual({ action: 'complete', block_id: block.id, review_id: 42, choice_index: 1 });
  expect(dialog.queryByText('长期掌握')).toBeNull();
  expect(dialog.queryByText(question.explanation)).toBeNull();
  expect(client.getQueryState(projectKey)?.isInvalidated).toBe(false);

  fireEvent.click(dialog.getByRole('button', { name: '下降' }));
  expect(await dialog.findByText('长期掌握')).toBeTruthy();
  expect(dialog.getByText(question.explanation)).toBeTruthy();
  expect(post.mock.calls[2]?.[1]).toEqual({ action: 'complete', block_id: block.id, review_id: 42, choice_index: 0 });
  expect(client.getQueryState(projectKey)?.isInvalidated).toBe(true);
  expect(screen.queryByRole('button', { name: /10 秒回血.*债券久期/ })).toBeNull();
  expect(screen.queryByRole('button', { name: '⚡ 10 秒闭卷回血' })).toBeNull();
});
