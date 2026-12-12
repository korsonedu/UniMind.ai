import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { MemoryRouter } from 'react-router-dom';
import { toast } from 'sonner';
import { BlockStudyDialog } from '@/components/BlockStudyDialog';
import { ProjectBlockChatHeader } from '@/components/ProjectBlockChatHeader';
import { ProjectBlockLesson } from '@/components/ProjectBlockLesson';
import { ProjectBlockStageFlow } from '@/components/stages/ProjectBlockStageFlow';
import type { StageItem } from '@/components/stages/types';
import { useLearnerLevel } from '@/components/stages/useLearnerLevel';
import { useProjectBlockStages } from '@/components/stages/useProjectBlockStages';
import { setLocale } from '@/i18n';
import { generateAtomMicroLesson, getAtomMicroLesson } from '@/lib/knowledgeBuilderApi';
import type { AdaptedBlock } from '@/lib/knowledgeBuilderLayout';
import { getStageSignals, postStageSignal, type StageSignalsResponse } from '@/lib/stageSignals';
import type { AtomMicroLessonResponse, KnowledgeTreeBuildDetail, LearnerLevel, LearningBlock, TreeAtomPoint } from '@/types/knowledgeBuilder';
import b07Script from '../../backend/knowledge_builder/tests/fixtures/408_b07_binary_tree.v2.json';

vi.mock('@/lib/stageSignals', () => ({ getStageSignals: vi.fn(), postStageSignal: vi.fn() }));
vi.mock('sonner', () => ({ toast: vi.fn() }));
vi.mock('@/pages/xiaoyu/xiaoYuChatContext', () => ({
  useXiaoYuChat: () => ({ chat: { messages: [] }, activate: vi.fn() }),
}));
vi.mock('@/lib/knowledgeBuilderApi', async importOriginal => ({
  ...await importOriginal<typeof import('@/lib/knowledgeBuilderApi')>(),
  getBlockResources: async () => ({ resources: [] }),
  generateAtomMicroLesson: vi.fn(),
  getAtomMicroLesson: vi.fn(),
}));

const atom: TreeAtomPoint = {
  id: 101, module: 1, code: 'B07-01', name: '二叉树性质与存储', parent_path: '', goal_type: '对比区分',
  goal_statement: '从占座位置区分满二叉树与完全二叉树，并能计算叶子数。', granularity_minutes: 3,
  cognitive_level: '理解', key_elements: [], prerequisites_hint: [], common_misconceptions: [], branch_condition: '',
  order: 1, kind: '概念', overview_role: 'concrete', point_question: '', parent_question: '', covered_concepts: [],
  source_support_count: 0, core_level: '', coverage_tier: '',
};
const block: LearningBlock = {
  id: 7, code: 'B07', short_title: atom.name, narrative_summary: atom.goal_statement, core_question: '',
  structure_type: '', intra_lines: [], layer: 1, contraction_group: '', is_entry_block: true, node_shape: {},
  order: 1, steps: [{ id: 71, step_index: 1, step_title: atom.name, step_role: '', branch_condition: '',
    intra_lines: [], step_atoms: [{ atom: atom.id, membership_type: 'core', position: 1 }] }],
};
const lesson: AtomMicroLessonResponse = {
  exists: true, id: 701, atom: atom.id, build: '408-stage-preview', version: 1, difficulty_tier: 'L1',
  difficulty_label: '基础速通', learner_level: 'novice', status: 'ready', is_source_grounded: false, citations: [],
  schema_version: 'v2', stages: b07Script.stages as StageItem[],
};

const unscheduled: StageSignalsResponse = { review_status: 'unscheduled', review_due_at: null, pitfalls: [] };

const tree = { id: lesson.build, blocks: [block], requirements: {} } as KnowledgeTreeBuildDetail;
const headerBlock = { id: block.id, code: block.code, shortTitle: block.short_title, steps: [] } as unknown as AdaptedBlock;
const noop = () => undefined;

