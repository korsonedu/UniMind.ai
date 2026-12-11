import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ComponentProps } from 'react';
import { BlockStudyDialog } from '@/components/BlockStudyDialog';
import { ProjectBlockLesson } from '@/components/ProjectBlockLesson';
import { WorkbenchCitationContext } from '@/components/workbench/workbenchCitations';
import { setLocale } from '@/i18n';
import { atomMicroLessonQueryKey } from '@/lib/knowledgeBuilderApi';
import { learningKey, type LearningActivityReference, type LearningPlan, type ProjectLearning } from '@/lib/projectLearning';
import type { AtomMicroLessonResponse, KnowledgeTreeBuildDetail, LearningBlock, SourceAlignmentItem, TreeAtomPoint } from '@/types/knowledgeBuilder';
import type { ProjectSourceSummary } from '@/types/workbench';

const api = vi.hoisted(() => ({
  blockAssessment: vi.fn(),
  ensureBlockProject: vi.fn(),
  generateAtomMicroLesson: vi.fn(),
  getAtomMicroLesson: vi.fn(),
  getBlockResources: vi.fn(),
}));

const chat = vi.hoisted(() => ({
  blockId: undefined as number | undefined,
  openProject: vi.fn(),
  setPageHooks: vi.fn(),
  activate: vi.fn(),
  doSend: vi.fn(),
}));

const microLessons = vi.hoisted(() => ({ override: undefined as boolean | undefined }));

vi.mock('@/lib/knowledgeBuilderApi', async importOriginal => {
  const actual = await importOriginal<typeof import('@/lib/knowledgeBuilderApi')>();
  return {
    ...actual,
    ...api,
    get KNOWLEDGE_MICRO_LESSONS_ENABLED() { return microLessons.override ?? actual.KNOWLEDGE_MICRO_LESSONS_ENABLED; },
  };
});

vi.mock('@/lib/workbenchApi', async importOriginal => ({
  ...await importOriginal<typeof import('@/lib/workbenchApi')>(),
  useWorkbenchSourceDetail: () => ({ isPending: true }),
}));

vi.mock('@/pages/xiaoyu/xiaoYuChatContext', () => ({
  useXiaoYuChat: () => ({
    openProject: chat.openProject,
    openingProject: false,
    setPageHooks: chat.setPageHooks,
    activate: chat.activate,
    chat: {
      bot: { id: 1 },
      initialized: true,
      projectId: 17,
      conversationId: 'live-conversation',
      learningActivity: chat.blockId === undefined ? undefined : { block_id: chat.blockId },
      loading: false,
      messages: [],
      doSend: chat.doSend,
    },
  }),
}));

vi.mock('@/store/useAuthStore', () => ({
  useAuthStore: (select: (state: { user: { id: number } }) => unknown) => select({ user: { id: 7 } }),
}));

const definition: TreeAtomPoint = {
  id: 11, module: 1, code: 'B-1-A', name: '贴现的定义', goal_statement: '说明未来现金的现值',
  parent_path: '', goal_type: '概念', granularity_minutes: 4, cognitive_level: '理解', difficulty_tier: 'L1',
  key_elements: [], prerequisites_hint: [], common_misconceptions: [],
  branch_condition: '', order: 1, kind: '', overview_role: 'concrete',
  point_question: '', parent_question: '', covered_concepts: [], source_support_count: 1, core_level: '', coverage_tier: '',
};

const calculation: TreeAtomPoint = {
  ...definition, id: 12, code: 'B-1-B', name: '计算现值', goal_statement: '根据折现率与期数计算现值',
  goal_type: '实操计算', granularity_minutes: 6, difficulty_tier: 'L3',
};

const block: LearningBlock = {
  id: 1, code: 'B-1', short_title: '贴现', narrative_summary: '将未来现金换算成今天的价值', core_question: '未来的钱今天值多少',
  structure_type: '', intra_lines: [], layer: 1, contraction_group: '', is_entry_block: true, node_shape: {}, order: 1,
  steps: [
    { id: 10, step_index: 1, step_title: '认识贴现', step_role: '', branch_condition: '', intra_lines: [],
      step_atoms: [{ atom: definition.id, membership_type: 'core', position: 1 }] },
    { id: 20, step_index: 2, step_title: '应用公式', step_role: '', branch_condition: '', intra_lines: [],
      step_atoms: [{ atom: calculation.id, membership_type: 'extension', position: 1 }] },
  ],
};

