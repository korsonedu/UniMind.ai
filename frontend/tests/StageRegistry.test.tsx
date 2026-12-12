import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, renderHook, screen, waitFor, within } from '@testing-library/react';
import type { PropsWithChildren } from 'react';
import { t } from '@/i18n';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { BeforeAfterMirrorStage } from '@/components/stages/BeforeAfterMirrorStage';
import { StageRegistry, STAGE_REGISTRY } from '@/components/stages/StageRegistry';
import { StageSubmitScope } from '@/components/stages/StageSubmitButton';
import { ProjectBlockStageFlow } from '@/components/stages/ProjectBlockStageFlow';
import { useProjectBlockStages } from '@/components/stages/useProjectBlockStages';
import type { StageItem } from '@/components/stages/types';
import { hasAtomMicroLessonScaffold } from '@/lib/knowledgeBuilderApi';
import { getStageSignals, postStageSignal, type StageSignalsResponse } from '@/lib/stageSignals';
import type { AtomMicroLessonResponse, LearningBlock, TreeAtomPoint } from '@/types/knowledgeBuilder';

vi.mock('@/lib/stageSignals', () => ({
  getStageSignals: vi.fn(),
  postStageSignal: vi.fn(),
}));

const duel = {
  kind: 'scenario_duel',
  prompt: '官价一金兑十五银，市价一金兑十六银。买货先花哪一种？',
  options: [
    { id: 'gold', icon: '🪙', title: '先花金币', desc: '按官价结账省事', is_optimal: false },
    { id: 'silver', icon: '⚪', title: '先花银币，把金币藏起来', desc: '留金币到市场换银', is_optimal: true },
  ],
  reason_gate: {
    question: '现实里被大家优先花出去的劣币，劣在哪里？',
    options: [
      { id: 'purity', label: '银币成色更差', is_correct: false, misconception_tag: '误把成色当作判断标准' },
      { id: 'legal-ratio', label: '银币的法定价值高于实际价值', is_correct: true },
    ],
  },
  reveal: {
    summary: '法定比价偏离市场比价时，法定高估的货币挤满市场，低估的货币退出流通。',
    inline_terms: [{ term: '法定比价', definition: '法律规定两种货币的兑换比例。' }],
    compare_rows: [
      { dim: '角色定位', left: '法定高估的劣币', right: '法定低估的良币' },
      { dim: '持有人行为', left: '优先用银币结账', right: '把金币藏起来留待市价兑换' },
      { dim: '市场结局', left: '银币充斥流通市场', right: '金币退出日常交易' },
    ],
    left_title: '银币（法定高估）',
    right_title: '金币（法定低估）',
    folded_narration: '拿金币按官价支付只买到十五银的货，按市价换银后同样一金可以买到十六银的货。',
  },
} satisfies StageItem;

const trap = {
  kind: 'spot_the_trap',
  transfer_check: {
    prompt: '官价一美元兑六元，市场上一美元兑七元五角。居民会囤哪种钱？',
    options: [
      { id: 'dollar', label: '藏起美元，花本币', is_correct: true, feedback: '美元按官价结账会损失购买力。' },
      { id: 'local', label: '藏起本币，花美元', is_correct: false, feedback: '按官价花美元每次会少买一元五角的货。' },
    ],
  },
  trap_passage: {
    segments: [
      { id: 'context', text: '在双本位制下，', is_bug: false, clickable: false },
      { id: 'fact', text: '金银两种货币均具有无限法偿能力。', is_bug: false },
      { id: 'purity', text: '劣币是指磨损严重的低成色铸币。', is_bug: true, fix_note: '劣币的法定价值高于实际价值。' },
    ],
  },
} satisfies StageItem;