function Preview({ projectId = 1, initialLevel = 'novice', showHeader = false, track = lesson }: {
  projectId?: number;
  initialLevel?: LearnerLevel;
  showHeader?: boolean;
  track?: AtomMicroLessonResponse;
}) {
  const level = useLearnerLevel(projectId, 1, initialLevel);
  const flow = useProjectBlockStages({ userId: 1, treeId: lesson.build, blockId: block.id, projectId, atomId: atom.id,
    lesson: level.level === 'review' ? track : lesson, learnerLevel: level.level });
  if (!flow) throw new Error('B07 must enter the normal v2 stage flow');
  return <>
    {showHeader && <ProjectBlockChatHeader tree={tree} block={headerBlock} learnerLevel={level} stageProgress={flow.progress}
      activeStepIndex={0} completedStepIndices={new Set()} skippedStepIndices={new Set()} mastery={false}
      navigationOpen={false} resourcesOpen={false} onOpenAtom={noop} onToggleNavigation={noop} onToggleResources={noop}
      onStepChange={noop} onBack={noop} />}
    <ProjectBlockStageFlow flow={flow} block={block} atom={atom} entries={[{ atom }]}
      onFinish={noop} onBack={noop} onOpenAssessment={noop} onSelectAtom={noop}
      onNeedScaffold={reason => level.selectLevel('novice', reason)} />
  </>;
}

function click(name: string | RegExp) {
  fireEvent.click(screen.getByRole('button', { name }));
}

beforeEach(() => setLocale('zh-CN'));

afterEach(() => {
  cleanup();
  localStorage.clear();
  vi.resetAllMocks();
});

it('shows B07 from the cached lesson while review signals load, then advances through all five acts', async () => {
  let finishSignalRead: ((state: StageSignalsResponse) => void) | undefined;
  vi.mocked(getStageSignals).mockImplementation(() => new Promise(resolve => { finishSignalRead = resolve; }));
  vi.mocked(postStageSignal).mockImplementation(async (_context, signal) =>
    signal.action === 'complete' && signal.stage_index === 4
      ? { ...unscheduled, review_status: 'scheduled', review_due_at: '2026-12-14T01:00:00Z' }
      : unscheduled);

  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><Preview /></QueryClientProvider>);

  expect(screen.getByRole('heading', { name: /倒过来长的文件夹/ })).toBeTruthy();
  expect(screen.queryByRole('heading', { name: '本幕要点' })).toBeNull();
  expect(getStageSignals).toHaveBeenCalled();
  await act(async () => finishSignalRead?.(unscheduled));

  click('左右孩子');
  click('左右位置');
  click(/继续下一幕|直接下一步|动手拼/);
  expect(screen.getByRole('heading', { name: /共点亮 7 个座位/ })).toBeTruthy();
  expect(screen.queryByText(/拼装完成 · 满二叉树/)).toBeNull();
  for (const seat of ['2', '3', '4', '5', '6', '7']) click(seat);
  expect(screen.getByText(/三层从上到下分别坐了 1、2、4 个结点/)).toBeTruthy();
  click(/继续拼下一种/);
  expect(screen.getByText(/已选 2 \/ 5/)).toBeTruthy();
  expect(screen.getByRole('heading', { name: /把 1～5 号座连续点亮/ })).toBeTruthy();
  for (const seat of ['3', '4', '6']) click(seat);
  expect(screen.getByText(/先补齐 1～5 号的空位/)).toBeTruthy();
  click('6');
  click('5');
  expect(screen.getByText(/编号从 1 到 5 连成一串/)).toBeTruthy();
  click(/继续下一幕|挑战.*左链/);

  expect(screen.getByRole('heading', { name: /属于哪一类/ })).toBeTruthy();
  click('满二叉树');
  expect(screen.getByRole('dialog')).toBeTruthy();
  expect(screen.getByText(/座位 1～7 全部点亮，第三层也填满。.*4 5 6 7/)).toBeTruthy();
  expect(screen.getByText(/只点亮 1～5，第三层的 6、7 号还空着。.*4 5 ○ ○/)).toBeTruthy();
  click('关闭术语卡');
  click(/两类都不属于/);
  click(/4 号位已经有结点，3 号位还空着/);
  click(/编号特征/);
  expect(screen.getByText('只看 1 到 n 号有没有跳号。')).toBeTruthy();
  click(/进入第 4 幕|继续下一幕/);

  expect(screen.getByRole('heading', { name: /切换三棵树/ })).toBeTruthy();
  click('加单叉（4 结点）');
  expect(screen.getByText(/总数仍是 2/)).toBeTruthy();
  click('再劈叉（6 结点）');
  expect(screen.getByText(/每增加一处双叉就净增一片叶子/)).toBeTruthy();
  click(/进入第 5 幕|继续下一幕/);

  expect(screen.getByRole('heading', { name: /先数叶子/ })).toBeTruthy();
  click(/11 个/);
  click(/所有结点都靠左排列/);
  click(/完成检验/);
  expect(screen.getByRole('heading', { name: /从第一直觉，到亲手完成检验/ })).toBeTruthy();
  expect(screen.getByText(/先选了「两类都不属于」/)).toBeTruthy();
  expect(screen.getByText(/成功完成换壳迁移，选出「11 个」/)).toBeTruthy();
  await waitFor(() => expect(screen.getByText(/首次闭卷回血在初通 72 小时后/)).toBeTruthy());
});

