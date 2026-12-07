import { useState } from 'react';
import { QueryClientProvider } from '@tanstack/react-query';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { LearningPathSidebarContext, WorkbenchSidebarContext, WorkspaceSidebarHostContext } from '@/components/WorkspaceContext';
import { setLocale } from '@/i18n';
import api from '@/lib/api';
import { queryClient } from '@/lib/queryClient';
import type { LearningKnowledgeNode, LearningStage, ProjectLearning } from '@/lib/projectLearning';
import { XiaoYu } from '@/pages/XiaoYu';
import { XiaoYuChatProvider } from '@/pages/xiaoyu/XiaoYuChatProvider';
import { useAuthStore } from '@/store/useAuthStore';
import type { KnowledgeTreeBuildDetail, LearningBlock, TreeAtomPoint } from '@/types/knowledgeBuilder';

const { readChatStream } = vi.hoisted(() => ({ readChatStream: vi.fn() }));
vi.mock('@/lib/chatStream', () => ({ readChatStream }));

const projectId = 21;
const buildId = 'finance-tree';
const user = { id: 17, username: 'learner', nickname: 'Learner', role: 'student', avatar_url: '', avatar_style: '', avatar_seed: '', bio: '',
  allow_broadcast: false, show_others_broadcast: false, is_member: false, has_completed_initial_assessment: false } as const;

const makeBlock = (id: number, code: string, title: string): LearningBlock => ({
  id, code, short_title: title, narrative_summary: '', core_question: '', structure_type: '', intra_lines: [],
  layer: id === 10 ? 1 : 2, contraction_group: '', is_entry_block: id === 10, node_shape: {}, order: id,
  steps: [{ id: id * 10, step_index: 1, step_title: `${title}原理`, step_role: '', branch_condition: '', intra_lines: [],
    step_atoms: [{ atom: id * 100, membership_type: 'core', position: 0 }] }],
});
const blocks = [makeBlock(10, 'B01', '现金流折现'), makeBlock(20, 'B02', '债券久期')];
const makeAtom = (block: LearningBlock): TreeAtomPoint => ({
  id: block.id * 100, module: 1, code: `${block.code}A1`, name: `${block.short_title}计算`, goal_statement: '能完成计算',
  parent_path: '', goal_type: '', granularity_minutes: 5, cognitive_level: '', key_elements: [], prerequisites_hint: [],
  common_misconceptions: [], branch_condition: '', order: block.order, kind: '', overview_role: 'concrete',
  point_question: '', parent_question: '', covered_concepts: [], source_support_count: 0, core_level: '', coverage_tier: '',
});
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
  id: buildId, subject: '金融基础', status: 'COMPLETED', can_resume: false, current_stage: 'done', archetype: '',
  dispatch_profile: {}, requirements: {}, build_track: 'ungrounded', grounding_mode: 'ungrounded', project_id: projectId,
  parent_build_id: null, source_ids: [], version: 1, stats: {}, error_message: '', created_at: '', updated_at: '',
  completed_at: '', modules: [], atoms: blocks.map(makeAtom), atom_edges: [], block_edges: [], interfaces: [], blocks,
};
const alternativeTree: KnowledgeTreeBuildDetail = {
  ...tree, id: 'alternative-tree', subject: '金融项目的第二份图谱',
  blocks: [{ ...blocks[0], short_title: '净现值决策' }],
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
const noop = () => {};

function WorkbenchShell() {
  const location = useLocation();
  const [left, setLeft] = useState<HTMLDivElement | null>(null);
  const [right, setRight] = useState<HTMLDivElement | null>(null);
  const [learningOpen, setLearningOpen] = useState(false);
  const [workbenchOpen, setWorkbenchOpen] = useState(false);
  return <>
    <div data-testid="current-url">{location.pathname}{location.search}</div>
    <div ref={setLeft} data-testid="project-sidebar" />
    <div ref={setRight} id="um-right-panel" hidden={!learningOpen && !workbenchOpen} />
    <button id="sidebar-toolbox-trigger" onClick={() => setWorkbenchOpen(true)}>打开工具箱</button>
    <button type="button" onClick={() => setLearningOpen(true)}>打开学习路径</button>
    <WorkspaceSidebarHostContext.Provider value={{ host: left, enabled: true, collapsed: false, toggle: noop, expand: noop }}>
      <LearningPathSidebarContext.Provider value={{ host: learningOpen ? right : null, visible: learningOpen,
        open: () => setLearningOpen(true), close: () => setLearningOpen(false), openNotes: noop, setAvailable: noop }}>
        <WorkbenchSidebarContext.Provider value={{ host: workbenchOpen ? right : null, view: workbenchOpen ? 'studio' : null,
          toolboxOpenRequest: 0, open: () => setWorkbenchOpen(true), close: () => setWorkbenchOpen(false) }}>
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
    if (path === `/ai/projects/${projectId}/sources/`) return { data: { sources: [], total_count: 0, selected_count: 0, ready_count: 0 } };
    if (path === `/knowledge-builder/${buildId}/`) return { data: tree };
    if (path === `/knowledge-builder/${alternativeTree.id}/`) return { data: alternativeTree };
    if (path === `/knowledge-builder/${buildId}/blocks/20/resources/`) return { data: { source_alignments: [{
      id: 2, atom: null, source_title: '固定收益讲义', locator: '第 12 页', full_excerpt: '久期衡量价格对利率的敏感度。',
    }] } };
    if (path.endsWith('/micro-lesson/')) return { data: { exists: false } };
    if (path === '/knowledge-builder/') return { data: built ? [tree, ...additionalTrees] : additionalTrees };
    if (path === `/ai/projects/${projectId}/studio/`) return { data: { artifacts: [] } };
    if (path === `/ai/projects/${projectId}/question-banks/`) return { data: { project_id: projectId, banks: [] } };
    if (path === '/users/learning/access/') return { data: {} };
    if (path === '/notes/references/') return { data: { note_ids: [] } };
    if (path === '/notes/notebooks/') return { data: [] };
    throw new Error(`Unexpected GET ${path}`);
  });
  const post = vi.spyOn(api, 'post').mockImplementation(async path => {
    if (path === `/ai/projects/${projectId}/block-conversations/`) return { data: savedSession };
    if (path === `/ai/projects/${projectId}/learning/knowledge/`) {
      current = { ...current, pending_plan: { base_revision: current.revision, plan: {
        goal: '学习现金流折现', deadline: null, weekly_minutes: 60, stages: [firstStage],
      } } };
      return { data: current };
    }
    if (path === '/knowledge-builder/') return { data: { ...tree, status: 'PENDING' } };
    if (path === `/knowledge-builder/${failedTree.id}/resume/`) return { data: { ...failedTree, status: 'PENDING' } };
    throw new Error(`Unexpected POST ${path}`);
  });
  render(<QueryClientProvider client={queryClient}><MemoryRouter initialEntries={[`/xiaoyu?project=${projectId}`]}>
    <XiaoYuChatProvider><WorkbenchShell /></XiaoYuChatProvider>
  </MemoryRouter></QueryClientProvider>);
  return post;
}

