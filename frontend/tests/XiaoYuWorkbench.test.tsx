import { TooltipProvider } from '@/components/ui/tooltip';
import { useCallback, useState } from 'react';
import { QueryClientProvider } from '@tanstack/react-query';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { LearningPathSidebarContext, WorkbenchSidebarContext, WorkspaceSidebarHostContext, type WorkbenchSidebarView } from '@/components/WorkspaceContext';
import { setLocale } from '@/i18n';
import api from '@/lib/api';
import { queryClient } from '@/lib/queryClient';
import type { LearningKnowledgeNode, LearningStage, ProjectLearning } from '@/lib/projectLearning';
import { XiaoYu } from '@/pages/XiaoYu';
import { XiaoYuChatProvider } from '@/pages/xiaoyu/XiaoYuChatProvider';
import { useAuthStore } from '@/store/useAuthStore';
import type { AtomMicroLessonResponse, KnowledgeTreeBuildDetail, LearningBlock, SourceAlignmentItem, TreeAtomPoint } from '@/types/knowledgeBuilder';
import type { ProjectSourceDetail, ProjectSourceSummary } from '@/types/workbench';

const { readChatStream } = vi.hoisted(() => ({ readChatStream: vi.fn() }));
vi.mock('@/lib/chatStream', () => ({ readChatStream }));

const projectId = 21;
const buildId = 'finance-tree';
const user = { id: 17, username: 'learner', nickname: 'Learner', role: 'student', avatar_url: '', avatar_style: '', avatar_seed: '', bio: '',
  is_member: false, has_completed_initial_assessment: false } as const;