const sort = {
  kind: 'asset_sort',
  prompt: '把资产放进相应的货币层次',
  buckets: [
    { id: 'm0', title: 'M0（最活跃）', sub: '直接支付的现金' },
    { id: 'm1', title: 'M1（狭义货币）', sub: '包含企业活期存款' },
    { id: 'm2', title: 'M2（广义货币）', sub: '包含居民定期存款' },
  ],
  items: [
    { id: 'cash', label: '流通中的现金', target_bucket_id: 'm0', wrong_hint: '现金可以直接用于支付。' },
    { id: 'demand', label: '企业活期存款', target_bucket_id: 'm1', wrong_hint: '企业随时可以用活期账户付款。' },
    { id: 'time', label: '居民定期存款', target_bucket_id: 'm2', wrong_hint: '定期存款需要到期支取或办理提前支取。' },
  ],
} satisfies StageItem;

const slotBuilder = {
  kind: 'slot_builder', layout: 'slots', prompt: '只占 2 号座',
  slots: [{ id: 'one', label: '1 号座' }, { id: 'two', label: '2 号座' }],
  locked_ids: [], target_ids: ['two'], reveal_term: '第二个位置', reveal_note: '换一个位置试试。',
  wrong_hint: '试试 2 号座。',
  warmup: { prompt: '先坐 1 号座', target_ids: ['one'], reveal_term: '第一个位置', reveal_note: '先练习点亮位置。' },
} satisfies StageItem;

function clickButton(name: string | RegExp) {
  fireEvent.click(screen.getByRole('button', { name }));
}

function callbacks() {
  return { onStageComplete: vi.fn(), onMisconceptionHit: vi.fn() };
}

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.mocked(getStageSignals).mockReset();
  vi.mocked(postStageSignal).mockReset();
});