const tree: KnowledgeTreeBuildDetail = {
  id: 'finance-build', subject: '金融学', status: 'COMPLETED', requirements: {}, can_resume: false, current_stage: '',
  archetype: 'formula_derivation_chain', dispatch_profile: {}, build_track: 'full', grounding_mode: 'source_grounded',
  project_id: 17, parent_build_id: null, source_ids: [], version: 1, stats: {}, error_message: '',
  created_at: '2026-12-04T00:00:00Z', updated_at: '2026-12-04T00:00:00Z', completed_at: '2026-12-04T00:00:00Z',
  blocks: [block], atoms: [definition, calculation], modules: [], atom_edges: [], block_edges: [], interfaces: [],
};

const lesson: AtomMicroLessonResponse = {
  exists: true, atom: calculation.id, build: tree.id, difficulty_tier: 'L3', difficulty_label: '硬核攻坚',
  is_source_grounded: true, hook_summary: '折现率越高，给定未来现金的现值越低。',
  visuals: [{ type: 'data_card', payload: { title: '现值公式', items: [{ label: '现值', value: 'PV = FV / (1 + r)ⁿ' }] } }],
  quick_check: {
    question: '未来一年收到 110 元，折现率是 10%，现值是多少？',
    options: [{ key: 'A', label: '100 元' }, { key: 'B', label: '121 元' }],
    answer: 'A', explanation: '将未来值除以 1.1。',
  },
  citations: [{
    alignment_id: 4, source_id: 'book', project_source_id: 'project-book', source_chunk_id: 18,
    heading_path: '第一章 · 货币时间价值', title: '金融学教材', source_kind: 'pdf', section_title: '贴现',
    locator: 'P.12', quote: '将未来值折算为现值。', full_excerpt: '将未来值折算为现值。折现率体现了资金的机会成本。',
    url: 'https://example.com/finance.pdf', alignment_role: 'primary_textbook', is_verified: true,
  }],
};

const project: ProjectLearning = {
  project_id: 17, revision: 5, name: '金融学复习', conversation_id: 'project-default-conversation',
  instructions: '', server_time: '2026-12-04T00:00:00Z', planning_enabled: true, reminders_enabled: false,
  status: 'active', plan: {}, resources: [], current_stage: '', feedback: '', next_action: '', pending_plan: {},
  followup_at: null, followup_text: '', resume_at: null, events: [],
  knowledge: {
    algorithm: '', builder: { build_id: tree.id }, version_id: 29, path: null, recommendations: [],
    nodes: [{
      id: 'kb_1', title: block.short_title, outcome: block.narrative_summary, prerequisites: [], builder_block_ids: [block.id],
      citation: { resource_id: 1, revision: 1, quote: '', url: '', title: '', read_at: '2026-12-04T00:00:00Z' },
    }],
  },
};

const lessonCitation = lesson.citations[0];
const originalAlignment: SourceAlignmentItem = {
  id: lessonCitation.alignment_id, source_document: lessonCitation.source_id, project_source_id: lessonCitation.project_source_id,
  source_chunk_id: lessonCitation.source_chunk_id, heading_path: lessonCitation.heading_path, source_title: lessonCitation.title,
  source_kind: lessonCitation.source_kind, block: block.id, block_title: block.short_title,
  atom: calculation.id, atom_name: calculation.name, source_node_id: 'intro',
  section_title: lessonCitation.section_title, locator: lessonCitation.locator, source_url: lessonCitation.url,
  excerpt_quote: lessonCitation.quote, full_excerpt: lessonCitation.full_excerpt!,
  alignment_role: lessonCitation.alignment_role, match_reason: '', confidence: 1, is_verified: true,
  created_at: '', updated_at: '',
};
const newAlignment: SourceAlignmentItem = {
  ...originalAlignment, id: 10, source_document: 'aligned-report', project_source_id: 'aligned-report', source_chunk_id: 23,
  source_title: '项目现值讲义', excerpt_quote: '风险可以反映在折现率中。', full_excerpt: '风险可以反映在折现率中。图表展示了一组不同的折现率。',
  locator: 'P.5', source_url: '',
};
const projectSource: ProjectSourceSummary = {
  id: newAlignment.project_source_id, project_id: project.project_id, source_type: 'pdf', title: newAlignment.source_title,
  status: 'ready', mime_type: 'application/pdf', file_size: 50, error_message: '', source_url: '',
  course_id: null, companion_course_id: null, external_key: '', is_selected: true, summary: '', unit_count: 5,
  word_count: 200, duration_seconds: 0, metadata: {}, file_preview_url: null, companion_play_url: null,
  created_at: '', updated_at: '',
};