const makeBlock = (id: number, code: string, title: string): LearningBlock => ({
  id, code, short_title: title, narrative_summary: '', core_question: '', structure_type: '', intra_lines: [],
  layer: id === 10 ? 1 : 2, contraction_group: '', is_entry_block: id === 10, node_shape: {}, order: id,
  steps: [{ id: id * 10, step_index: 1, step_title: `${title}原理`, step_role: '', branch_condition: '', intra_lines: [],
    step_atoms: [{ atom: id * 100, membership_type: 'core', position: 0 }] }],
});
const discountBlock = makeBlock(10, 'B01', '现金流折现');
discountBlock.steps[0].step_title = '先回答：现金流折现原理';
discountBlock.steps.push({
  ...discountBlock.steps[0], id: 101, step_index: 2, step_title: '再投资收益率',
  step_atoms: [{ atom: 1001, membership_type: 'core', position: 0 }],
});
const durationBlock = makeBlock(20, 'B02', '债券久期');
durationBlock.core_question = '债券价格对利率有多敏感？';
durationBlock.narrative_summary = '先理解利率风险和久期的含义，再用修正久期估算债券价格变动。';
durationBlock.steps[0].step_title = '先回答：怎样衡量利率风险？——理解债券价格与利率的关系——债券久期原理';
durationBlock.steps.push({
  id: 201, step_index: 2, step_title: '再回答：如何估计利率变动带来的影响？ -- 用久期估算价格变动',
  step_role: '', branch_condition: '', intra_lines: [
    { from_atom_code: 'B02A2', to_atom_code: 'B02A3', kind: 'progression', reason: '先用久期估算价格，再理解近似误差。' },
  ],
  step_atoms: [
    { atom: 2002, membership_type: 'extension', position: 0 },
    { atom: 2001, membership_type: 'core', position: 1 },
  ],
});
const blocks = [discountBlock, durationBlock];
const makeAtom = (block: LearningBlock): TreeAtomPoint => ({
  id: block.id * 100, module: 1, code: `${block.code}A1`, name: `${block.short_title}计算`, goal_statement: '能完成计算',
  parent_path: '', goal_type: '', granularity_minutes: 5, cognitive_level: '', key_elements: [], prerequisites_hint: [],
  common_misconceptions: [], branch_condition: '', order: block.order, kind: '', overview_role: 'concrete',
  point_question: '', parent_question: '', covered_concepts: [], source_support_count: 0, core_level: '', coverage_tier: '',
});
const reinvestmentAtom: TreeAtomPoint = {
  ...makeAtom(discountBlock), id: 1001, code: 'B01A2', name: '再投资收益率', goal_statement: '计算现金流再投资的预期收益率',
};
const modifiedDurationAtom: TreeAtomPoint = {
  ...makeAtom(durationBlock), id: 2001, code: 'B02A2', name: '修正久期', goal_statement: '用修正久期近似估算价格变动',
  key_elements: ['收益率与价格反向变动', '用久期乘以收益率变动'],
};
const convexityAtom: TreeAtomPoint = {
  ...makeAtom(durationBlock), id: 2002, code: 'B02A3', name: '债券凸性', goal_statement: '理解久期近似误差与凸性的关系',
};
const stage = (id: string, title: string, blockId: number): LearningStage => ({
  id, title, outcome: `${title}学习目标`, task: '', knowledge_nodes: [`kb_${blockId}`], prerequisites: [], sources: [],
});
const firstStage = stage('discount', '折现阶段', 10);
const secondStage = stage('duration', '久期阶段', 20);
const makeNode = (block: LearningBlock): LearningKnowledgeNode => ({
  id: `kb_${block.id}`, title: block.short_title, outcome: '', prerequisites: [], builder_block_ids: [block.id],
  builder_atoms: [{ id: block.id * 100, block_id: block.id, step_index: 1, title: `${block.short_title}计算`,
    step: block.steps[0].step_title, membership: 'core', outcome: '能完成计算' }],
  citation: { resource_id: 1, revision: 1, quote: '', url: '', title: '', read_at: '' },
});
const project: ProjectLearning = {
  project_id: projectId, revision: 2, conversation_id: null, name: '金融基础项目', instructions: '', status: 'active',
  planning_enabled: true, reminders_enabled: false, server_time: '', plan: { stages: [firstStage, secondStage] },
  resources: [], current_stage: firstStage.id, pending_plan: {}, feedback: '', next_action: '', followup_at: null,
  followup_text: '', resume_at: null, events: [], knowledge: { title: '金融基础', version_id: 4,
    builder: { build_id: buildId }, algorithm: '', path: { version_id: 4, targets: ['kb_10', 'kb_20'], depth: 'apply' },
    nodes: blocks.map(makeNode), recommendations: [] },
};
const tree: KnowledgeTreeBuildDetail = {
  id: buildId, subject: '金融基础', status: 'COMPLETED', can_resume: false, current_stage: 'completed', archetype: '',
  dispatch_profile: {}, requirements: {}, build_track: 'ungrounded', grounding_mode: 'ungrounded', project_id: projectId,
  parent_build_id: null, source_ids: [], version: 1, stats: {}, error_message: '', created_at: '', updated_at: '',
  completed_at: '', modules: [], atoms: [...blocks.map(makeAtom), reinvestmentAtom, modifiedDurationAtom, convexityAtom],
  atom_edges: [{ id: 1, from_atom: 2001, to_atom: 2002, edge_strength: 'strong', relation_label: '近似误差',
    rationale: '先用久期估算价格，再理解近似误差。', confidence: 1, similarity: 0 }],
  block_edges: [{ id: 1, from_block: 10, to_block: 20, edge_kind: 'unidirectional', directness_score: 1,
    hard_constraint_count: 0, hard_net: 0, similarity: 0, is_retained: true, exclusion_reason: '', rationale: '先掌握折现。' }],
  interfaces: [{ id: 1, block_edge: 1, from_block: 10, to_block: 20, from_atom: 1000, to_atom: 2000,
    target_step: 200, target_step_index: 1, interface_role: 'prerequisite_handoff', bridge_explanation: '用现金流现值衡量久期。' }],
  blocks,
};
const alternativeTree: KnowledgeTreeBuildDetail = {
  ...tree, id: 'alternative-tree', subject: '金融项目的第二份图谱',
  blocks: [{ ...blocks[0], short_title: '净现值决策' }],
  atom_edges: [], block_edges: [], interfaces: [],
};
const failedTree: KnowledgeTreeBuildDetail = {
  ...tree, id: 'failed-tree', subject: '债券估值实务', status: 'FAILED', can_resume: true,
  requirements: { learning_goal: '掌握固定收益交易', scope_inclusions: ['收益率曲线'] },
  error_message: '构建阶段超时',
};
const activity = { block_id: 20, stage_id: secondStage.id, version_id: 4 };
const savedSession = {
  conversation_id: 'duration-conversation', title: 'B02 · 债券久期', project_id: projectId,
  is_pinned: false, learning_activity: activity, updated_at: '2026-12-05T12:00:00Z',
};
const durationSource: ProjectSourceSummary = {
  id: 'fixed-income-lecture', project_id: projectId, source_type: 'pdf', title: '固定收益讲义', mime_type: 'application/pdf',
  file_size: 1024, source_url: '', course_id: null, companion_course_id: null, external_key: '', status: 'ready',
  error_message: '', is_selected: false, summary: '', unit_count: 1, word_count: 16, aligned_atom_count: 1,
  duration_seconds: 0, metadata: {}, file_preview_url: null, companion_play_url: null, created_at: '', updated_at: '',
};
const durationExcerpt = '久期衡量价格对利率的敏感度。';
const durationAlignment: SourceAlignmentItem = {
  id: 2, source_document: 'fixed-income-document', project_source_id: durationSource.id, source_chunk_id: 12,
  heading_path: '久期', source_title: durationSource.title, source_kind: 'pdf', block: 20, block_title: durationBlock.short_title,
  atom: 2000, atom_name: '债券久期计算', source_node_id: 'duration', section_title: '久期', locator: '第 12 页', source_url: '',
  excerpt_quote: durationExcerpt, full_excerpt: durationExcerpt, alignment_role: 'primary_textbook', match_reason: '',
  confidence: 1, is_verified: true, created_at: '', updated_at: '',
};
const durationSourceDetail: ProjectSourceDetail = {
  ...durationSource, chunks: [{
    id: 12, anchor_type: 'page', locator_label: '第 12 页', heading: '久期', chunk_index: 0, page_number: 12,
    slide_number: null, start_seconds: null, end_seconds: null, content: durationExcerpt, token_estimate: 16, metadata: {},
  }],
};
const microLessonSummary = '债券收益率小幅上升时，修正久期可用于估算价格跌幅。';
const noop = () => {};