describe('StageRegistry', () => {
  it('dispatches an asset sort and completes after every asset is placed', () => {
    const events = callbacks();
    render(<StageRegistry stage={sort} stageNumber={1} {...events} />);
    expect(screen.getByRole('heading', { name: sort.prompt })).toBeTruthy();

    clickButton('流通中的现金');
    clickButton(/M2（广义货币）/);
    expect(screen.getByText('现金可以直接用于支付。', { exact: false })).toBeTruthy();
    expect(events.onStageComplete).not.toHaveBeenCalled();

    clickButton(/M0（最活跃）/);
    clickButton('企业活期存款');
    clickButton(/M1（狭义货币）/);
    clickButton('居民定期存款');
    clickButton(/M2（广义货币）/);
    clickButton(/完成归类/);
    expect(events.onStageComplete).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
      kind: 'asset_sort',
      placements: { cash: 'm0', demand: 'm1', time: 'm2' },
      firstPlacement: expect.objectContaining({ itemId: 'cash', bucketId: 'm2', correct: false }),
    }));
  });

  it('catches a render error, offers a clean point card and recovers for the next stage', () => {
    vi.spyOn(console, 'error').mockImplementation(() => undefined);
    vi.spyOn(STAGE_REGISTRY, 'scenario_duel').mockImplementation(() => {
      throw new Error('test renderer failure');
    });
    const events = callbacks();
    const { rerender } = render(<StageRegistry stage={duel} stageNumber={1}
      fallbackSummary="法定高估的货币更常被拿去支付。" fallbackPoints={['—', '按官价支付']} {...events} />);

    expect(screen.getByText('法定高估的货币更常被拿去支付。')).toBeTruthy();
    expect(screen.queryByText('—')).toBeNull();
    expect(screen.queryByText('test renderer failure')).toBeNull();
    expect(screen.getByText('按官价支付')).toBeTruthy();
    expect(events.onStageComplete).not.toHaveBeenCalled();
    clickButton(/继续学习/);
    expect(events.onStageComplete).toHaveBeenCalledExactlyOnceWith({ kind: 'degraded' });

    rerender(<StageRegistry stage={sort} stageNumber={2} {...events} />);
    expect(screen.getByRole('heading', { name: sort.prompt })).toBeTruthy();
  });

  it('directs a final scenario duel to the closing mirror', () => {
    const events = callbacks();
    render(<StageRegistry stage={duel} stageNumber={2} hasClosingMirror {...events} />);
    clickButton(/先花金币/);
    clickButton(/银币成色更差/);

    expect(screen.queryByRole('button', { name: /继续下一幕/ })).toBeNull();
    clickButton(t('查看我的认知对比 →'));
    expect(events.onStageComplete).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
      kind: 'scenario_duel', reasonId: 'purity', reasonCorrect: false,
    }));
  });

  it('keeps a terminal slot-builder warmup within the scene and exposes just the terminal action', () => {
    const events = callbacks();
    const terminalLabel = t('继续学习下一步 →');
    const scene = (submitted: boolean) => <StageSubmitScope action={{ label: terminalLabel, submitted }}>
      <StageRegistry stage={slotBuilder} stageNumber={1} {...events} />
    </StageSubmitScope>;
    const { rerender } = render(scene(false));

    clickButton(/1 号座/);
    expect(screen.queryByRole('button', { name: terminalLabel })).toBeNull();
    clickButton(/继续拼下一种/);
    expect(events.onStageComplete).not.toHaveBeenCalled();
    clickButton(/2 号座/);
    clickButton(terminalLabel);
    expect(events.onStageComplete).toHaveBeenCalledExactlyOnceWith({ kind: 'slot_builder', occupiedIds: ['two'] });

    rerender(scene(true));
    expect(screen.queryByRole('button', { name: terminalLabel })).toBeNull();
    expect(screen.queryByRole('button', { name: /继续下一幕|继续拼下一种/ })).toBeNull();
  });

  it('uses the same terminal action for a fallback scene', () => {
    const events = callbacks();
    const terminalLabel = t('完成本幕 →');
    render(<StageSubmitScope action={{ label: terminalLabel, submitted: false }}>
      <StageRegistry stage={{ kind: 'custom_sandbox' }} stageNumber={1} {...events} />
    </StageSubmitScope>);

    expect(screen.queryByRole('button', { name: /继续学习/ })).toBeNull();
    clickButton(terminalLabel);
    expect(events.onStageComplete).toHaveBeenCalledExactlyOnceWith({ kind: 'degraded' });
  });

  it('uses the point card for a stage that cannot be completed', () => {
    const events = callbacks();
    const inaccessibleTrap = {
      ...trap,
      trap_passage: { segments: trap.trap_passage.segments.map(segment => segment.is_bug ? { ...segment, clickable: false } : segment) },
    };
    render(<StageRegistry stage={inaccessibleTrap} stageNumber={1} fallbackSummary="核对法定比价与市场比价。" {...events} />);
    expect(screen.getByText('核对法定比价与市场比价。')).toBeTruthy();
    expect(screen.queryByText(trap.transfer_check.prompt, { exact: false })).toBeNull();
    clickButton(/继续学习/);
    expect(events.onStageComplete).toHaveBeenCalledExactlyOnceWith({ kind: 'degraded' });
  });
});

describe('ScenarioDuelStage', () => {
  it('reveals the question, mechanism, rows and narration one step at a time', () => {
    const events = callbacks();
    render(<StageRegistry stage={duel} stageNumber={1} {...events} />);
    expect(screen.queryByText(duel.reason_gate.question, { exact: false })).toBeNull();
    expect(screen.queryByRole('button', { name: '法定比价' })).toBeNull();
    expect(screen.queryByText('银币充斥流通市场')).toBeNull();

    clickButton(/先花金币/);
    expect(screen.getByText(duel.reason_gate.question, { exact: false })).toBeTruthy();
    expect(screen.queryByRole('button', { name: '法定比价' })).toBeNull();
    expect(events.onStageComplete).not.toHaveBeenCalled();

    clickButton(/银币的法定价值高于实际价值/);
    clickButton('法定比价');
    expect(within(screen.getByRole('dialog', { name: '法定比价' }))
      .getByText(duel.reveal.inline_terms[0].definition)).toBeTruthy();
    clickButton(t('关闭术语卡'));
    expect(screen.queryByText('优先用银币结账')).toBeNull();
    expect(screen.queryByText('银币充斥流通市场')).toBeNull();

    clickButton(/持有人行为/);
    expect(screen.getByText('优先用银币结账')).toBeTruthy();
    expect(screen.getByText('把金币藏起来留待市价兑换')).toBeTruthy();
    expect(screen.queryByText('银币充斥流通市场')).toBeNull();

    clickButton(/市场结局/);
    expect(screen.getByText('银币充斥流通市场')).toBeTruthy();
    expect(screen.getByText('金币退出日常交易')).toBeTruthy();

    expect(screen.queryByText(duel.reveal.folded_narration)).toBeNull();
    clickButton(/展开.*口播/);
    expect(screen.getByText(duel.reveal.folded_narration)).toBeTruthy();
  });
});