function renderLevelPreview(projectId = 1, initialLevel: LearnerLevel = 'novice', track?: AtomMicroLessonResponse) {
  vi.mocked(getStageSignals).mockResolvedValue(unscheduled);
  vi.mocked(postStageSignal).mockResolvedValue(unscheduled);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}>
    <Preview projectId={projectId} initialLevel={initialLevel} track={track} showHeader />
  </QueryClientProvider>);
}

it('switches from the warm-up to the classification question and keeps the preference by project', () => {
  const first = renderLevelPreview();
  expect(screen.getByRole('heading', { name: /倒过来长的文件夹/ })).toBeTruthy();
  click('⚡ 有基础');
  expect(screen.getByRole('button', { name: '⚡ 有基础' }).getAttribute('aria-pressed')).toBe('true');
  expect(screen.getByRole('button', { name: '第 1 幕' }).getAttribute('data-state')).toBe('skipped');
  expect(screen.getByRole('heading', { name: /属于哪一类/ })).toBeTruthy();
  first.unmount();

  const sameProject = renderLevelPreview();
  expect(screen.getByRole('heading', { name: /属于哪一类/ })).toBeTruthy();
  click('🌱 零基础');
  expect(screen.getByRole('heading', { name: /倒过来长的文件夹/ })).toBeTruthy();
  sameProject.unmount();

  renderLevelPreview(2);
  expect(screen.getByRole('button', { name: '🌱 零基础' }).getAttribute('aria-pressed')).toBe('true');
  expect(screen.getByRole('heading', { name: /倒过来长的文件夹/ })).toBeTruthy();
});

it('opens both example cards and restores the scaffold after two different terms in one act', () => {
  renderLevelPreview(1, 'review');
  click('满二叉树');
  expect(screen.getByRole('heading', { name: '✅ 正例' })).toBeTruthy();
  expect(screen.getByRole('heading', { name: '❌ 反例' })).toBeTruthy();
  click('关闭术语卡');
  click('满二叉树');
  click('关闭术语卡');
  expect(screen.getByRole('button', { name: '⚡ 有基础' }).getAttribute('aria-pressed')).toBe('true');

  click('完全二叉树');
  expect(screen.getByRole('dialog', { name: '完全二叉树' })).toBeTruthy();
  expect(toast).toHaveBeenCalledExactlyOnceWith(expect.stringContaining('补上术语图解'), expect.anything());
  click('关闭术语卡');
  expect(screen.getByRole('heading', { name: /倒过来长的文件夹/ })).toBeTruthy();
  expect(screen.getByRole('button', { name: '🌱 零基础' }).getAttribute('aria-pressed')).toBe('true');
});

it('does not combine term openings from different acts and switches after 有点晕', () => {
  renderLevelPreview(1, 'review');
  click('满二叉树');
  click('关闭术语卡');
  click(/两类都不属于/);
  click(/4 号位已经有结点，3 号位还空着/);
  click(/继续下一幕/);
  click('单叉');
  click('关闭术语卡');
  expect(screen.getByRole('button', { name: '⚡ 有基础' }).getAttribute('aria-pressed')).toBe('true');
  expect(toast).not.toHaveBeenCalled();

  click('有点晕');
  expect(screen.getByRole('heading', { name: /倒过来长的文件夹/ })).toBeTruthy();
  expect(toast).toHaveBeenCalledExactlyOnceWith(expect.stringContaining('从图解和动手练习开始'), expect.anything());
});

it('keeps the second term card open when the novice track has a different saved version', () => {
  renderLevelPreview(1, 'review', { ...lesson, version: 2, learner_level: 'review', stages: lesson.stages?.slice(2) });
  click('满二叉树');
  click('关闭术语卡');
  click('完全二叉树');
  expect(screen.getByRole('dialog', { name: '完全二叉树' })).toBeTruthy();
  expect(toast).not.toHaveBeenCalled();
  click('关闭术语卡');

  expect(screen.getByRole('heading', { name: /倒过来长的文件夹/ })).toBeTruthy();
  expect(toast).toHaveBeenCalledTimes(1);
});