const findGraph = () => screen.findByRole('region', { name: '知识结构画布' });
const blockSidebarButton = /^(未开始|进行中) B02 · 债券久期$/;
const durationLearningButton = /(?=.*债券久期)(?=.*进入学习)/;
const intakeTitle = '让我们一起来构建一个知识图谱';
const skipQuestionnaire = '跳过问答，直接默认构建';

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
  it('默认展开图谱，从知识块进入小宇后定位对应阶段，并返回图谱复用同一会话', async () => {
    const post = renderWorkbench();
    const graph = await findGraph();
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
    expect(path.getByRole('heading', { name: savedSession.title })).toBeTruthy();
    expect(path.getByText('债券久期计算')).toBeTruthy();
    expect(path.queryByText('现金流折现计算')).toBeNull();
    expect(await path.findByText('固定收益讲义 · 第 12 页')).toBeTruthy();
    expect(path.getByRole('button', { name: '小宇带练' })).toBeTruthy();
    expect(path.queryByRole('button', { name: /微课件/ })).toBeNull();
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
    fireEvent.click(reopened.getByRole('button', { name: '资源与任务' }));
    const study = within(await screen.findByRole('dialog', { name: /B02 · 债券久期.*第 2 层/ }));
    expect(study.getByRole('navigation', { name: '切换知识点' })).toBeTruthy();
    expect(study.getByRole('tab', { name: '学习资料', selected: true })).toBeTruthy();
    expect(study.getByRole('tab', { name: /项目检测/ })).toBeTruthy();
    expect(await study.findByRole('button', { name: /权威出处与延伸资源.*固定收益讲义/, expanded: true })).toBeTruthy();
    expect(study.getByRole('textbox', { name: '向小宇提问' })).toBeTruthy();
    expect(study.queryByRole('tab', { name: /微课件/ })).toBeNull();
    expect(vi.mocked(api.get).mock.calls.some(([url]) => url.includes('/micro-lesson/'))).toBe(false);
    expect(post.mock.calls.some(([url]) => url.includes('/micro-lesson/'))).toBe(false);
  });

  it('未建图谱时默认打开项目构建向导，也可以直接构建', async () => {
    const post = renderWorkbench({ built: false });
    const intake = await screen.findByRole('region', { name: intakeTitle });
    expect(screen.queryByRole('region', { name: '知识结构画布' })).toBeNull();
    expect(within(intake).getByRole('region', { name: '构建前需求引导' })).toBeTruthy();
    fireEvent.change(within(intake).getByRole('textbox', { name: '学习主题' }), { target: { value: '金融基础' } });
    fireEvent.click(within(intake).getByRole('button', { name: skipQuestionnaire }));
    await waitFor(() => expect(post).toHaveBeenCalledWith('/knowledge-builder/', expect.objectContaining({
      project_id: projectId, subject: '金融基础', source_ids: [], build_track: 'auto', archetype: 'auto',
    }), expect.any(Object)));
  });

  it('在右栏打开另一张已完成的图谱，中央画布切换且仍在当前项目路由', async () => {
    renderWorkbench({ additionalTrees: [alternativeTree] });
    const graph = within(await findGraph());
    expect(graph.getByRole('button', { name: durationLearningButton })).toBeTruthy();

    const panel = await openTreePanel();
    const card = panel.getByText(alternativeTree.subject).closest('li')!;
    const projectUrl = screen.getByTestId('current-url').textContent;
    fireEvent.click(within(card).getByRole('button', { name: '打开图谱' }));

    expect(await within(await findGraph()).findByRole('button', { name: /净现值决策.*进入学习/ })).toBeTruthy();
    expect(screen.getByTestId('current-url').textContent).toBe(projectUrl);
    expect(within(screen.getByTestId('project-sidebar')).getByRole('button', { name: /进入项目：金融基础项目/ })).toBeTruthy();
  });

  it('右栏的新建和补充需求重建共用中央向导，重建时显示原主题和需求', async () => {
    renderWorkbench({ additionalTrees: [failedTree] });
    await findGraph();
    const panel = await openTreePanel();
    const projectUrl = screen.getByTestId('current-url').textContent;
    fireEvent.click(panel.getByRole('button', { name: '新建知识图谱' }));
    const newIntake = within(await screen.findByRole('region', { name: intakeTitle }));
    expect(newIntake.getByRole<HTMLInputElement>('textbox', { name: '学习主题' }).value).toBe(project.name);
    expect(newIntake.getByRole('region', { name: '构建前需求引导' })).toBeTruthy();

    const reopenedPanel = await openTreePanel();
    fireEvent.click(reopenedPanel.getByRole('button', { name: '补充需求并重建' }));
    const rebuilt = within(await screen.findByRole('region', { name: intakeTitle }));
    expect(rebuilt.getByRole<HTMLInputElement>('textbox', { name: '学习主题' }).value).toBe(failedTree.subject);
    expect(rebuilt.getByText('掌握固定收益交易')).toBeTruthy();
    expect(rebuilt.getByText('收益率曲线')).toBeTruthy();
    expect(screen.getByTestId('current-url').textContent).toBe(projectUrl);
  });

  it('学习路径的生成知识结构入口打开当前项目的构建向导', async () => {
    renderWorkbench();
    await findGraph();
    fireEvent.click(screen.getByRole('button', { name: '打开学习路径' }));
    const path = within(await screen.findByRole('region', { name: '学习路径画布' }));
    fireEvent.click(await path.findByRole('button', { name: '知识关系' }));
    fireEvent.click(await path.findByRole('button', { name: '选择学习范围' }));
    const projectUrl = screen.getByTestId('current-url').textContent;
    fireEvent.click(await path.findByRole('button', { name: '生成知识结构' }));
    expect(await screen.findByRole('region', { name: intakeTitle })).toBeTruthy();
    expect(screen.getByTestId('current-url').textContent).toBe(projectUrl);
  });

  it('断点续建只提交原失败任务的续建操作', async () => {
    const post = renderWorkbench({ additionalTrees: [failedTree] });
    await findGraph();
    const panel = await openTreePanel();
    fireEvent.click(panel.getByRole('button', { name: '断点续建' }));
    await waitFor(() => expect(post).toHaveBeenCalledExactlyOnceWith(
      `/knowledge-builder/${failedTree.id}/resume/`, undefined, expect.any(Object),
    ));
  });

  it('只在调整学习范围时选块，提交范围后可继续进入知识块学习', async () => {
    const post = renderWorkbench();
    const graph = within(await findGraph());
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
    await findGraph();
    const sidebar = within(screen.getByTestId('project-sidebar'));
    fireEvent.click(await sidebar.findByRole('button', { name: blockSidebarButton }));
    await screen.findByRole('button', { name: /返回知识图谱/ });
    expect(post.mock.calls.filter(([url]) => url === `/ai/projects/${projectId}/block-conversations/`)).toHaveLength(0);
  });
});