describe('SpotTheTrapStage', () => {
  it('archives the actual bug exactly once and requires a correct transfer answer before completion', () => {
    const events = callbacks();
    render(<StageRegistry stage={trap} stageNumber={3} {...events} />);
    const finish = screen.getByRole('button', { name: /完成检验/ }) as HTMLButtonElement;
    expect(finish.disabled).toBe(true);
    expect(screen.queryByRole('button', { name: '在双本位制下，' })).toBeNull();

    clickButton('金银两种货币均具有无限法偿能力。');
    expect(events.onMisconceptionHit).not.toHaveBeenCalled();
    clickButton('劣币是指磨损严重的低成色铸币。');
    expect(screen.getByText('劣币的法定价值高于实际价值。', { exact: false })).toBeTruthy();
    expect(events.onMisconceptionHit).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
      id: 'purity',
      detail: trap.trap_passage.segments[2].fix_note,
    }));
    clickButton('劣币是指磨损严重的低成色铸币。');
    expect(events.onMisconceptionHit).toHaveBeenCalledTimes(1);
    expect(finish.disabled).toBe(true);

    clickButton(/藏起本币，花美元/);
    expect(finish.disabled).toBe(true);
    clickButton(/藏起美元，花本币/);
    expect(finish.disabled).toBe(false);
    fireEvent.click(finish);
    expect(events.onStageComplete).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
      kind: 'spot_the_trap',
      transferAnswerId: 'dollar',
      transferAttempts: 2,
      caughtSegmentId: 'purity',
      trapAttempts: 2,
    }));
  });
});


const atom: TreeAtomPoint = {
  id: 101, module: 1, code: 'B001b-01', name: '格雷欣法则', goal_statement: '理解按官价支付时所产生的套利。',
  parent_path: '', goal_type: '概念', granularity_minutes: 3, cognitive_level: '理解', difficulty_tier: 'L1',
  key_elements: [], prerequisites_hint: [], common_misconceptions: [],
  branch_condition: '', order: 1, kind: '', overview_role: 'concrete',
  point_question: '', parent_question: '', covered_concepts: [], source_support_count: 1, core_level: '', coverage_tier: '',
};

const block: LearningBlock = {
  id: 201, code: 'B001b', short_title: '格雷欣法则', narrative_summary: atom.goal_statement, core_question: duel.prompt,
  structure_type: '', intra_lines: [], layer: 1, contraction_group: '', is_entry_block: true, node_shape: {}, order: 1,
  steps: [{ id: 301, step_index: 1, step_title: '比价与流通', step_role: '', branch_condition: '', intra_lines: [],
    step_atoms: [{ atom: atom.id, membership_type: 'core', position: 1 }] }],
};

const lesson: AtomMicroLessonResponse = {
  exists: true, id: 401, version: 1, atom: atom.id, build: 'finance-build',
  difficulty_tier: 'L1', difficulty_label: '基础', is_source_grounded: true, citations: [],
  schema_version: 'v2', stages: [duel, trap],
};

const unscheduled: StageSignalsResponse = { review_status: 'unscheduled', review_due_at: null, pitfalls: [] };
const signalContext = { buildId: lesson.build, atomId: atom.id, projectId: 17, blockId: block.id, lessonVersion: 1 };