it('resumes a failed lesson on retry and requests a fresh plan only for 换种讲法', async () => {
  const failed = { ...lesson, status: 'failed' as const, stages: undefined, error_message: '生成失败' };
  vi.mocked(getAtomMicroLesson).mockResolvedValue(failed);
  vi.mocked(generateAtomMicroLesson).mockResolvedValue(failed);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<MemoryRouter><QueryClientProvider client={client}>
    <BlockStudyDialog tree={{ ...tree, atoms: [atom] }} block={block}
      enableMicroLessons onClose={noop} onChanged={noop} />
  </QueryClientProvider></MemoryRouter>);
  fireEvent.click(await screen.findByRole('button', { name: '重新生成微课件' }));
  await waitFor(() => expect(generateAtomMicroLesson).toHaveBeenCalledExactlyOnceWith(lesson.build, atom.id, {
    regenerate: true, style: 'balanced',
  }));
  click(/换种讲法/);
  await waitFor(() => expect(generateAtomMicroLesson).toHaveBeenNthCalledWith(2, lesson.build, atom.id, {
    regenerate: true, restart: true, style: 'balanced',
  }));
});

it('requests a novice scaffold when the cached v2 version only has legacy stages', async () => {
  vi.mocked(getAtomMicroLesson).mockResolvedValue({ ...lesson, stages: lesson.stages?.slice(2) });
  vi.mocked(generateAtomMicroLesson).mockImplementation(() => new Promise(() => {}));
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}>
    <ProjectBlockLesson tree={tree} block={block} step={block.steps[0]} atom={atom} active canSend
      learnerLevel="novice" requireScaffold onSend={noop} onCheckAttempt={noop} renderActions={() => null} />
  </QueryClientProvider>);

  await waitFor(() => expect(generateAtomMicroLesson).toHaveBeenCalledExactlyOnceWith(lesson.build, atom.id, {
    regenerate: true, style: 'intuition', learner_level: 'novice',
  }));
  expect(screen.getByRole('status').textContent).toContain('正在准备零基础图解');
});

it('offers the update for an in-use lesson when the novice scaffold is missing', async () => {
  vi.mocked(getAtomMicroLesson).mockResolvedValue({
    ...lesson, stages: lesson.stages?.slice(2), upgrade_available: true, stale_reason: 'stale_protocol',
  });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}>
    <ProjectBlockLesson tree={tree} block={block} step={block.steps[0]} atom={atom} active canSend
      learnerLevel="novice" requireScaffold onSend={noop} onCheckAttempt={noop} renderActions={() => null} />
  </QueryClientProvider>);

  expect(await screen.findByRole('button', { name: '更新微课' })).toBeTruthy();
  expect(screen.getByText('有新版微课')).toBeTruthy();
  expect(generateAtomMicroLesson).not.toHaveBeenCalled();
});

it('keeps polling after a status-less GET and stops a hanging GET at the deadline', async () => {
  vi.useFakeTimers();
  try {
    let pollSignal: AbortSignal | undefined;
    vi.mocked(getAtomMicroLesson)
      .mockResolvedValueOnce({ ...lesson, exists: false, status: 'generating' })
      .mockResolvedValueOnce({ ...lesson, exists: false, status: undefined })
      .mockImplementation((_build, _atom, signal) => {
        pollSignal = signal;
        return new Promise(() => {});
      });
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(<QueryClientProvider client={client}>
      <ProjectBlockLesson tree={tree} block={block} step={block.steps[0]} atom={atom} active canSend
        learnerLevel="novice" onSend={noop} onCheckAttempt={noop} renderActions={() => null} />
    </QueryClientProvider>);

    await act(() => vi.advanceTimersByTimeAsync(10));
    expect(screen.getByRole('status').textContent).toContain('正在为本幕准备微课与快检');
    await act(() => vi.advanceTimersByTimeAsync(1_489));
    expect(getAtomMicroLesson).toHaveBeenCalledTimes(1);
    await act(() => vi.advanceTimersByTimeAsync(1));
    expect(getAtomMicroLesson).toHaveBeenLastCalledWith(lesson.build, atom.id, expect.any(AbortSignal), 'novice', 'intuition', true);
    expect(screen.getByRole('status').textContent).toContain('正在为本幕准备微课与快检');
    await act(() => vi.advanceTimersByTimeAsync(1_500));
    expect(pollSignal?.aborted).toBe(false);

    await act(() => vi.advanceTimersByTimeAsync(72_010));
    expect(pollSignal?.aborted).toBe(true);
    expect(screen.getByRole('alert').textContent).toBe('等待微课件生成超时，请重试。');
    expect(screen.getByRole('button', { name: '重新生成本幕微课' })).toBeTruthy();
    expect(generateAtomMicroLesson).not.toHaveBeenCalled();
  } finally {
    cleanup();
    vi.useRealTimers();
  }
});