function renderInProject(
  currentProject = project,
  learningActivity?: LearningActivityReference,
  projectSources: ProjectSourceSummary[] = [],
  cachedAlignments?: SourceAlignmentItem[],
  connectBlockChat?: () => Promise<boolean>,
  options: Pick<ComponentProps<typeof BlockStudyDialog>, 'enableMicroLessons'> & {
    cachedMicroLesson?: AtomMicroLessonResponse;
    withStreamLesson?: boolean;
  } = {},
) {
  const { cachedMicroLesson, withStreamLesson, ...dialogOptions } = options;
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: 30_000 } } });
  client.setQueryData(learningKey(7, currentProject.project_id, 'zh-CN'), currentProject);
  if (cachedAlignments) {
    client.setQueryData(['knowledge-block-resources', 7, tree.id, block.id], { resources: [], source_alignments: cachedAlignments });
  }
  if (cachedMicroLesson) {
    client.setQueryData(atomMicroLessonQueryKey(7, tree.id, calculation.id), cachedMicroLesson);
  }
  const onClose = vi.fn();
  const onSelect = vi.fn();
  let dialogOpen = !withStreamLesson;
  const content = () => <QueryClientProvider client={client}>
    <MemoryRouter>
      <WorkbenchCitationContext.Provider value={{ conversationId: 'live-conversation', projectSources, onSelect }}>
        {withStreamLesson && <ProjectBlockLesson tree={tree} block={block} step={block.steps[1]}
          atom={calculation} style="balanced" active canSend onSend={vi.fn()} onCheckAttempt={vi.fn()} renderActions={() => null} />}
        {dialogOpen && <BlockStudyDialog inProjectWorkspace project={currentProject} tree={tree} block={block}
          initialAtomId={calculation.id} learningActivity={learningActivity} connectBlockChat={connectBlockChat}
          onClose={onClose} onChanged={vi.fn()} {...dialogOptions} />}
      </WorkbenchCitationContext.Provider>
    </MemoryRouter>
  </QueryClientProvider>;
  const view = render(content());
  const openStudyDialog = () => {
    dialogOpen = true;
    view.rerender(content());
  };
  return { onClose, onSelect, openStudyDialog, refresh: () => view.rerender(content()), ...view };
}

beforeEach(() => {
  vi.resetAllMocks();
  microLessons.override = true;
  chat.blockId = undefined;
  setLocale('zh-CN');
  api.getAtomMicroLesson.mockResolvedValue(lesson);
  api.getBlockResources.mockResolvedValue({ resources: [], source_alignments: [originalAlignment], internal_candidates: [], web_candidates: [] });
  api.blockAssessment.mockResolvedValue({});
  chat.doSend.mockResolvedValue(undefined);
});

afterEach(cleanup);