it('keeps a planned review opening while retaining the legacy skip for unplanned scaffolding', () => {
  const planned: AtomMicroLessonResponse = {
    ...lesson, stages: [slotBuilder, duel], learner_level: 'review',
    teaching_plan: {
      knowledge_logic: { type: '整体与部分', elements: ['比价', '流通'], relation: '组合各个部分再看结论' },
      stage_plan: [
        { kind: 'slot_builder', action: '组合', goal: '选出构件', experiment: '' },
        { kind: 'scenario_duel', action: '应用', goal: '比较两种支付方案', experiment: '' },
      ],
    },
  };
  vi.mocked(getStageSignals).mockResolvedValue(unscheduled);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const { result, rerender } = renderHook((content: AtomMicroLessonResponse) => useProjectBlockStages({
    userId: 7, treeId: lesson.build, blockId: block.id, projectId: 17, atomId: atom.id,
    lesson: content, learnerLevel: 'review',
  }), {
    initialProps: planned,
    wrapper: ({ children }: PropsWithChildren) => <QueryClientProvider client={client}>{children}</QueryClientProvider>,
  });
  expect(result.current?.progress.index).toBe(0);
  expect(result.current?.progress.skipped?.size).toBe(0);
  rerender({ ...planned, version: 2, teaching_plan: undefined });
  expect(result.current?.progress.index).toBe(1);
  expect(result.current?.progress.skipped?.has(0)).toBe(true);
});

it('accepts a novice-specific plan starting with a scenario without forcing regeneration', () => {
  const novice: AtomMicroLessonResponse = { ...lesson, learner_level: 'novice', stages: [duel] };
  expect(hasAtomMicroLessonScaffold(novice)).toBe(false);
  expect(hasAtomMicroLessonScaffold({ ...novice, teaching_plan: {
    knowledge_logic: { type: '并列比较', elements: ['官价', '市价'], relation: '同一金币的两种换算方式' },
    stage_plan: [{ kind: 'scenario_duel', action: '比较', goal: '从日常支付情境认识比价', experiment: '' }],
  } })).toBe(true);
});

it('reopens only the weak atom on its first stage while retaining saved review and pitfall data', async () => {
  const reviewQuestion = { kind: 'choice', prompt: '哪种货币退出流通？', options: [] } as const;
  const pitfalls = [{ id: 9, title: '混淆官价与市场价', body: '比较两种比价。' }];
  vi.mocked(getStageSignals).mockResolvedValue({
    review_status: 'due', review_due_at: '2026-12-13T09:00:00Z',
    review_question: { ...reviewQuestion, options: [{ id: 'silver', label: '银币' }] }, pitfalls,
  });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const { result, rerender } = renderHook(({ atomId, restartToken }: { atomId: number; restartToken?: number }) =>
    useProjectBlockStages({
      userId: 7, treeId: lesson.build, blockId: block.id, projectId: 17, atomId,
      lesson: { ...lesson, atom: atomId }, restartToken,
    }), {
    initialProps: { atomId: atom.id },
    wrapper: ({ children }: PropsWithChildren) => <QueryClientProvider client={client}>{children}</QueryClientProvider>,
  });

  await waitFor(() => expect(result.current?.reviewQuestion?.prompt).toBe(reviewQuestion.prompt));
  act(() => result.current?.progress.onChange(1));
  rerender({ atomId: atom.id + 1 });
  act(() => result.current?.saveDuelDraft(0, { predictionId: 'silver' }));
  rerender({ atomId: atom.id, restartToken: 1 });
  expect(result.current?.progress.index).toBe(0);
  expect(result.current?.closedBook).toBe(false);
  expect(result.current?.pitfalls).toEqual(pitfalls);

  act(() => result.current?.saveDuelDraft(0, { predictionId: 'gold' }));
  rerender({ atomId: atom.id, restartToken: 1 });
  expect(result.current?.run.duelDrafts[0]?.predictionId).toBe('gold');
  rerender({ atomId: atom.id });
  expect(result.current?.reviewQuestion?.prompt).toBe(reviewQuestion.prompt);
  rerender({ atomId: atom.id + 1 });
  expect(result.current?.run.duelDrafts[0]?.predictionId).toBe('silver');
});