function WorkbenchShell() {
  const location = useLocation();
  const [left, setLeft] = useState<HTMLDivElement | null>(null);
  const [learningHost, setLearningHost] = useState<HTMLDivElement | null>(null);
  const [workbenchHost, setWorkbenchHost] = useState<HTMLDivElement | null>(null);
  const [sidebarView, setSidebarView] = useState<WorkbenchSidebarView | 'learning-path' | null>(null);
  const openLearning = useCallback(() => setSidebarView('learning-path'), []);
  const closeSidebar = useCallback(() => setSidebarView(null), []);
  const learningOpen = sidebarView === 'learning-path';
  const workbenchView = learningOpen ? null : sidebarView;
  return <>
    <div data-testid="current-url">{location.pathname}{location.search}</div>
    <div ref={setLeft} data-testid="project-sidebar" />
    <div id="um-right-panel" hidden={sidebarView === null}>
      <div ref={setLearningHost} hidden={!learningOpen} />
      <div ref={setWorkbenchHost} hidden={!workbenchView} />
    </div>
    <button id="sidebar-toolbox-trigger" onClick={() => setSidebarView('studio')}>打开工具箱</button>
    <button type="button" onClick={openLearning}>打开学习路径</button>
    <WorkspaceSidebarHostContext.Provider value={{ host: left, enabled: true, collapsed: false, toggle: noop, expand: noop }}>
      <LearningPathSidebarContext.Provider value={{ host: learningHost, visible: learningOpen,
        open: openLearning, close: closeSidebar, openNotes: noop, setAvailable: noop }}>
        <WorkbenchSidebarContext.Provider value={{ host: workbenchHost, view: workbenchView,
          toolboxOpenRequest: 0, open: setSidebarView, close: closeSidebar }}>
          <XiaoYu />
        </WorkbenchSidebarContext.Provider>
      </LearningPathSidebarContext.Provider>
    </WorkspaceSidebarHostContext.Provider>
  </>;
}

function renderWorkbench({ built = true, saved = false, additionalTrees = [] }:
  { built?: boolean; saved?: boolean; additionalTrees?: KnowledgeTreeBuildDetail[] } = {}) {
  let current: ProjectLearning = built ? project : { ...project, status: 'preparing', plan: {}, current_stage: '', knowledge: undefined };
  vi.spyOn(api, 'get').mockImplementation(async path => {
    if (path === '/ai/bots/') return { data: [{ id: 1, name: '小宇', avatar: null, bot_type: 'planner' }] };
    if (path === '/ai/history/') return { data: [] };
    if (path === '/ai/conversations/') return { data: saved ? [savedSession] : [] };
    if (path === '/ai/projects/') return { data: [{ id: projectId, name: project.name, instructions: '' }] };
    if (path === `/ai/projects/${projectId}/learning/`) return { data: current };
    if (path === `/ai/projects/${projectId}/learning/knowledge/`) return { data: { maps: [] } };
    if (path === `/ai/projects/${projectId}/learning/tasks/`) return { data: { tasks: [] } };
    if (path === `/ai/projects/${projectId}/sources/`) return { data: { sources: [durationSource], total_count: 1, selected_count: 1, ready_count: 1 } };
    if (path === `/ai/projects/${projectId}/sources/${durationSource.id}/`) return { data: durationSourceDetail };
    if (path === `/knowledge-builder/${buildId}/` || path === `/knowledge-builder/${buildId}/status/`) return { data: tree };
    if (path === `/knowledge-builder/${alternativeTree.id}/`) return { data: alternativeTree };
    if (path === `/knowledge-builder/${buildId}/blocks/20/resources/`) return { data: { source_alignments: [durationAlignment] } };
    if (path === `/knowledge-builder/${buildId}/blocks/10/resources/`) return { data: { source_alignments: [] } };
    const lessonAtomId = Number(path.match(/\/atoms\/(\d+)\/micro-lesson\/$/)?.[1]);
    if (lessonAtomId) return { data: {
      exists: true, build: buildId, atom: lessonAtomId, difficulty_tier: 'L1', difficulty_label: '',
      is_source_grounded: lessonAtomId === 2000, hook_summary: lessonAtomId === 1000 ? '把不同时点的现金流换算到今天。' : microLessonSummary,
      citations: [], status: 'ready',
    } satisfies AtomMicroLessonResponse };
    if (path === '/knowledge-builder/') return { data: built ? [tree, ...additionalTrees] : additionalTrees };
    if (path === `/ai/projects/${projectId}/studio/`) return { data: { artifacts: [] } };
    if (path === `/ai/projects/${projectId}/question-banks/`) return { data: { project_id: projectId, banks: [] } };
    if (path === '/users/learning/access/') return { data: {} };
    if (path === '/notes/references/') return { data: { note_ids: [] } };
    if (path === '/notes/notebooks/') return { data: [] };
    throw new Error(`Unexpected GET ${path}`);
  });
  const post = vi.spyOn(api, 'post').mockImplementation(async (path, body) => {
    if (path === `/ai/projects/${projectId}/block-conversations/`) return { data: body.learning_activity.block_id === 20 ? savedSession : {
      ...savedSession, conversation_id: 'discount-conversation', title: 'B01 · 现金流折现',
      learning_activity: { block_id: 10, stage_id: firstStage.id, version_id: 4 },
    } };
    if (path === `/ai/projects/${projectId}/learning/knowledge/`) {
      current = { ...current, pending_plan: { base_revision: current.revision, plan: {
        goal: '学习现金流折现', deadline: null, weekly_minutes: 60, stages: [firstStage],
      } } };
      return { data: current };
    }
    if (path === '/knowledge-builder/') return { data: { ...tree, status: 'PENDING' } };
    if (path === `/knowledge-builder/${failedTree.id}/resume/`) return { data: { ...failedTree, status: 'PENDING' } };
    if (path === `/knowledge-builder/${buildId}/blocks/20/quiz/`) return { data: { assessment: null, preparation: null } };
    throw new Error(`Unexpected POST ${path}`);
  });
  render(<TooltipProvider><QueryClientProvider client={queryClient}><MemoryRouter initialEntries={[`/xiaoyu?project=${projectId}`]}>
    <XiaoYuChatProvider><WorkbenchShell /></XiaoYuChatProvider>
  </MemoryRouter></QueryClientProvider></TooltipProvider>);
  return post;
}