describe('Zen 学习流的点击优先微课', () => {
  const narration = '在市场逛一圈，你会发现商家对不同铸币有不同估价。'.repeat(10);
  const decision = {
    prompt: '法定金银比 1:15，市场 1:16，你先花哪种币？',
    options: [
      { label: '先花金币', feedback: '按法定比价花掉一枚金币，只能抵十五枚银币的货款。', is_optimal: false },
      { label: '先花银币', feedback: '用银币付款并留下金币，金币在市场上能换到更多银币。', is_optimal: true },
    ],
  };
  const previewLesson: AtomMicroLessonResponse = {
    exists: true, id: 51, version: 1, atom: calculation.id, build: tree.id, difficulty_tier: 'L2',
    difficulty_label: '理解应用', is_source_grounded: false, citations: [],
    hook_summary: '法定比价低估金币，金币会退出日常流通。',
    key_terms: [{ term: '法定比价', explanation: '由法令确定的两种铸币的兑换比例。' }],
    narration_script: narration,
    scenario_decision: decision,
    visuals: [{
      type: 'comparison_table',
      payload: {
        title: '同一笔货款的两种付法',
        columns: ['银币', '金币'],
        rows: [{ dimension: '市场估值', cells: ['法定高估', '法定低估'] }],
      },
    }],
  };

  function renderZenLesson(currentLesson = previewLesson) {
    const client = new QueryClient();
    client.setQueryData(atomMicroLessonQueryKey(7, tree.id, calculation.id, undefined, 'intuition'), currentLesson);
    return render(<QueryClientProvider client={client}>
      <ProjectBlockLesson tree={tree} block={block} step={block.steps[1]} atom={calculation}
        active canSend onSend={vi.fn()} onCheckAttempt={vi.fn()} renderActions={() => null} />
    </QueryClientProvider>);
  }

  it('首屏保留可点术语，长口播稿默认隐藏并可展开和收起', () => {
    const legacyHook = `法定比价决定当下如何结算。${'金币按两种价格估值，持有者要考虑用哪种币支付。'.repeat(3)}`;
    renderZenLesson({ ...previewLesson, hook_summary: legacyHook });

    const term = screen.getByRole('button', { name: '法定比价' });
    const hook = term.closest('p')?.textContent ?? '';
    expect(hook).toContain('法定比价决定当下如何结算。');
    expect(Array.from(hook).length).toBeLessThanOrEqual(50);
    expect(screen.queryByText(narration)).toBeNull();
    fireEvent.click(term);
    expect(within(screen.getByRole('dialog', { name: '法定比价' })).getByText('由法令确定的两种铸币的兑换比例。')).toBeTruthy();
    fireEvent.keyDown(term, { key: 'Escape' });

    fireEvent.click(screen.getByRole('button', { name: '展开详细例子', expanded: false }));
    expect(screen.getByText(narration)).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: '收起详细例子', expanded: true }));
    expect(screen.queryByText(narration)).toBeNull();
  });

  it('点击任一情景选项时原地显示对应反馈，并展开对比表', () => {
    renderZenLesson();

    const scenario = within(screen.getByRole('region', { name: decision.prompt }));
    const [spendGold, spendSilver] = decision.options;
    expect(screen.getByRole('button', { name: '展开对比表', expanded: false })).toBeTruthy();
    expect(screen.queryByRole('table')).toBeNull();
    expect(scenario.queryByText(spendGold.feedback)).toBeNull();
    expect(scenario.queryByText(spendSilver.feedback)).toBeNull();

    fireEvent.click(scenario.getByRole('button', { name: spendGold.label, pressed: false }));
    expect(scenario.getByRole('status').textContent).toContain(spendGold.feedback);
    expect(scenario.getByRole('button', { name: spendGold.label, pressed: true })).toBeTruthy();
    expect(screen.getByRole('button', { name: '收起对比表', expanded: true })).toBeTruthy();
    expect(within(screen.getByRole('table')).getByRole('cell', { name: '法定低估' })).toBeTruthy();

    fireEvent.click(scenario.getByRole('button', { name: spendSilver.label, pressed: false }));
    expect(scenario.getByRole('status').textContent).toContain(spendSilver.feedback);
    expect(scenario.queryByText(spendGold.feedback)).toBeNull();
  });

  it('未选择情景选项也可直接展开对比表', () => {
    renderZenLesson();

    fireEvent.click(screen.getByRole('button', { name: '展开对比表', expanded: false }));
    expect(within(screen.getByRole('table')).getByRole('cell', { name: '法定高估' })).toBeTruthy();
    for (const option of decision.options) {
      expect(screen.queryByText(option.feedback)).toBeNull();
    }
  });

  it('情景推演的首屏折叠快检和辅助图示，两者仍可打开', () => {
    const quickCheck = {
      question: '金币与银币按同一法定比价结算时，哪种币容易退出流通？',
      options: [{ key: 'A', label: '被低估的金币' }, { key: 'B', label: '被高估的银币' }],
      answer: 'A',
      explanation: '金币在流通中的法定价值偏低，持有人倾向留下金币。',
    };
    const diagram = {
      type: 'concept_diagram',
      payload: {
        title: '两种铸币的流向',
        nodes: [{ id: 'silver', label: '银币进入流通' }, { id: 'gold', label: '金币被留存' }],
      },
    };
    renderZenLesson({
      ...previewLesson,
      quick_check: quickCheck,
      visuals: [...previewLesson.visuals!, diagram],
    });

    const quickCheckTrigger = screen.getByText('30 秒快检题', { selector: 'summary' });
    const quickCheckDetails = quickCheckTrigger.closest('details')!;
    expect(quickCheckDetails.open).toBe(false);
    expect(screen.queryByRole('heading', { name: diagram.payload.title })).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: /展开对比表/, expanded: false }));
    expect(screen.getByRole('table')).toBeTruthy();
    expect(screen.getByRole('heading', { name: diagram.payload.title })).toBeTruthy();
    expect(quickCheckDetails.open).toBe(false);

    fireEvent.click(quickCheckTrigger);
    expect(quickCheckDetails.open).toBe(true);
    expect(within(quickCheckDetails).getByText(quickCheck.question)).toBeTruthy();
    expect(within(quickCheckDetails).getByRole('button', { name: /被低估的金币/ })).toBeTruthy();
  });

  it('空白对比表不产生展开入口，情景反馈仍可用', () => {
    const [visual] = previewLesson.visuals!;
    renderZenLesson({
      ...previewLesson,
      visuals: [{ ...visual, payload: {
        ...visual.payload, rows: [{ dimension: '市场估值', cells: ['—', ''] }],
      } }],
    });

    expect(screen.queryByRole('button', { name: /对比表/ })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: decision.options[1].label }));
    expect(screen.getByRole('status').textContent).toContain(decision.options[1].feedback);
    expect(screen.queryByRole('table')).toBeNull();
  });
});