it('drops results for replaced stage IDs and keeps the atom mastery returned by the progress API', async () => {
  const pitfalls = [{ id: 9, title: '混淆官价与市场价', body: '比较两种比价。' }];
  vi.mocked(getStageSignals).mockResolvedValue({ ...unscheduled, review_status: 'mastered', pitfalls });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const { result, rerender } = renderHook(({ content }) => useProjectBlockStages({
    userId: 7, treeId: lesson.build, blockId: block.id, projectId: 17, atomId: atom.id, lesson: content,
  }), {
    initialProps: { content: { ...lesson, stages: [{ ...duel, stage_id: 'previous-duel' }, trap] } },
    wrapper: ({ children }: PropsWithChildren) => <QueryClientProvider client={client}>{children}</QueryClientProvider>,
  });

  await waitFor(() => expect(result.current?.reviewStatus).toBe('mastered'));
  act(() => result.current?.stepCompleted(0, { kind: 'degraded' }));
  expect(result.current?.progress.index).toBe(1);

  rerender({ content: { ...lesson, version: 2, stages: [{ ...duel, stage_id: 'updated-duel' }, trap] } });
  expect(result.current?.progress.index).toBe(0);
  expect(result.current?.run.results).toEqual({});
  await waitFor(() => expect(result.current?.reviewStatus).toBe('mastered'));
  expect(result.current?.pitfalls).toEqual(pitfalls);
});

function renderStageFlow(content = lesson, nextStep?: () => void) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });

  function Flow() {
    const flow = useProjectBlockStages({
      userId: 7, treeId: lesson.build, blockId: block.id, projectId: 17, atomId: atom.id, lesson: content,
    });
    if (!flow) throw new Error('The test lesson must enter the v2 stage flow.');
    return <>
      <p>{flow.progress.index + 1} / {flow.progress.total}</p>
      <ProjectBlockStageFlow flow={flow} block={block} atom={atom} entries={[{ atom }]}
        hasNextStep={!!nextStep} onFinish={nextStep ?? (() => undefined)} onBack={() => undefined} onOpenAssessment={() => undefined}
        onSelectAtom={() => undefined} />
    </>;
  }

  return render(<QueryClientProvider client={client}>
    <div className="um-agent-scroll"><Flow /></div>
  </QueryClientProvider>);
}

it('advances again when revisiting a saved middle scene without resubmitting it', async () => {
  vi.mocked(getStageSignals).mockResolvedValue(unscheduled);
  vi.mocked(postStageSignal).mockResolvedValue(unscheduled);
  renderStageFlow({ ...lesson, stages: [duel, slotBuilder] });

  clickButton(/先花金币/);
  clickButton(/银币的法定价值高于实际价值/);
  clickButton(/继续下一幕/);
  expect(await screen.findByRole('heading', { name: slotBuilder.warmup.prompt })).toBeTruthy();
  await waitFor(() => expect(vi.mocked(postStageSignal).mock.calls
    .filter(([, event]) => event.action === 'complete')).toHaveLength(1));

  clickButton(/上一幕/);
  expect(screen.getByRole('heading', { name: duel.prompt })).toBeTruthy();
  await act(async () => clickButton(/继续下一幕/));
  expect(screen.getByRole('heading', { name: slotBuilder.warmup.prompt })).toBeTruthy();
  expect(vi.mocked(postStageSignal).mock.calls.filter(([, event]) => event.action === 'complete')).toHaveLength(1);
});

it('waits for a successful retry before advancing an unscheduled terminal duel once', async () => {
  const next = vi.fn();
  vi.mocked(getStageSignals).mockResolvedValue(unscheduled);
  let attempts = 0;
  vi.mocked(postStageSignal).mockImplementation(async (_context, event) => {
    if (event.action === 'complete' && ++attempts === 1) throw new Error('offline');
    return unscheduled;
  });
  renderStageFlow({ ...lesson, stages: [duel] }, next);
  clickButton(/先花金币/);
  clickButton(/银币成色更差/);
  clickButton(t('继续学习下一步 →'));
  expect(await screen.findByRole('alert')).toBeTruthy();
  expect(next).not.toHaveBeenCalled();
  expect(screen.queryByRole('button', { name: t('继续学习下一步 →') })).toBeNull();
  clickButton(t('重试'));
  await waitFor(() => expect(next).toHaveBeenCalledTimes(1));
  expect(attempts).toBe(2);
  expect(screen.queryByRole('alert')).toBeNull();
});