const findGraph = () => screen.findByRole('region', { name: '知识结构画布' });
const blockSidebarButton = /^(未开始|进行中) B02 · 债券久期$/;
const durationLearningButton = /(?=.*债券久期)(?=.*进入学习)/;
const studyDialogTitle = /B02 · 债券久期.*第 2 层/;
const intakeTitle = '构建知识图谱';
const skipQuestionnaire = '跳过问答，直接构建';

async function openGraphFromDirectory() {
  await screen.findByRole('region', { name: '项目对话' });
  const sidebar = within(screen.getByTestId('project-sidebar'));
  fireEvent.click(await sidebar.findByRole('button', { name: '知识结构图谱' }));
  return findGraph();
}

async function openTreePanel() {
  const panel = screen.queryByRole('region', { name: '知识母树' });
  if (panel) return within(panel);
  fireEvent.click(screen.getByRole('button', { name: '打开工具箱' }));
  fireEvent.click(await screen.findByRole('button', { name: /^知识母树/ }));
  return within(await screen.findByRole('region', { name: '知识母树' }));
}

beforeEach(() => {
  setLocale('zh-CN');
  useAuthStore.setState({ user });
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} });
  vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(850);
  vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockReturnValue(550);
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(null);
  vi.stubGlobal('requestAnimationFrame', (callback: FrameRequestCallback) => setTimeout(() => callback(performance.now()), 0));
  Object.defineProperty(HTMLElement.prototype, 'scrollIntoView', { configurable: true, value: vi.fn() });
  Object.defineProperty(HTMLElement.prototype, 'scrollTo', { configurable: true, value: vi.fn() });
  Object.defineProperty(HTMLDialogElement.prototype, 'showModal', { configurable: true,
    value(this: HTMLDialogElement) { this.open = true; } });
  Object.defineProperty(HTMLDialogElement.prototype, 'close', { configurable: true,
    value(this: HTMLDialogElement) { this.open = false; } });
  readChatStream.mockImplementation(async function* () {
    yield { done: true, full_content: '我们来计算债券久期。', message_id: 300 };
  });
});

afterEach(() => {
  cleanup();
  queryClient.clear();
  useAuthStore.setState({ user: null });
  localStorage.clear();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  readChatStream.mockReset();
  Reflect.deleteProperty(HTMLElement.prototype, 'scrollIntoView');
  Reflect.deleteProperty(HTMLElement.prototype, 'scrollTo');
  Reflect.deleteProperty(HTMLDialogElement.prototype, 'showModal');
  Reflect.deleteProperty(HTMLDialogElement.prototype, 'close');
});