describe('项目工作台中的原生微课件', () => {
  it('停用微课件时默认显示可用资料，且不读取或自动生成微课件', async () => {
    microLessons.override = undefined;
    renderInProject(project, undefined, [projectSource], undefined, undefined, { cachedMicroLesson: { ...lesson, exists: false } });

    expect(screen.getByRole('heading', { name: '学习资料' })).toBeTruthy();
    expect(screen.queryByRole('tablist')).toBeNull();
    expect(screen.getByRole('textbox', { name: '向小宇提问' })).toBeTruthy();
    const source = await screen.findByText('《金融学教材》');
    const trigger = within(source.closest('article')!).getByRole('button', { name: '查看原文切片' });
    fireEvent.click(trigger);
    expect(screen.getByText(lessonCitation.quote, { selector: 'mark' }).parentElement?.textContent).toBe(lessonCitation.full_excerpt);
    fireEvent.keyDown(trigger, { key: 'Escape' });
    expect(screen.queryByText(lessonCitation.quote, { selector: 'mark' })).toBeNull();
    expect(api.blockAssessment).not.toHaveBeenCalled();
    expect(api.getAtomMicroLesson).not.toHaveBeenCalled();
    expect(api.generateAtomMicroLesson).not.toHaveBeenCalled();
  });

  it('打开微课件时可为无资料知识点生成讲解', async () => {
    microLessons.override = undefined;
    api.getBlockResources.mockResolvedValue({ resources: [], source_alignments: [] });
    api.getAtomMicroLesson.mockResolvedValueOnce({ ...lesson, exists: false, citations: [] });
    api.generateAtomMicroLesson.mockResolvedValue({ ...lesson, is_source_grounded: false, citations: [] });
    renderInProject(project, undefined, [], undefined, undefined, { enableMicroLessons: true });
    expect(await screen.findByText(lesson.hook_summary)).toBeTruthy();
    expect(screen.getByText(/基于通用学科知识生成/)).toBeTruthy();
    expect(api.getAtomMicroLesson).toHaveBeenCalledWith(tree.id, calculation.id, expect.any(AbortSignal), undefined, 'balanced');
    expect(api.generateAtomMicroLesson).toHaveBeenCalledExactlyOnceWith(tree.id, calculation.id, { regenerate: false, style: 'balanced' });
  });

  it('切换风格读取独立课件，再切回时复用原课件', async () => {
    api.getAtomMicroLesson.mockImplementation(async (_tree, _atom, _signal, _level, style) => ({
      ...lesson, style, hook_summary: style === 'exam' ? '考试版课件' : '平衡版课件',
    }));
    renderInProject();
    expect(await screen.findByText('平衡版课件')).toBeTruthy();

    const style = screen.getByRole('combobox', { name: '微课件讲解风格' });
    fireEvent.change(style, { target: { value: 'exam' } });
    expect(await screen.findByText('考试版课件')).toBeTruthy();

    fireEvent.change(style, { target: { value: 'balanced' } });
    expect(await screen.findByText('平衡版课件')).toBeTruthy();
    expect(api.getAtomMicroLesson.mock.calls.map(call => call[4])).toEqual(['balanced', 'exam']);
    expect(api.generateAtomMicroLesson).not.toHaveBeenCalled();
  });

  it('打开弹窗微课件时复用学习流正在生成的同一课件分槽', async () => {
    const generation = Promise.withResolvers<AtomMicroLessonResponse>();
    api.getAtomMicroLesson.mockResolvedValueOnce({ ...lesson, exists: false });
    api.generateAtomMicroLesson.mockReturnValue(generation.promise);
    const { openStudyDialog } = renderInProject(project, undefined, [], undefined, undefined, { withStreamLesson: true });

    await waitFor(() => expect(api.generateAtomMicroLesson).toHaveBeenCalledExactlyOnceWith(
      tree.id, calculation.id, { regenerate: false, style: 'balanced' },
    ));
    openStudyDialog();
    expect((await screen.findByRole<HTMLButtonElement>('button', { name: '生成中…' })).disabled).toBe(true);
    expect(api.generateAtomMicroLesson).toHaveBeenCalledTimes(1);

    await act(async () => generation.resolve({ ...lesson, style: 'balanced' }));
    expect(await within(screen.getByRole('dialog')).findByText(lesson.hook_summary!)).toBeTruthy();
    expect(api.getAtomMicroLesson).toHaveBeenCalledTimes(1);
    expect(api.generateAtomMicroLesson).toHaveBeenCalledTimes(1);
  });

  it('从图谱打开微课件时等待目标块对话接入再发送问题', async () => {
    chat.blockId = 99;
    const connected = Promise.withResolvers<boolean>();
    const connectBlockChat = vi.fn(() => connected.promise);
    const { refresh } = renderInProject(project, undefined, [], undefined, connectBlockChat);
    await screen.findByRole('heading', { name: '现值公式' });
    expect(connectBlockChat).not.toHaveBeenCalled();

    fireEvent.change(screen.getByRole('textbox', { name: '向小宇提问' }), { target: { value: '带我算一道现值题' } });
    fireEvent.click(screen.getByRole('button', { name: '发送' }));
    await waitFor(() => expect(connectBlockChat).toHaveBeenCalledOnce());
    await act(async () => { connected.resolve(true); });
    expect(chat.doSend).not.toHaveBeenCalled();

    chat.blockId = block.id;
    refresh();
    await waitFor(() => expect(chat.doSend).toHaveBeenCalledExactlyOnceWith(expect.stringContaining('带我算一道现值题'), false, {
      learningActivity: { block_id: block.id, atom_id: calculation.id, node_id: 'kb_1', version_id: 29 }, preserveDraft: true,
    }));
  });

  it('打开所选原子点并显示图解、快检和教材原文', async () => {
    renderInProject();

    expect(await screen.findByRole('heading', { name: calculation.name })).toBeTruthy();
    expect(api.getAtomMicroLesson).toHaveBeenCalledWith(tree.id, calculation.id, expect.any(AbortSignal), undefined, 'balanced');
    expect(await screen.findByRole('heading', { name: '现值公式' })).toBeTruthy();
    expect(screen.getByText('30 秒快检题', { exact: false })).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'A. 100 元' }));
    expect(screen.getByText('✓ 答对了')).toBeTruthy();
    expect(screen.getByText(lesson.quick_check!.explanation, { exact: false })).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: /权威出处与延伸资源（1）/ }));
    fireEvent.click(screen.getByRole('button', { name: '查看原文切片' }));
    expect(screen.getByText(lessonCitation.quote, { selector: 'mark' }).parentElement?.textContent).toBe(lessonCitation.full_excerpt);
    expect(api.ensureBlockProject).not.toHaveBeenCalled();
    expect(chat.openProject).not.toHaveBeenCalled();
  });

  it.each([false, true])('在旧缓存课件内显示当前项目的原文切片（有旧引用 %s）', async hasStoredCitation => {
    const revokedCitation = { ...lessonCitation, alignment_id: 91, title: '已撤除资料', source_chunk_id: 45 };
    api.getAtomMicroLesson.mockResolvedValue({
      ...lesson, is_source_grounded: hasStoredCitation, citations: hasStoredCitation ? [lessonCitation, revokedCitation] : [],
    });
    api.getBlockResources.mockResolvedValue({ resources: [], source_alignments: [
      originalAlignment, newAlignment, { ...newAlignment, id: 11 },
      { ...newAlignment, id: 12, atom: definition.id, source_title: '另一 Atom 的资料', source_chunk_id: 33 },
      { ...newAlignment, id: 13, source_title: '外部参考', project_source_id: 'external', source_chunk_id: 34 },
    ] });
    const { onClose, onSelect } = renderInProject(project, undefined, [projectSource], [originalAlignment]);
    await screen.findByRole('heading', { name: '现值公式' });
    fireEvent.click(await screen.findByRole('button', { name: /权威出处与延伸资源（3）/ }));
    expect(api.getBlockResources).toHaveBeenCalledWith(tree.id, block.id, undefined, { includeCandidates: false });
    const alignedSource = screen.getByText('《项目现值讲义》').closest('article')!;
    expect(within(alignedSource).getByText(/已对齐项目资料/)).toBeTruthy();
    expect(screen.queryByText('《已撤除资料》')).toBeNull();
    expect(screen.queryByText('《另一 Atom 的资料》')).toBeNull();

    const externalSource = screen.getByText('《外部参考》').closest('article')!;
    const externalTrigger = within(externalSource).getByRole('button', { name: '查看原文切片' });
    fireEvent.click(externalTrigger);
    expect(screen.getByText(newAlignment.excerpt_quote, { selector: 'mark' })).toBeTruthy();
    expect(screen.queryByRole('button', { name: '在完整资料源中展开 →' })).toBeNull();
    fireEvent.keyDown(externalTrigger, { key: 'Escape' });

    fireEvent.click(within(alignedSource).getByRole('button', { name: '查看原文切片' }));
    expect(screen.getByText(newAlignment.excerpt_quote, { selector: 'mark' }).parentElement?.textContent).toBe(newAlignment.full_excerpt);
    expect(onSelect).not.toHaveBeenCalled();
    expect(onClose).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: '在完整资料源中展开 →' }));
    expect(onSelect).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ sourceId: projectSource.id, chunkId: 23, quote: newAlignment.excerpt_quote }));
    expect(onClose).toHaveBeenCalledOnce();
  });

  it('在资源抽屉中原地查看切片，展开完整资料时关闭资源抽屉', async () => {
    api.getBlockResources.mockResolvedValue({ resources: [], source_alignments: [newAlignment] });
    const { onClose, onSelect } = renderInProject(project, undefined, [projectSource]);
    fireEvent.click(screen.getByRole('button', { name: /资源抽屉/ }));
    const drawer = await screen.findByRole('dialog', { name: /权威出处与延伸资源管理/ });
    const trigger = await within(drawer).findByRole('button', { name: '查看原文切片' });

    fireEvent.click(trigger);
    expect(screen.getByText(newAlignment.excerpt_quote, { selector: 'mark' }).parentElement?.textContent).toBe(newAlignment.full_excerpt);
    fireEvent.keyDown(trigger, { key: 'Escape' });
    expect(screen.queryByText(newAlignment.excerpt_quote, { selector: 'mark' })).toBeNull();
    expect(screen.getByRole('dialog', { name: /权威出处与延伸资源管理/ })).toBe(drawer);
    expect(onSelect).not.toHaveBeenCalled();
    expect(onClose).not.toHaveBeenCalled();

    fireEvent.click(trigger);
    fireEvent.click(screen.getByRole('button', { name: '在完整资料源中展开 →' }));
    expect(screen.queryByRole('dialog', { name: /权威出处与延伸资源管理/ })).toBeNull();
    expect(onSelect).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ sourceId: projectSource.id, chunkId: 23 }));
    expect(onClose).toHaveBeenCalledOnce();
  });

  it('向当前会话发送带练请求，附带知识版本且保留主对话草稿', async () => {
    const { onClose, unmount } = renderInProject();
    expect(screen.getByText('已连入项目：金融学复习')).toBeTruthy();
    await screen.findByRole('heading', { name: '现值公式' });

    fireEvent.change(screen.getByRole('textbox', { name: '向小宇提问' }), { target: { value: '带我算一道现值题' } });
    fireEvent.click(screen.getByRole('button', { name: '发送' }));

    expect(chat.doSend).toHaveBeenCalledTimes(1);
    expect(chat.doSend).toHaveBeenCalledWith(expect.stringContaining('步骤：STEP 2 · 应用公式'), false, {
      learningActivity: { node_id: 'kb_1', version_id: 29 }, preserveDraft: true,
    });
    expect(chat.doSend.mock.calls[0][0]).toContain('掌握目标（goal_statement）：根据折现率与期数计算现值');
    expect(chat.doSend.mock.calls[0][0]).toContain('带我算一道现值题');

    fireEvent.click(screen.getByRole('button', { name: '返回项目工作台' }));
    expect(onClose).toHaveBeenCalledTimes(1);
    unmount();
    expect(chat.setPageHooks).not.toHaveBeenCalled();
    expect(chat.openProject).not.toHaveBeenCalled();
  });

  it('从待确认路径打开同一知识块时，带练使用待确认版本', async () => {
    const plan: LearningPlan = {
      goal: '金融学复习', deadline: null, weekly_minutes: 30,
      knowledge_path: { version_id: 29, targets: ['kb_1'], depth: 'apply' },
      stages: [{
        id: 'kb_stage_0', title: block.short_title, outcome: block.narrative_summary,
        task: '计算现值', prerequisites: [], sources: [], knowledge_nodes: ['kb_1'],
      }],
    };
    const pendingPlan: LearningPlan = {
      ...plan, knowledge_path: { version_id: 30, targets: ['kb_1'], depth: 'apply' },
    };
    const pendingActivity = { stage_id: 'kb_stage_0', node_id: 'kb_1', version_id: 30 };
    renderInProject({
      ...project,
      plan,
      current_stage: 'kb_stage_0',
      pending_plan: { plan: pendingPlan },
      knowledge: { ...project.knowledge!, path: plan.knowledge_path! },
    }, pendingActivity);

    expect(await screen.findByRole('heading', { name: '现值公式' })).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: /启动小宇交互带练/ }));
    expect(chat.doSend).toHaveBeenCalledWith(expect.stringContaining('应用公式'), false, {
      learningActivity: pendingActivity, preserveDraft: true,
    });

    expect(api.blockAssessment).not.toHaveBeenCalled();
  });

  it.each([
    ['计划范围外', { ...project, knowledge: { ...project.knowledge!, nodes: [] } }],
    ['项目暂停时', { ...project, status: 'paused' as const }],
  ])('%s仍支持看微课和询问小宇', async (_, currentProject) => {
    renderInProject(currentProject);
    expect(await screen.findByRole('heading', { name: '现值公式' })).toBeTruthy();
    expect(screen.getByText('已连入项目：金融学复习')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: /启动小宇交互带练/ }));
    expect(chat.doSend).toHaveBeenCalledTimes(1);

    expect(api.blockAssessment).not.toHaveBeenCalled();
    expect(api.ensureBlockProject).not.toHaveBeenCalled();
    expect(chat.openProject).not.toHaveBeenCalled();
    expect(chat.setPageHooks).not.toHaveBeenCalled();
  });
});