describe('BeforeAfterMirrorStage in the Focus flow', () => {
  it('offers the interest recap without a test, mastery claim or review date', () => {
    const finish = vi.fn();
    render(<BeforeAfterMirrorStage results={[{ kind: 'degraded' }]} blockCode={block.code}
      interest onFinish={finish} />);
    expect(screen.getByRole('heading', { name: t('现在 · 你发现了什么') })).toBeTruthy();
    expect(screen.queryByText(/验证掌握|本块检测|初通完成|已验证的真实能力|72\s*小时/)).toBeNull();
    clickButton(t('查看本块小结 →'));
    expect(finish).toHaveBeenCalledTimes(1);
  });

  it('does not invent a first answer, verified ability or scheduled review for a skipped stage', () => {
    render(<BeforeAfterMirrorStage results={[{ kind: 'degraded' }]} blockCode={block.code}
      onFinish={() => undefined} />);
    expect(screen.getByText(/没有可回显的首幕预测/)).toBeTruthy();
    expect(screen.getByText(/通过本块检测继续验证/)).toBeTruthy();
    expect(screen.queryByText(/初通完成|72\s*小时/)).toBeNull();
  });

  it.each([
    ['先花金币', 'gold', '先花银币，把金币藏起来'],
    ['先花银币，把金币藏起来', 'silver', '先花金币'],
  ])('reflects the actual first prediction %s and verified transfer', async (prediction, choiceId, otherPrediction) => {
    vi.mocked(getStageSignals).mockResolvedValue(unscheduled);
    vi.mocked(postStageSignal).mockImplementation(async (_context, event) => {
      if (event.action === 'complete' && event.stage_index === 1) {
        return { review_status: 'scheduled', review_due_at: '2026-12-13T09:00:00Z', pitfalls: [] };
      }
      return unscheduled;
    });

    const { container } = renderStageFlow();
    const scroll = container.querySelector('.um-agent-scroll') as HTMLElement;
    await screen.findByRole('button', { name: new RegExp(prediction) });
    expect(screen.getByText('1 / 3')).toBeTruthy();

    clickButton(new RegExp(prediction));
    clickButton(/银币成色更差/);
    scroll.scrollTop = 200;
    clickButton(/进入第 2 幕|进入下一幕|继续下一幕/);
    expect(screen.getByText('2 / 3')).toBeTruthy();
    expect(scroll.scrollTop).toBe(0);
    await waitFor(() => expect(postStageSignal).toHaveBeenCalledWith(signalContext, {
      action: 'complete', stage_index: 0, choices: { prediction_id: choiceId, reason_id: 'purity' },
    }));

    clickButton(/藏起美元，花本币/);
    clickButton('劣币是指磨损严重的低成色铸币。');
    clickButton(t('完成检验，查看我的认知对比 →'));

    expect(screen.getByText('3 / 3')).toBeTruthy();
    const before = screen.getByText(/你的第一直觉/).parentElement as HTMLElement;
    expect(within(before).getByText(prediction, { exact: false })).toBeTruthy();
    expect(within(before).getByText('银币成色更差', { exact: false })).toBeTruthy();
    expect(within(before).queryByText(otherPrediction, { exact: false })).toBeNull();
    const after = screen.getByText(/已验证的真实能力/).parentElement as HTMLElement;
    expect(within(after).getByText('藏起美元，花本币', { exact: false })).toBeTruthy();
    expect(within(after).getByText('劣币是指磨损严重的低成色铸币。', { exact: false })).toBeTruthy();
    expect(await screen.findByText(/72\s*小时|72\s*h/i)).toBeTruthy();
  });
});