describe('项目工作台', () => {
  it('从图谱进入知识块时在中栏导学，右栏展示项目目录，返回后复用同一会话', async () => {
    const post = renderWorkbench();
    const graph = await openGraphFromDirectory();
    const sidebar = within(screen.getByTestId('project-sidebar'));
    await sidebar.findByRole('button', { name: '知识结构图谱' });
    expect(sidebar.queryByRole('button', { name: /B01 · 现金流折现|B02 · 债券久期/ })).toBeNull();
    expect(screen.getByPlaceholderText('查找知识块或知识点')).toBeTruthy();
    expect(screen.getByRole('button', { name: /项目全局小宇对话/ })).toBeTruthy();
    expect(screen.queryByRole('region', { name: '学习路径画布' })).toBeNull();

    const enterLearning = within(graph).getByRole('button', { name: durationLearningButton });
    const card = enterLearning.closest('article')!;
    expect(within(card).getAllByRole('button')).toEqual([enterLearning]);
    expect(enterLearning.textContent).toContain('进入学习');
    fireEvent.click(enterLearning);
    const back = await screen.findByRole('button', { name: /返回知识图谱/ });
    await sidebar.findByRole('button', { name: blockSidebarButton });
    expect(sidebar.queryByRole('button', { name: /B01 · 现金流折现/ })).toBeNull();
    const chat = within(screen.getByRole('region', { name: '项目对话' }));
    expect(chat.getByRole('heading', { name: savedSession.title })).toBeTruthy();
    expect(chat.queryByRole('list', { name: '本块学习步骤' })).toBeNull();
    expect(await chat.findByRole('heading', { name: durationBlock.core_question })).toBeTruthy();
    const expandGuide = chat.getByRole('button', { name: '展开四步脉络导读 ▾', expanded: false });
    expect(chat.queryByText(durationBlock.narrative_summary)).toBeNull();
    fireEvent.click(expandGuide);
    expect(chat.getByText(durationBlock.narrative_summary)).toBeTruthy();
    fireEvent.click(chat.getByRole('button', { name: '收起四步脉络导读 ▴', expanded: true }));
    expect(chat.getByRole('button', { name: '展开四步脉络导读 ▾', expanded: false })).toBeTruthy();
    expect(chat.queryByText(durationBlock.narrative_summary)).toBeNull();
    const onboarding = chat.getByRole('group', { name: '本块递进步骤' });
    const firstStep = within(onboarding).getByRole('button', { name: 'STEP 1 债券久期原理', pressed: true });
    expect(firstStep.getAttribute('title')).toBe(durationBlock.steps[0].step_title);
    expect(screen.queryByRole('region', { name: '知识结构画布' })).toBeNull();
    fireEvent.click(chat.getByRole('button', { name: '全屏查看本块步骤图' }));
    const fullscreen = within(await screen.findByRole('dialog', { name: savedSession.title }));
    const stepSummary = fullscreen.getByText('本块学习步骤', { selector: 'summary' });
    const stepDetails = stepSummary.closest('details')!;
    expect(stepDetails.open).toBe(false);
    expect(fullscreen.getByLabelText('知识块步骤图')).toBeTruthy();
    fireEvent.click(stepSummary);
    expect(stepDetails.open).toBe(true);
    expect(within(fullscreen.getByRole('list', { name: '本块学习步骤' })).getByText(/第\s*1\s*步/)).toBeTruthy();
    fireEvent.click(stepSummary);
    expect(stepDetails.open).toBe(false);
    expect(fullscreen.queryByRole('button', { name: /微课件/ })).toBeNull();
    fireEvent.click(fullscreen.getByRole('button', { name: /退出全屏/ }));
    expect(screen.queryByLabelText('知识块步骤图')).toBeNull();

    const path = within(await screen.findByRole('region', { name: '学习路径画布' }));
    expect(path.getByRole('heading', { name: '项目全局学习路径 (0/2 块)' })).toBeTruthy();
    expect(path.getByRole('button', { name: /B01 · 现金流折现/ })).toBeTruthy();
    expect(path.getByText('当前学习中 · Step 0/2')).toBeTruthy();
    expect(path.queryByText('债券久期计算')).toBeNull();
    expect(path.queryByText(/^STEP 1\b/)).toBeNull();
    fireEvent.click(await path.findByText('本块已对齐的资料切片', { selector: 'summary' }));
    expect(await path.findByText('固定收益讲义 · 第 12 页')).toBeTruthy();
    const textarea = screen.getByRole('textbox', { name: '和小宇对话' });
    fireEvent.change(textarea, { target: { value: '如何计算债券久期？' } });
    fireEvent.click(screen.getByRole('button', { name: '发送消息' }));
    await waitFor(() => expect(readChatStream).toHaveBeenCalledWith(expect.objectContaining({ body: expect.objectContaining({
      conversation_id: savedSession.conversation_id, project_id: projectId, learning_activity: expect.objectContaining(activity),
    }) })));
    await screen.findByText('我们来计算债券久期。');
    fireEvent.click(back);
    await findGraph();
    fireEvent.click(await sidebar.findByRole('button', { name: blockSidebarButton }));
    await screen.findByText('我们来计算债券久期。');
    const createCalls = post.mock.calls.filter(([url]) => url === `/ai/projects/${projectId}/block-conversations/`);
    expect(createCalls).toHaveLength(1);
    expect(createCalls[0][1]).toMatchObject({ title: savedSession.title, learning_activity: expect.objectContaining(activity) });

    fireEvent.click(screen.getByRole('button', { name: '全屏查看本块步骤图' }));
    const reopened = within(await screen.findByRole('dialog', { name: savedSession.title }));
    expect(reopened.getByText('本块学习步骤', { selector: 'summary' }).closest('details')?.open).toBe(false);
    expect(reopened.getByText(/需要先会：B01 · 现金流折现计算/).title).toBe('用现金流现值衡量久期。');
    fireEvent.click(reopened.getByRole('button', { name: '资源与任务' }));
    const study = within(await screen.findByRole('dialog', { name: studyDialogTitle }));
    expect(study.getByRole('navigation', { name: '切换知识点' })).toBeTruthy();
    expect(study.getByRole('tab', { name: '学习资料', selected: true })).toBeTruthy();
    expect(study.getByRole('tab', { name: /项目检测/ })).toBeTruthy();
    expect(await study.findByRole('button', { name: /权威出处与延伸资源.*固定收益讲义/, expanded: true })).toBeTruthy();
    expect(study.getByRole('textbox', { name: '向小宇提问' })).toBeTruthy();
    expect(study.queryByRole('tab', { name: /微课件/ })).toBeNull();
    expect(vi.mocked(api.get).mock.calls.some(([url]) => url.includes('/micro-lesson/'))).toBe(false);
    expect(post.mock.calls.some(([url]) => url.includes('/micro-lesson/'))).toBe(false);
  });

  it('切换步骤和知识点，支持直达检测、查看微课件及从当前步骤开始对话', async () => {
    renderWorkbench();
    fireEvent.click(within(await openGraphFromDirectory()).getByRole('button', { name: durationLearningButton }));
    const chat = within(await screen.findByRole('region', { name: '项目对话' }));
    const steps = within(await chat.findByRole('group', { name: '本块递进步骤' }));
    expect(chat.getByText('能完成计算')).toBeTruthy();
    const secondStep = steps.getByRole('button', { name: 'STEP 2 用久期估算价格变动', pressed: false });
    expect(secondStep.getAttribute('title')).toBe(durationBlock.steps[1].step_title);
    fireEvent.click(secondStep);
    expect(steps.getByRole('button', { name: 'STEP 2 用久期估算价格变动', pressed: true })).toBeTruthy();
    expect(steps.getByRole('button', { name: 'STEP 1 债券久期原理', pressed: false })).toBeTruthy();
    expect(chat.getByRole('heading', { name: `当前第 2 步 · ${modifiedDurationAtom.name}` })).toBeTruthy();
    expect(chat.getByText(modifiedDurationAtom.goal_statement)).toBeTruthy();
    expect(chat.getByText(/收益率与价格反向变动/)).toBeTruthy();
    const atoms = within(chat.getByRole('group', { name: '本步知识点' }));
    fireEvent.click(atoms.getByRole('button', { name: convexityAtom.name }));
    expect(chat.getByRole('heading', { name: `当前第 2 步 · ${convexityAtom.name}` })).toBeTruthy();
    expect(chat.getByText(convexityAtom.goal_statement)).toBeTruthy();
    fireEvent.click(atoms.getByRole('button', { name: modifiedDurationAtom.name }));

    const aligned = await chat.findByRole('button', { name: /已对齐 1 处资料切片/ });
    fireEvent.click(chat.getByRole('button', { name: /直接做题自测/ }));
    const quiz = within(await screen.findByRole('dialog', { name: studyDialogTitle }));
    expect(quiz.getByRole('tab', { name: /项目检测/, selected: true })).toBeTruthy();
    expect(quiz.getByRole('button', { name: /修正久期/, pressed: true })).toBeTruthy();
    expect(vi.mocked(api.get).mock.calls.some(([url]) => url.includes('/micro-lesson/'))).toBe(false);
    fireEvent.click(quiz.getByRole('button', { name: 'Close' }));

    expect(chat.getByRole('button', { name: /查看微课件与原文切片 \(1\)/ })).toBeTruthy();
    fireEvent.click(aligned);
    const lesson = within(await screen.findByRole('dialog', { name: studyDialogTitle }));
    expect(lesson.getByRole('tab', { name: /原生微课件/, selected: true })).toBeTruthy();
    expect(await lesson.findByText(microLessonSummary)).toBeTruthy();
    fireEvent.click(lesson.getByRole('button', { name: /本块已对齐的资料切片 \(1\)/ }));
    expect(lesson.getByRole('button', { name: '查看原文切片' })).toBeTruthy();
    expect(vi.mocked(api.get)).toHaveBeenCalledWith(
      `/knowledge-builder/${buildId}/atoms/${modifiedDurationAtom.id}/micro-lesson/`, expect.anything(),
    );
    fireEvent.click(lesson.getByRole('button', { name: 'Close' }));

    expect(chat.getByRole('button', { name: /用通俗例子讲清「修正久期」/ })).toBeTruthy();
    expect(chat.getByRole('button', { name: /梳理本节的核心对比与关键要素/ })).toBeTruthy();
    expect(chat.getByRole('button', { name: /出一道 Step 2 概念辨析题考考我/ })).toBeTruthy();
    fireEvent.click(chat.getByRole('button', { name: /让小宇从 Step 2 开始带学/ }));
    await waitFor(() => expect(readChatStream).toHaveBeenCalledWith(expect.objectContaining({
      body: expect.objectContaining({ conversation_id: savedSession.conversation_id, learning_activity: expect.objectContaining(activity) }),
    })));
    const [{ body }] = readChatStream.mock.calls[0];
    for (const text of [durationBlock.short_title, durationBlock.steps[1].step_title, modifiedDurationAtom.name,
      modifiedDurationAtom.goal_statement, ...modifiedDurationAtom.key_elements, '判断或辨析']) {
      expect(body.message).toContain(text);
    }
    expect(chat.queryByRole('group', { name: '本块递进步骤' })).toBeNull();
    const compactSteps = within(await chat.findByRole('list', { name: '本块学习步骤' }));
    fireEvent.click(compactSteps.getByRole('button', { name: /STEP 2/ }));
    const compactLesson = within(await screen.findByRole('dialog', { name: studyDialogTitle }));
    expect(compactLesson.getByRole('heading', { name: modifiedDurationAtom.name })).toBeTruthy();
  });

  it('从右栏目录切换知识块，已对齐资料可定位原文，未对齐时可打开资料源', async () => {
    const post = renderWorkbench();
    fireEvent.click(within(await openGraphFromDirectory()).getByRole('button', { name: durationLearningButton }));
    const path = () => within(screen.getByRole('region', { name: '学习路径画布' }));
    const chat = within(await screen.findByRole('region', { name: '项目对话' }));
    fireEvent.click(await path().findByText('本块已对齐的资料切片', { selector: 'summary' }));
    fireEvent.click(path().getByText('固定收益讲义 · 第 12 页', { selector: 'summary' }));
    fireEvent.click(path().getByRole('button', { name: '打开原文' }));
    const sourceHeading = await screen.findByRole('heading', { name: durationSource.title });
    const sourcePanel = within(sourceHeading.closest<HTMLElement>('[role="tabpanel"]')!);
    const excerpt = await sourcePanel.findByText(durationExcerpt);
    expect(excerpt.closest('article')?.dataset.highlight).toBe('true');
    fireEvent.click(sourcePanel.getByRole('button', { name: '返回资料列表' }));
    fireEvent.click(screen.getByRole('button', { name: '打开学习路径' }));

    fireEvent.click(path().getByRole('button', { name: /B01 · 现金流折现/ }));
    expect(await chat.findByRole('heading', { name: 'B01 · 现金流折现' })).toBeTruthy();
    const steps = within(chat.getByRole('group', { name: '本块递进步骤' }));
    const discountStep = steps.getByRole('button', { name: 'STEP 1 现金流折现原理', pressed: true });
    expect(discountStep.getAttribute('title')).toBe(discountBlock.steps[0].step_title);
    expect(steps.getByRole('button', { name: 'STEP 2 再投资收益率', pressed: false }).getAttribute('title')).toBe('再投资收益率');
    expect(chat.queryByRole('button', { name: /四步脉络导读/ })).toBeNull();
    expect(post).toHaveBeenCalledWith(`/ai/projects/${projectId}/block-conversations/`, expect.objectContaining({
      learning_activity: expect.objectContaining({ block_id: 10, stage_id: firstStage.id }),
    }));
    expect(path().getByText('当前学习中 · Step 0/2')).toBeTruthy();
    const bindFromPath = await path().findByRole('button', { name: /本块暂未绑定专属资料/ });
    const bindFromChat = chat.getByRole('button', { name: /AI微课件已就绪.*绑定资料/ });
    fireEvent.click(chat.getByRole('button', { name: /查看本节 AI 微课件/ }));
    const unalignedLesson = within(await screen.findByRole('dialog', { name: /B01 · 现金流折现.*第 1 层/ }));
    expect(await unalignedLesson.findByText('把不同时点的现金流换算到今天。')).toBeTruthy();
    expect(unalignedLesson.getByText(/基于通用学科知识生成/)).toBeTruthy();
    fireEvent.click(unalignedLesson.getByRole('button', { name: 'Close' }));
    fireEvent.click(bindFromPath);
    expect(await screen.findByRole('heading', { name: '资料源' })).toBeTruthy();
    expect(screen.queryByRole('region', { name: '学习路径画布' })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: '打开学习路径' }));
    fireEvent.click(bindFromChat);
    expect(await screen.findByRole('heading', { name: '资料源' })).toBeTruthy();

    fireEvent.click(chat.getByRole('button', { name: /用通俗例子讲清「现金流折现计算」/ }));
    await waitFor(() => expect(readChatStream).toHaveBeenCalledWith(expect.objectContaining({
      body: expect.objectContaining({ conversation_id: 'discount-conversation', message: expect.stringContaining('用通俗例子讲清「现金流折现计算」') }),
    })));
    fireEvent.click(screen.getByRole('button', { name: '打开学习路径' }));
    fireEvent.click(path().getByRole('button', { name: '查看知识图谱' }));
    expect(await findGraph()).toBeTruthy();
  });

  it('从项目对话打开构图弹窗，提交后可以对话并打开完成的图谱', async () => {
    const post = renderWorkbench({ built: false });
    await screen.findByRole('region', { name: '项目对话' });
    expect(screen.queryByRole('dialog', { name: intakeTitle })).toBeNull();
    const sidebar = within(screen.getByTestId('project-sidebar'));
    fireEvent.click(await sidebar.findByRole('button', { name: '知识结构图谱' }));
    const intake = within(await screen.findByRole('dialog', { name: intakeTitle }));
    expect(intake.getByText(project.name)).toBeTruthy();
    expect(intake.queryByRole('textbox', { name: '学习主题' })).toBeNull();
    fireEvent.click(intake.getByRole('button', { name: skipQuestionnaire }));
    await waitFor(() => expect(post).toHaveBeenCalledWith('/knowledge-builder/', expect.objectContaining({
      project_id: projectId, subject: project.name, source_ids: [], build_track: 'auto', archetype: 'auto',
    }), expect.any(Object)));
    await screen.findByText('等待构建');
    expect(screen.queryByRole('dialog', { name: intakeTitle })).toBeNull();
    fireEvent.change(screen.getByRole('textbox', { name: '和小宇对话' }), { target: { value: '如何开始学习？' } });
    fireEvent.click(screen.getByRole('button', { name: '发送消息' }));
    await screen.findByText('我们来计算债券久期。');
    fireEvent.click(await screen.findByRole('button', { name: '打开图谱', exact: true }, { timeout: 4000 }));
    await findGraph();
  }, 8000);

  it('在右栏打开另一张已完成的图谱，中央画布切换且仍在当前项目路由', async () => {
    renderWorkbench({ additionalTrees: [alternativeTree] });
    const graph = within(await openGraphFromDirectory());
    expect(graph.getByRole('button', { name: durationLearningButton })).toBeTruthy();

    const panel = await openTreePanel();
    const card = panel.getByText(alternativeTree.subject).closest('li')!;
    const projectUrl = screen.getByTestId('current-url').textContent;
    fireEvent.click(within(card).getByRole('button', { name: '打开图谱' }));

    expect(await within(await findGraph()).findByRole('button', { name: /净现值决策.*进入学习/ })).toBeTruthy();
    expect(screen.getByTestId('current-url').textContent).toBe(projectUrl);
    expect(within(screen.getByTestId('project-sidebar')).getByRole('button', { name: /进入项目：金融基础项目/ })).toBeTruthy();
  });

  it('右栏的新建和补充需求重建共用弹窗，重建时保留原主题和需求', async () => {
    renderWorkbench({ additionalTrees: [failedTree] });
    await openGraphFromDirectory();
    const panel = await openTreePanel();
    const projectUrl = screen.getByTestId('current-url').textContent;
    fireEvent.click(panel.getByRole('button', { name: '新建知识图谱' }));
    const newIntake = within(await screen.findByRole('dialog', { name: intakeTitle }));
    expect(newIntake.getByText(project.name)).toBeTruthy();
    expect(newIntake.getByRole('region', { name: '构建前需求引导' })).toBeTruthy();

    fireEvent.click(newIntake.getByRole('button', { name: 'Close' }));
    const reopenedPanel = await openTreePanel();
    fireEvent.click(reopenedPanel.getByRole('button', { name: '补充需求并重建' }));
    const rebuilt = within(await screen.findByRole('dialog', { name: intakeTitle }));
    expect(rebuilt.getByText(failedTree.subject)).toBeTruthy();
    expect(rebuilt.getByText('掌握固定收益交易')).toBeTruthy();
    expect(rebuilt.getByText('收益率曲线')).toBeTruthy();
    expect(screen.getByTestId('current-url').textContent).toBe(projectUrl);
  });

  it('学习路径的生成知识结构入口打开当前项目的构建向导', async () => {
    renderWorkbench();
    await openGraphFromDirectory();
    fireEvent.click(screen.getByRole('button', { name: '打开学习路径' }));
    const path = within(await screen.findByRole('region', { name: '学习路径画布' }));
    fireEvent.click(await path.findByRole('button', { name: '知识关系' }));
    fireEvent.click(await path.findByRole('button', { name: '选择学习范围' }));
    const projectUrl = screen.getByTestId('current-url').textContent;
    fireEvent.click(await path.findByRole('button', { name: '生成知识结构' }));
    expect(await screen.findByRole('dialog', { name: intakeTitle })).toBeTruthy();
    expect(screen.getByTestId('current-url').textContent).toBe(projectUrl);
  });

  it('断点续建只提交原失败任务的续建操作', async () => {
    const post = renderWorkbench({ additionalTrees: [failedTree] });
    await openGraphFromDirectory();
    const panel = await openTreePanel();
    fireEvent.click(panel.getByRole('button', { name: '断点续建' }));
    await waitFor(() => expect(post).toHaveBeenCalledExactlyOnceWith(
      `/knowledge-builder/${failedTree.id}/resume/`, undefined, expect.any(Object),
    ));
  });

  it('只在调整学习范围时选块，提交范围后可继续进入知识块学习', async () => {
    const post = renderWorkbench();
    const graph = within(await openGraphFromDirectory());
    expect(screen.queryByRole('button', { name: '查看并确认学习路径' })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: '调整学习范围' }));

    const selected = graph.getByRole('button', { name: /债券久期/, pressed: true });
    fireEvent.click(selected);
    expect(graph.getByRole('button', { name: /债券久期/, pressed: false })).toBeTruthy();
    expect(graph.getByRole('button', { name: /现金流折现/, pressed: true })).toBeTruthy();
    expect(screen.queryByRole('region', { name: '项目对话' })).toBeNull();
    expect(post).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('button', { name: '取消调整' }));
    expect(graph.getByRole('button', { name: durationLearningButton })).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: '调整学习范围' }));
    fireEvent.click(graph.getByRole('button', { name: /债券久期/, pressed: true }));
    fireEvent.click(screen.getByRole('button', { name: '查看并确认学习路径' }));
    await waitFor(() => expect(post).toHaveBeenCalledWith(`/ai/projects/${projectId}/learning/knowledge/`, expect.objectContaining({
      action: 'from_build', build_id: buildId, block_ids: [10], revision: project.revision,
    })));
    const path = within(await screen.findByRole('region', { name: '学习路径画布' }));
    expect(await path.findByRole('heading', { name: '学习现金流折现' })).toBeTruthy();
    fireEvent.click(await graph.findByRole('button', { name: durationLearningButton }));
    await screen.findByRole('button', { name: /返回知识图谱/ });
  });

  it('重新打开项目时复用已绑定且尚未发消息的知识块会话', async () => {
    const post = renderWorkbench({ saved: true });
    await openGraphFromDirectory();
    const sidebar = within(screen.getByTestId('project-sidebar'));
    fireEvent.click(await sidebar.findByRole('button', { name: blockSidebarButton }));
    await screen.findByRole('button', { name: /返回知识图谱/ });
    expect(post.mock.calls.filter(([url]) => url === `/ai/projects/${projectId}/block-conversations/`)).toHaveLength(0);
  });
});
