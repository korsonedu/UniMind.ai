import { useCallback, useState } from 'react';
import { QueryClientProvider } from '@tanstack/react-query';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { LearningPathSidebarContext, WorkbenchSidebarContext, WorkspaceFocusContext, WorkspaceSidebarHostContext, type WorkbenchSidebarView } from '@/components/WorkspaceContext';
import { setLocale } from '@/i18n';
import api from '@/lib/api';
import { queryClient } from '@/lib/queryClient';
import type { LearningKnowledgeNode, LearningStage, ProjectLearning } from '@/lib/projectLearning';
import { XiaoYu } from '@/pages/XiaoYu';
import { XiaoYuChatProvider } from '@/pages/xiaoyu/XiaoYuChatProvider';
import { useAuthStore } from '@/store/useAuthStore';
import type { KnowledgeTreeBuildDetail, LearningBlock, SourceAlignmentItem, TreeAtomPoint } from '@/types/knowledgeBuilder';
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
const knowledgePath = { version_id: 4, targets: ['kb_10', 'kb_20'], depth: 'apply' as const };
const project: ProjectLearning = {
  project_id: projectId, revision: 2, conversation_id: null, name: '金融基础项目', instructions: '', status: 'active',
  planning_enabled: true, reminders_enabled: false, server_time: '', plan: { stages: [firstStage, secondStage], knowledge_path: knowledgePath },
  resources: [], current_stage: firstStage.id, pending_plan: {}, feedback: '', next_action: '', followup_at: null,
  followup_text: '', resume_at: null, events: [], knowledge: { title: '金融基础', version_id: 4,
    builder: { build_id: buildId }, algorithm: '', path: knowledgePath,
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
type StreamingScenario = {
  intent?: 'quick_concept' | 'hands_on' | 'deep_exam';
  status: 'PENDING' | 'STREAMING' | 'COMPLETED';
  sourceAligned?: boolean;
  prioritized?: boolean;
  durationTitle?: string;
  rebuilt?: KnowledgeTreeBuildDetail;
};
const streamingBuild = ({ status, sourceAligned, prioritized, durationTitle, intent = 'quick_concept' }: StreamingScenario): KnowledgeTreeBuildDetail => ({
  ...tree,
  status,
  current_stage: status === 'STREAMING' ? 'streaming_blocks' : status === 'COMPLETED' ? 'completed' : '',
  requirements: { streaming_cold_start: true, intent_mode: intent, baseline_level: 'beginner' },
  learner_signal: { intent_mode: intent, baseline_level: 'beginner' },
  priority_block_codes: prioritized && status === 'STREAMING' ? ['B02'] : [],
  planned_blocks: status === 'PENDING' ? 0 : 2,
  completed_blocks: status === 'PENDING' ? 0 : status === 'STREAMING' ? 1 : 2,
  atoms: status === 'PENDING' ? [] : status === 'STREAMING' ? [makeAtom(discountBlock), reinvestmentAtom] : tree.atoms,
  atom_edges: status === 'COMPLETED' ? tree.atom_edges : [],
  block_edges: status === 'PENDING' ? [] : tree.block_edges,
  interfaces: status === 'COMPLETED' ? tree.interfaces : [],
  blocks: status === 'PENDING' ? [] : [
    { ...discountBlock, materialization_status: 'ready', materialization_error: '', priority: 0,
      has_source_alignment: sourceAligned },
    { ...durationBlock, short_title: durationTitle ?? durationBlock.short_title,
      materialization_status: status === 'COMPLETED' ? 'ready' : prioritized ? 'generating' : 'skeleton',
      materialization_error: '', priority: prioritized && status === 'STREAMING' ? 1 : 0,
      steps: status === 'STREAMING' ? [] : durationBlock.steps },
  ],
});
const entryProject: ProjectLearning = {
  ...project,
  plan: { stages: [firstStage] },
  knowledge: {
    ...project.knowledge!,
    path: { ...project.knowledge!.path!, targets: ['kb_10'] },
    nodes: [makeNode(discountBlock)],
  },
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
const noop = () => {};

function WorkbenchShell() {
  const location = useLocation();
  const [left, setLeft] = useState<HTMLDivElement | null>(null);
  const [learningHost, setLearningHost] = useState<HTMLDivElement | null>(null);
  const [workbenchHost, setWorkbenchHost] = useState<HTMLDivElement | null>(null);
  const [sidebarView, setSidebarView] = useState<WorkbenchSidebarView | 'learning-path' | null>(null);
  const [focusActive, setFocusActive] = useState(false);
  const [navigationOpen, setNavigationOpen] = useState(false);
  const openLearning = useCallback(() => setSidebarView('learning-path'), []);
  const closeSidebar = useCallback(() => setSidebarView(null), []);
  const learningOpen = sidebarView === 'learning-path';
  const workbenchView = learningOpen ? null : sidebarView;
  return <>
    <div data-testid="current-url">{location.pathname}{location.search}</div>
    <div ref={setLeft} data-testid="project-sidebar" hidden={focusActive && !navigationOpen} />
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
          <WorkspaceFocusContext.Provider value={{ active: focusActive, setActive: setFocusActive, navigationOpen, setNavigationOpen }}>
            <XiaoYu />
          </WorkspaceFocusContext.Provider>
        </WorkbenchSidebarContext.Provider>
      </LearningPathSidebarContext.Provider>
    </WorkspaceSidebarHostContext.Provider>
  </>;
}

function renderWorkbench({ built = true, saved = false, additionalTrees = [], currentTree = tree,
  currentProject = project, streaming, sourceSelected = false }:
  { built?: boolean; saved?: boolean; additionalTrees?: KnowledgeTreeBuildDetail[];
    currentTree?: KnowledgeTreeBuildDetail; currentProject?: ProjectLearning;
    streaming?: StreamingScenario; sourceSelected?: boolean;
  } = {}) {
  let current: ProjectLearning = built ? currentProject : { ...project, status: 'preparing', plan: {}, current_stage: '', knowledge: undefined };
  let created = false;
  const sources: ProjectSourceSummary[] = [{ ...durationSource, is_selected: sourceSelected }];
  vi.spyOn(api, 'get').mockImplementation(async path => {
    if (path === '/ai/bots/') return { data: [{ id: 1, name: '小宇', avatar: null, bot_type: 'planner' }] };
    if (path === '/ai/history/') return { data: [] };
    if (path === '/ai/conversations/') return { data: saved ? [savedSession] : [] };
    if (path === '/ai/project-sections/') return { data: [] };
    if (path === '/ai/projects/') return { data: [{ id: projectId, name: project.name, instructions: '', section_id: null }] };
    if (path === `/ai/projects/${projectId}/learning/`) {
      return { data: created && streaming?.status === 'STREAMING' ? entryProject
        : created && streaming?.status === 'COMPLETED' ? project : current };
    }
    if (path === `/ai/projects/${projectId}/learning/knowledge/`) return { data: { maps: [] } };
    if (path === `/ai/projects/${projectId}/learning/tasks/`) return { data: { tasks: [] } };
    if (path === `/ai/projects/${projectId}/sources/`) return { data: {
      sources: [...sources], total_count: sources.length,
      selected_count: sources.filter(source => source.is_selected).length,
      ready_count: sources.filter(source => source.status === 'ready').length,
    } };
    if (path === `/ai/projects/${projectId}/sources/${durationSource.id}/`) return { data: durationSourceDetail };
    if (path === `/knowledge-builder/${buildId}/`) return { data: created && streaming ? streamingBuild(streaming) : currentTree };
    if (path === `/knowledge-builder/${buildId}/status/` && streaming) return { data: streamingBuild(streaming) };
    if (streaming?.rebuilt && path === `/knowledge-builder/${streaming.rebuilt.id}/`) return { data: streaming.rebuilt };
    if (path === `/knowledge-builder/${alternativeTree.id}/`) return { data: alternativeTree };
    if (path === `/knowledge-builder/${buildId}/blocks/20/resources/`) return { data: { source_alignments: [durationAlignment] } };
    if (path === `/knowledge-builder/${buildId}/blocks/10/resources/`) return { data: { source_alignments: [] } };
    if (path === '/knowledge-builder/') return { data: created && streaming
      ? [streamingBuild(streaming), ...additionalTrees]
      : built ? [currentTree, ...additionalTrees] : additionalTrees };
    if (path === `/ai/projects/${projectId}/studio/`) return { data: { artifacts: [] } };
    if (path === `/ai/projects/${projectId}/question-banks/`) return { data: { project_id: projectId, banks: [] } };
    if (path === '/users/learning/access/') return { data: {} };
    if (path === '/notes/references/') return { data: { note_ids: [] } };
    if (path === '/notes/notebooks/') return { data: [] };
    throw new Error(`Unexpected GET ${path}`);
  });
  const post = vi.spyOn(api, 'post').mockImplementation(async (path, body) => {
    if (path === `/ai/projects/${projectId}/sources/import/`) {
      const video: ProjectSourceSummary = {
        ...durationSource, id: 'video-source', source_type: 'external_video', title: body.url, source_url: body.url,
        status: 'processing', is_selected: true,
      };
      sources.push(video);
      return { data: video };
    }
    if (path === `/ai/projects/${projectId}/sources/upload/`) {
      const pdf: ProjectSourceSummary = {
        ...durationSource, id: 'uploaded-pdf', title: (body.get('files') as File).name, status: 'pending', is_selected: true,
      };
      sources.push(pdf);
      return { data: { sources: [pdf] } };
    }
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
    if (path === '/knowledge-builder/') {
      created = true;
      return { data: streaming ? streamingBuild({ status: 'PENDING' }) : { ...tree, status: 'PENDING' } };
    }
    if (path === `/knowledge-builder/${buildId}/blocks/20/prioritize/` && streaming) {
      streaming.prioritized = true;
      return { data: { block: streamingBuild(streaming).blocks[1] } };
    }
    if (path === `/knowledge-builder/${buildId}/adjust/` && streaming) {
      if (streaming.rebuilt) return { data: streaming.rebuilt };
      streaming.durationTitle = '债券久期与凸性';
      return { data: streamingBuild(streaming) };
    }
    if (path === `/knowledge-builder/${failedTree.id}/resume/`) return { data: { ...failedTree, status: 'PENDING' } };
    throw new Error(`Unexpected POST ${path}`);
  });
  render(<QueryClientProvider client={queryClient}><MemoryRouter initialEntries={[`/xiaoyu?project=${projectId}`]}>
    <XiaoYuChatProvider><WorkbenchShell /></XiaoYuChatProvider>
  </MemoryRouter></QueryClientProvider>);
  return post;
}

const findGraph = () => screen.findByRole('region', { name: '知识结构画布' });
const durationLearningButton = /(?=.*债券久期)(?=.*(?:进入|继续)学习)/;
const intakeTitle = '我们要在金融基础项目中做什么？';
const graphIntakeTitle = '来在金融基础项目中构建知识图谱';
const launchLabel = '生成知识图谱';
const findIntake = () => screen.findByRole('region', { name: intakeTitle }).then(within);

function generateGraph(intake: ReturnType<typeof within>, goal?: string, baseline?: string) {
  for (const [menu, option] of [['学习目标', goal], ['已有基础', baseline]]) {
    if (!option) continue;
    fireEvent.keyDown(intake.getByRole('button', { name: menu }), { key: 'Enter' });
    fireEvent.click(screen.getByRole('menuitemradio', { name: option }));
  }
  fireEvent.click(intake.getByRole('button', { name: launchLabel }));
}

async function launchStreamingBuild(streaming: StreamingScenario) {
  const post = renderWorkbench({ built: false, streaming });
  const intake = await findIntake();
  if (streaming.intent === 'hands_on') generateGraph(intake, '实战上手项目');
  else if (streaming.intent === 'deep_exam') generateGraph(intake, '系统啃透·备考');
  else generateGraph(intake);
  return post;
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
  it('手机在没有本地对话时按项目位置续学，点击后以服务端最新章节为准', async () => {
    const match = window.matchMedia;
    vi.spyOn(window, 'matchMedia').mockImplementation(query =>
      Object.assign(match(query), { matches: query === '(max-width: 767px)' }));
    const unit = `ulp-live:${buildId}:1`;
    renderWorkbench({ currentProject: { ...project, stage_progress: {
      20: { status: 'exploring', ulp_resume: { unit, revision: 31 } },
    } } });
    const resume = await screen.findByRole('button', { name: /继续学习.*债券久期/ });
    const path = `/ai/projects/${projectId}/learning/ulp/teach/${buildId}/`;
    vi.mocked(api.get).mockResolvedValueOnce({ data: { unit, revision: 32, block: 10 } });
    vi.mocked(api.post).mockRejectedValueOnce(new Error('停止在打开对话前'));
    fireEvent.click(resume);
    await waitFor(() => expect(api.get).toHaveBeenCalledWith(path, { params: { block: undefined } }));
    expect(api.post).toHaveBeenCalledWith(path, expect.objectContaining({ revision: 32, block: 10 }), expect.anything());
  });

  it('未建图谱时直接在项目首屏用已选资料提问', async () => {
    readChatStream.mockImplementationOnce(async function* () {
      yield { type: 'user_message', message_id: 299, metadata: { workbench_attachments: [durationSource] } };
      yield { done: true, full_content: '我们来计算债券久期。', message_id: 300 };
    });
    const post = renderWorkbench({ built: false, sourceSelected: true });
    const intake = await findIntake();
    expect(screen.getByRole('button', { name: '知识图谱' }).title).toBe('生成知识图谱');
    expect(intake.getByRole('button', { name: '学习目标' })).toBeTruthy();
    fireEvent.keyDown(intake.getByRole('button', { name: '已有基础' }), { key: 'Enter' });
    fireEvent.click(screen.getByRole('menuitemradio', { name: '有实战经验' }));
    const input = intake.getByRole('textbox', { name: '学习主题' });
    fireEvent.change(input, { target: { value: '结合讲义解释久期' } });
    fireEvent.keyDown(input, { key: 'Enter' });
    await waitFor(() => expect(readChatStream).toHaveBeenCalledWith(expect.objectContaining({
      body: expect.objectContaining({ project_id: projectId, message: '结合讲义解释久期', workbench_source_ids: [durationSource.id] }),
    })));
    const chat = within(screen.getByRole('region', { name: '项目对话' }));
    expect(chat.getByRole('group', { name: '已添加 1 份资料' })).toBeTruthy();
    expect(chat.queryByRole('button', { name: /学习目标|已有基础|生成知识图谱/ })).toBeNull();
    const copy = await chat.findByRole('button', { name: '复制回答' });
    expect(chat.getAllByText(durationSource.title)).toHaveLength(2);
    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal('navigator', { clipboard: { writeText } });
    fireEvent.click(copy);
    expect(writeText).toHaveBeenCalledWith('我们来计算债券久期。');
    fireEvent.keyDown(screen.getByRole('button', { name: `项目菜单：${project.name}` }), { key: 'Enter' });
    fireEvent.click(await screen.findByRole('menuitem', { name: launchLabel }));
    const setup = within(await screen.findByRole('region', { name: graphIntakeTitle }));
    expect(setup.getByRole('button', { name: '已有基础 · 有实战经验' })).toBeTruthy();
    expect(screen.queryByRole('button', { name: '返回项目对话' })).toBeNull();
    expect(screen.getByRole('button', { name: '知识图谱' }).getAttribute('aria-current')).toBe('page');
    expect(post.mock.calls.some(([path]) => path === '/knowledge-builder/')).toBe(false);
  });

  it('未建图谱时在项目内新建对话，显示空白输入框并向原项目发送消息', async () => {
    const post = renderWorkbench({ built: false });
    const intake = await findIntake();
    fireEvent.change(intake.getByRole('textbox', { name: '学习主题' }), { target: { value: '原来的主题' } });
    fireEvent.click(screen.getByRole('button', { name: `在项目「${project.name}」中新建对话` }));
    expect(screen.queryByRole('region', { name: intakeTitle })).toBeNull();
    const chat = within(screen.getByRole('region', { name: '项目对话' }));
    const input = chat.getByRole<HTMLTextAreaElement>('textbox', { name: '和小宇对话' });
    expect(input.value).toBe('');
    fireEvent.change(input, { target: { value: '什么是折现？' } });
    fireEvent.click(chat.getByRole('button', { name: '发送消息' }));
    await waitFor(() => expect(readChatStream).toHaveBeenCalledWith(expect.objectContaining({
      body: expect.objectContaining({ project_id: projectId, message: '什么是折现？' }),
    })));
    expect(post.mock.calls.some(([path]) => path === '/knowledge-builder/')).toBe(false);
    await chat.findByText('什么是折现？', { selector: 'p' });
    fireEvent.click(screen.getByRole('button', { name: `在项目「${project.name}」中新建对话` }));
    const landing = await screen.findByRole('region', { name: '开始对话' });
    expect(landing.querySelector('.um-agent-first-xiaoyu')).toBeTruthy();
    expect(within(landing).getByRole<HTMLTextAreaElement>('textbox', { name: '和小宇对话' }).value).toBe('');
    expect(chat.queryByText('什么是折现？', { selector: 'p' })).toBeNull();
    expect(chat.queryByRole('button', { name: '构建知识图谱' })).toBeNull();
    expect(within(landing).queryByRole('button', { name: '添加资料' })).toBeNull();
    for (const name of ['学习目标', '已有基础', launchLabel]) {
      expect(within(landing).getByRole('button', { name })).toBeTruthy();
    }
  });

  it('项目菜单可以从已建图谱进入新对话并返回图谱', async () => {
    renderWorkbench();
    await findGraph();
    fireEvent.keyDown(screen.getByRole('button', { name: `项目菜单：${project.name}` }), { key: 'Enter' });
    fireEvent.click(await screen.findByRole('menuitem', { name: '在项目中新建对话' }));
    const chat = within(await screen.findByRole('region', { name: '项目对话' }));
    const landing = await chat.findByRole('region', { name: '开始对话' });
    expect(landing.querySelector('.um-agent-first-xiaoyu')).toBeTruthy();
    expect(chat.getByRole<HTMLTextAreaElement>('textbox', { name: '和小宇对话' }).value).toBe('');
    fireEvent.click(chat.getByRole('button', { name: '返回知识图谱' }));
    await findGraph();
    fireEvent.click(screen.getByRole('button', { name: `在项目「${project.name}」中新建对话` }));
    expect((await screen.findByRole('region', { name: '开始对话' })).querySelector('.um-agent-first-xiaoyu')).toBeTruthy();
  });

  it('提交主题、范围和学习选项后，先显示图谱画布，再随轮询显示雾态骨架', async () => {
    const streaming: StreamingScenario = { status: 'PENDING' };
    const post = renderWorkbench({ built: false, streaming, sourceSelected: true });
    const intake = await findIntake();
    expect(screen.queryByRole('region', { name: '知识结构画布' })).toBeNull();
    expect(intake.getByRole('group', { name: '已添加 1 份资料' })).toBeTruthy();
    fireEvent.change(intake.getByRole('textbox', { name: '学习主题' }), { target: { value: '金融基础\n只看第 3–5 章' } });
    generateGraph(intake, '系统啃透·备考', '懂点概念');
    await waitFor(() => expect(post).toHaveBeenCalledWith('/knowledge-builder/', expect.objectContaining({
      project_id: projectId, subject: '金融基础', source_ids: [durationSource.id],
      intent_mode: 'deep_exam', baseline_level: 'intermediate', custom_note: '只看第 3–5 章',
    }), expect.any(Object)));
    const graph = within(await findGraph());
    expect(screen.queryByRole('region', { name: intakeTitle })).toBeNull();
    expect(await screen.findByText('正在勾画图谱…')).toBeTruthy();
    streaming.status = 'STREAMING';
    expect(await graph.findByRole('button', { name: /B02.*债券久期.*点击优先生成/ }, { timeout: 3_500 })).toBeTruthy();
  }, 8_000);

  it('在问题中输入 HTTPS 网址后按空格，只把网址转为资料', async () => {
    const post = renderWorkbench({ built: false });
    const intake = await findIntake();
    const topic = intake.getByRole<HTMLTextAreaElement>('textbox', { name: '学习主题' });
    const url = 'https://example.org/article?part=1';
    fireEvent.change(topic, { target: { value: '请总结' + url } });
    fireEvent.keyDown(topic, { key: ' ', isComposing: true });
    expect(topic.value).toBe('请总结' + url);
    fireEvent.keyDown(topic, { key: ' ' });
    expect(topic.value).toBe('请总结');
    expect(await intake.findByTitle(url)).toBeTruthy();
    expect(post).toHaveBeenCalledWith(`/ai/projects/${projectId}/sources/import/`, { kind: 'web_url', url });
  });

  it('主题框可粘贴视频链接并拖入 PDF，开局时带入这两份资料', async () => {
    const post = renderWorkbench({ built: false, streaming: { status: 'PENDING' } });
    const intake = await findIntake();
    const topic = intake.getByRole<HTMLInputElement>('textbox', { name: '学习主题' });
    const video = 'https://www.youtube.com/watch?v=finance123';
    fireEvent.paste(topic, { clipboardData: { getData: () => video } });
    expect(await intake.findByRole('group', { name: '已添加 1 份资料' })).toBeTruthy();
    expect(topic.value).toBe('');
    expect(post).toHaveBeenCalledWith(`/ai/projects/${projectId}/sources/import/`, { kind: 'web_url', url: video });

    fireEvent.drop(topic, { dataTransfer: { files: [new File(['PDF'], '课程讲义.pdf', { type: 'application/pdf' })] } });
    expect(await intake.findByRole('group', { name: '已添加 2 份资料' })).toBeTruthy();
    expect(topic.value).toBe('');
    const launch = intake.getByRole<HTMLButtonElement>('button', { name: launchLabel });
    await waitFor(() => expect(launch.disabled).toBe(false));
    generateGraph(intake);
    await waitFor(() => expect(post).toHaveBeenCalledWith('/knowledge-builder/', expect.objectContaining({
      source_ids: expect.arrayContaining(['video-source', 'uploaded-pdf']),
    }), expect.any(Object)));
    await findGraph();
  });

  it('就绪后停留在图谱，可调整方向和请求优先生成', async () => {
    const streaming: StreamingScenario = { status: 'STREAMING' };
    const post = await launchStreamingBuild(streaming);
    const graph = within(await findGraph());
    expect(await screen.findByRole('button', { name: '生成中 1/2' })).toBeTruthy();
    expect(screen.queryByRole('timer')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: '调整方向' }));
    fireEvent.change(screen.getByRole('textbox', { name: '描述要调整的图谱方向' }), {
      target: { value: '把债券久期和凸性放在同一块' },
    });
    fireEvent.click(screen.getByRole('button', { name: '应用调整' }));
    const adjustedBlock = await graph.findByRole('button', { name: /B02.*债券久期与凸性.*点击优先生成/ });
    expect(post.mock.calls.find(([path]) => path === `/knowledge-builder/${buildId}/adjust/`)?.[1]).toEqual({
      instruction: '把债券久期和凸性放在同一块',
    });
    fireEvent.click(adjustedBlock);
    expect(await graph.findByRole('button', { name: /B02.*债券久期与凸性.*优先为你生成中/ })).toBeTruthy();
    expect(post.mock.calls.filter(([path]) => path === `/knowledge-builder/${buildId}/blocks/20/prioritize/`)).toHaveLength(1);

    streaming.sourceAligned = true;
    expect(await graph.findByRole('button', { name: /原文已对齐/ }, { timeout: 3_500 })).toBeTruthy();
    streaming.status = 'COMPLETED';
    expect(await graph.findByRole('button', { name: durationLearningButton }, { timeout: 3_500 })).toBeTruthy();
    expect(screen.queryByRole('button', { name: /生成中 \d+\/\d+|图谱已就绪/ })).toBeNull();
    expect(screen.queryByRole('region', { name: '项目对话' })).toBeNull();
    expect(post.mock.calls.some(([path]) => path.endsWith('/block-conversations/'))).toBe(false);
  }, 10_000);

  it('从调整方向提交整图重建后打开新图谱', async () => {
    const rebuilt = { ...streamingBuild({ status: 'PENDING' }), id: 'rebuilt-tree', subject: '新讲义图谱' };
    const post = await launchStreamingBuild({ status: 'STREAMING', rebuilt });
    await findGraph();
    fireEvent.click(await screen.findByRole('button', { name: '调整方向' }));
    const instruction = '根据新材料重做整个知识图谱。\n先从年金讲起。';
    fireEvent.change(screen.getByRole('textbox', { name: '描述要调整的图谱方向' }), { target: { value: instruction } });
    fireEvent.click(screen.getByRole('button', { name: '应用调整' }));
    expect(await screen.findByRole('heading', { name: rebuilt.subject })).toBeTruthy();
    expect(await screen.findByText('正在勾画图谱…')).toBeTruthy();
    expect(post).toHaveBeenCalledWith(`/knowledge-builder/${buildId}/adjust/`, { instruction }, { timeout: 180_000 });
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

  it('右栏的新建和补充需求重建共用轻定锚表单，重建时带入原主题和需求', async () => {
    renderWorkbench({ additionalTrees: [failedTree] });
    await findGraph();
    const panel = await openTreePanel();
    const projectUrl = screen.getByTestId('current-url').textContent;
    fireEvent.click(panel.getByRole('button', { name: '新建知识图谱' }));
    const newIntake = within(await screen.findByRole('region', { name: graphIntakeTitle }));
    expect(newIntake.getByRole<HTMLTextAreaElement>('textbox', { name: '学习主题' }).value).toBe('');
    expect(newIntake.getByRole('button', { name: '学习目标', exact: true })).toBeTruthy();

    const reopenedPanel = await openTreePanel();
    fireEvent.click(reopenedPanel.getByRole('button', { name: '补充需求并重建' }));
    const rebuilt = within(await screen.findByRole('region', { name: graphIntakeTitle }));
    const [subject, note] = rebuilt.getByRole<HTMLTextAreaElement>('textbox', { name: '学习主题' }).value.split('\n');
    expect(subject).toBe(failedTree.subject);
    expect(note).toContain('掌握固定收益交易');
    expect(note).toContain('收益率曲线');
    expect(screen.getByTestId('current-url').textContent).toBe(projectUrl);
  });

  it('学习路径的生成知识结构入口打开当前项目的轻定锚表单', async () => {
    renderWorkbench();
    await findGraph();
    fireEvent.click(screen.getByRole('button', { name: '打开学习路径' }));
    const path = within(await screen.findByRole('region', { name: '学习路径画布' }));
    fireEvent.click(await path.findByRole('button', { name: '知识关系' }));
    fireEvent.click(await path.findByRole('button', { name: '选择学习范围' }));
    const projectUrl = screen.getByTestId('current-url').textContent;
    fireEvent.click(await path.findByRole('button', { name: '生成知识结构' }));
    expect(await screen.findByRole('region', { name: graphIntakeTitle })).toBeTruthy();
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
    await waitFor(() => expect(api.get).toHaveBeenCalledWith(
      `/ai/projects/${projectId}/learning/ulp/teach/${buildId}/`, { params: { block: 20 } },
    ));
  });

  it('重新打开项目时复用已绑定且尚未发消息的知识块会话', async () => {
    const post = renderWorkbench({ saved: true, currentTree: { ...tree, requirements: { stage_preview: 'finance_431_stage_preview' } } });
    const graph = await findGraph();
    const sidebar = within(screen.getByTestId('project-sidebar'));
    await sidebar.findByRole('button', { name: '知识图谱' });
    expect(sidebar.queryByText(savedSession.title)).toBeNull();
    fireEvent.click(within(graph).getByRole('button', { name: /继续学习.*债券久期/ }));
    await screen.findByRole('button', { name: /返回知识图谱/ });
    expect(post.mock.calls.filter(([url]) => url === `/ai/projects/${projectId}/block-conversations/`)).toHaveLength(0);
  });
});
