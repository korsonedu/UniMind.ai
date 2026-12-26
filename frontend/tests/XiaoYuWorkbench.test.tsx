import { useCallback, useState } from 'react';
import { QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { LearningPathSidebarContext, WorkbenchSidebarContext, WorkspaceFocusContext, WorkspaceSidebarHostContext, type WorkbenchSidebarView } from '@/components/WorkspaceContext';
import { setLocale } from '@/i18n';
import api from '@/lib/api';
import { queryClient } from '@/lib/queryClient';
import type { LearningKnowledgeNode, LearningStage, ProjectLearning } from '@/lib/projectLearning';
import type { StageSignalPayload, StageSignalsResponse } from '@/lib/stageSignals';
import { XiaoYu } from '@/pages/XiaoYu';
import { XiaoYuChatProvider } from '@/pages/xiaoyu/XiaoYuChatProvider';
import { useAuthStore } from '@/store/useAuthStore';
import type { AtomMicroLessonResponse, BlockAssessment, KnowledgeTreeBuildDetail, LearningBlock, SourceAlignmentItem, TreeAtomPoint } from '@/types/knowledgeBuilder';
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
const microLessonSummary = '债券收益率小幅上升时，修正久期可用于估算价格跌幅。';
const intuitionSummary = '把债券价格想成跷跷板，收益率这一端一抬，价格这一端就往下。';
const discountSummary = '把不同时点的现金流换算到今天。';
const reinvestmentSummary = '把收到的现金流再次投入，赚取后续的收益。';
const durationQuickCheck = {
  question: '收益率上升时，普通债券价格如何变化？',
  options: [{ key: 'A', label: '价格下跌' }, { key: 'B', label: '价格上涨' }],
  answer: 'A', explanation: '收益率上升后，同一笔未来现金流的折现值会降低。',
};
const microLessonPath = (atomId: number) => `/knowledge-builder/${buildId}/atoms/${atomId}/micro-lesson/`;
const atomStageSignalPath = (atomId: number) => `${microLessonPath(atomId)}stage-signal/`;
const stageSignalPath = atomStageSignalPath(2000);
const unscheduledStage: StageSignalsResponse = { review_status: 'unscheduled', review_due_at: null, pitfalls: [] };
const lessonFor = (atomId: number): AtomMicroLessonResponse => ({
  exists: true, build: buildId, atom: atomId, difficulty_tier: 'L1', difficulty_label: '',
  is_source_grounded: atomId === 2000,
  hook_summary: atomId === 1000 ? discountSummary : atomId === 1001 ? reinvestmentSummary : microLessonSummary,
  ...(atomId === 2000 ? {
    visuals: [{ type: 'data_card', payload: { title: '久期示意图', items: [{ label: '收益率', value: '+1%' }] } }],
    quick_check: durationQuickCheck,
  } : {}),
  citations: [], status: 'ready',
});
const duelPrompts: Record<number, string> = {
  2000: '如何判断利率风险？',
  2001: '如何估算价格变动？',
  2003: '何时可以使用久期近似？',
};
const duelLesson = (atomId: number): AtomMicroLessonResponse => ({
  ...lessonFor(atomId), version: 2, schema_version: 'v2',
  stages: [{
    kind: 'diagram_anatomy', stage_id: 'intro', title: '认识久期', lead: '对比两只债券', layout: 'slots',
    canvas_data: { slots: [{ id: 'a', label: '短' }, { id: 'b', label: '长' }] },
    parts: [
      { id: 'a', label: '债券甲', highlight_ids: ['a'], analogy: '较早收回' },
      { id: 'b', label: '债券乙', highlight_ids: ['b'], analogy: '较晚收回' },
    ],
  }, {
    kind: 'scenario_duel', stage_id: 'duel', prompt: duelPrompts[atomId],
    options: [
      { id: 'short', icon: 'A', title: '短久期', desc: '较不敏感', is_optimal: true },
      { id: 'long', icon: 'B', title: '长久期', desc: '更敏感', is_optimal: false },
    ],
    reason_gate: { question: '判断依据是什么？', options: [
      { id: 'wrong', label: '只看面值', is_correct: false },
      { id: 'right', label: '看现金流时间', is_correct: true },
    ] },
    reveal: { summary: '比较现金流时间', inline_terms: [], left_title: '短', right_title: '长',
      compare_rows: [{ dim: '敏感度', left: '低', right: '高' }] },
  }],
});
const experimentLesson = (atomId: number) => ({
  ...duelLesson(atomId), experiments_available: true,
  teaching_plan: {
    knowledge_logic: { type: '并列', elements: ['短久期', '长久期'], relation: '对比' },
    stage_plan: [
      { kind: 'diagram_anatomy', action: '区分', goal: '区分两种久期', experiment: '' },
      { kind: 'scenario_duel', action: '预测', goal: '比较两种久期的利率风险', experiment: '拖动收益率，观察两只债券的价格变化。' },
    ],
  },
} satisfies AtomMicroLessonResponse);

function mockExperiment() {
  const { conversation_id } = savedSession;
  const experiment_id = '381f6bc1-e94f-40f6-a43b-63812e6681a9';
  const get = vi.mocked(api.get).getMockImplementation()!;
  vi.mocked(api.get).mockImplementation(async (url, options) => url === `/ai/learning-experiments/${conversation_id}/${experiment_id}/`
    ? { data: { revision: 1, state_version: 1, state: { rate: 5 }, document: '<p>5%</p>' } }
    : get(url, options));
  readChatStream.mockImplementationOnce(async function* () {
    yield { done: true, full_content: '调整利率', message_id: 301, metadata: { dsh_cards: [{
      type: 'learning_experiment', payload: { conversation_id, experiment_id, revision: 1, title: '利率变化' },
    }] } };
  });
  return { conversation_id, experiment_id };
}

const entryCheck = {
  question: '如何比较不同时点的现金流？',
  options: [{ key: 'A', label: '换算到同一时点' }, { key: 'B', label: '直接相加' }],
  answer: 'A',
  explanation: '先统一计价时点，再比较现金流。',
};
const assessmentStem = '用修正久期估算价格时，收益率上升意味着什么？';
const assessmentOptions = ['价格下跌', '价格上涨'];
const weakAssessmentAtom = makeAtom(durationBlock);
const quizPath = (blockId: number) => `/knowledge-builder/${buildId}/blocks/${blockId}/quiz/`;
const resourcesPath = (blockId: number) => `/knowledge-builder/${buildId}/blocks/${blockId}/resources/`;

function durationAssessment(result?: 'pass' | 'fail'): BlockAssessment {
  return {
    id: 51, block_id: durationBlock.id, mode: 'objective', complete: !!result,
    passed: result === 'pass', accuracy: result === 'pass' ? 1 : result === 'fail' ? 0 : null,
    review_due_at: result === 'pass' ? '2026-12-13T09:00:00Z' : null,
    items: [{
      task_id: 'assess-duration',
      atom_id: weakAssessmentAtom.id,
      atom_name: weakAssessmentAtom.name,
      membership_type: 'core',
      q_type: 'objective',
      task: {
        id: 'assess-duration', title: weakAssessmentAtom.name,
        stage_id: secondStage.id, instructions: '', version_id: 4, node_id: 'kb_20',
        status: result ? 'completed' : 'ready', exam_id: result ? 61 : null,
        assistance: 'independent', review_due_at: null,
        summary: result ? { total_score: result === 'pass' ? 1 : 0, max_score: 1, graded_count: 1, total_questions: 1 } : null,
        payload: {
          practice_id: 'assessment-practice', title: weakAssessmentAtom.name,
          questions: [{ id: 71, text: assessmentStem, q_type: 'objective', options: assessmentOptions }],
        },
      },
    }],
  };
}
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
  currentProject = project, lesson, generateLesson, saveStageSignal, streaming, sourceSelected = false, assessmentResult, pendingPathBinding }:
  { built?: boolean; saved?: boolean; additionalTrees?: KnowledgeTreeBuildDetail[];
    currentTree?: KnowledgeTreeBuildDetail; currentProject?: ProjectLearning;
    saveStageSignal?: (signal: StageSignalPayload) => StageSignalsResponse | Promise<StageSignalsResponse>;
    lesson?: (atomId: number) => AtomMicroLessonResponse | Promise<AtomMicroLessonResponse>;
    generateLesson?: (atomId: number, regenerate: boolean) => AtomMicroLessonResponse | Promise<AtomMicroLessonResponse>;
    streaming?: StreamingScenario; sourceSelected?: boolean;
    assessmentResult?: 'pass' | 'fail'; pendingPathBinding?: Promise<void> } = {}) {
  let current: ProjectLearning = built ? currentProject : { ...project, status: 'preparing', plan: {}, current_stage: '', knowledge: undefined };
  if (pendingPathBinding) current = {
    ...project, status: 'preparing', plan: {}, current_stage: '',
    knowledge: { ...project.knowledge!, path: null },
  };
  let created = false;
  let submitted = false;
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
    if (path.startsWith(`/knowledge-builder/${buildId}/atoms/`) && path.endsWith('/micro-lesson/stage-signal/')) {
      return { data: unscheduledStage };
    }
    const lessonAtomId = Number(path.match(/\/atoms\/(\d+)\/micro-lesson\/$/)?.[1]);
    if (lessonAtomId) {
      if (lesson) return { data: await lesson(lessonAtomId) };
      const base = lessonFor(lessonAtomId);
      return { data: streaming && lessonAtomId === 1000 ? { ...base, version: 1, quick_check: entryCheck } : base };
    }
    if (path === '/knowledge-builder/') return { data: created && streaming
      ? [streamingBuild(streaming), ...additionalTrees]
      : built ? [currentTree, ...additionalTrees] : additionalTrees };
    if (path === `/ai/projects/${projectId}/studio/`) return { data: { artifacts: [] } };
    if (path === `/ai/projects/${projectId}/question-banks/`) return { data: { project_id: projectId, banks: [] } };
    if (path === '/users/learning/access/') return { data: {} };
    if (path === '/notes/references/') return { data: { note_ids: [] } };
    if (path === '/notes/notebooks/') return { data: [] };
    if (path === '/quizzes/exams/61/' && submitted) {
      const correct = assessmentResult === 'pass';
      return { data: {
        status: 'completed', total_score: correct ? 1 : 0, max_score: 1, graded_count: 1, total_questions: 1,
        correct_count: correct ? 1 : 0, results: [{
          position: 1, status: 'graded', score: correct ? 1 : 0, max_score: 1,
          question_id: 71, question_text: assessmentStem, is_correct: correct,
          user_answer: correct ? assessmentOptions[0] : assessmentOptions[1], correct_answer: assessmentOptions[0],
          analysis: '收益率上升会导致未来现金流折现值下降。', feedback: '',
        }],
      } };
    }
    throw new Error(`Unexpected GET ${path}`);
  });
  const post = vi.spyOn(api, 'post').mockImplementation(async (path, body) => {
    if (path.startsWith(`/knowledge-builder/${buildId}/atoms/`) && path.endsWith('/micro-lesson/stage-signal/')) {
      if (saveStageSignal) return { data: await saveStageSignal(body) };
      if (body.action !== 'complete' || body.choices?.reason_id === 'wrong') return { data: unscheduledStage };
      return { data: { review_status: 'scheduled', review_due_at: '2026-12-13T09:00:00Z', pitfalls: [] } };
    }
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
    if (path === `/knowledge-builder/${buildId}/learner-signal/` && streaming) return { data: { learner_signal: {} } };
    if (path === `/knowledge-builder/${buildId}/adjust/` && streaming) {
      if (streaming.rebuilt) return { data: streaming.rebuilt };
      streaming.durationTitle = '债券久期与凸性';
      return { data: streamingBuild(streaming) };
    }
    if (path === `/knowledge-builder/${failedTree.id}/resume/`) return { data: { ...failedTree, status: 'PENDING' } };
    if (path === resourcesPath(durationBlock.id) && body.action === 'ensure_project' && pendingPathBinding) {
      await pendingPathBinding;
      current = project;
      return { data: {
        project_id: projectId, project_name: project.name, status: 'active', block_id: durationBlock.id,
        atom_id: body.atom_id ?? null, conversation_id: savedSession.conversation_id, bot_id: 1,
      } };
    }
    if (path === quizPath(durationBlock.id)) {
      if (!current.knowledge?.path) throw new Error('Assessment was requested before binding the project path');
      return { data: { assessment: durationAssessment(submitted ? assessmentResult : undefined), preparation: null } };
    }
    if (path === '/quizzes/submit-exam/' && assessmentResult) {
      submitted = true;
      if (assessmentResult === 'pass') current = {
        ...current,
        stage_progress: { [durationBlock.id]: { status: 'initial', review_due_at: '2026-12-13T09:00:00Z' } },
      };
      return { data: { exam_id: 61 } };
    }
    const atomId = Number(path.match(/\/atoms\/(\d+)\/micro-lesson\/$/)?.[1]);
    if (atomId) return { data: generateLesson ? await generateLesson(atomId, body.regenerate)
      : { ...lessonFor(atomId), style: body.style, hook_summary: intuitionSummary } };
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

async function openBlockLearning(buttonName = durationLearningButton) {
  fireEvent.click(within(await findGraph()).getByRole('button', { name: buttonName }));
  return within(await screen.findByRole('region', { name: '项目对话' }));
}

async function answerDurationDuel(chat: ReturnType<typeof within>, atomId: number, reason: '只看面值' | '看现金流时间') {
  fireEvent.click(await chat.findByRole('button', { name: /继续下一幕/ }));
  await chat.findByRole('heading', { name: duelPrompts[atomId] });
  fireEvent.click(chat.getByRole('button', { name: /短久期/ }));
  fireEvent.click(chat.getByRole('button', { name: new RegExp(reason) }));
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

  it('微课可以滚动时，没有聊天消息也不会显示回到底部按钮', async () => {
    renderWorkbench();
    const chat = await openBlockLearning();
    const study = await chat.findByRole('region', { name: '本块学习流' });
    const pane = study.closest<HTMLElement>('.um-agent-scroll')!;
    Object.defineProperty(pane, 'scrollHeight', { value: 1200 });

    pane.scrollTop = 160;
    fireEvent.scroll(pane);

    expect(chat.queryByRole('button', { name: '跳到最新回复' })).toBeNull();
    expect(pane.parentElement?.querySelector('.um-agent-latest-reply')).toBeNull();
    expect(within(study).getByRole('button', { name: '我有基础，直接做本块检测' })).toBeTruthy();
  });

  it('进入知识块和切换下一幕会把学习滚动容器归零，让当前幕从顶部开始', async () => {
    renderWorkbench();
    const chat = await openBlockLearning();
    const study = await chat.findByRole('region', { name: '本块学习流' });
    const pane = study.closest<HTMLElement>('.um-agent-scroll')!;
    expect(pane.scrollTop).toBe(0);

    Object.defineProperty(pane, 'scrollHeight', { value: 1200 });
    pane.scrollTop = 380;
    fireEvent.scroll(pane);
    fireEvent.click(within(study).getByRole('button', { name: /秒懂，下一幕|进入下一幕/ }));

    const current = await within(study).findByRole('article', { name: '用久期估算价格变动' });
    expect(pane.scrollTop).toBe(0);
    expect(study.firstElementChild).toBe(current);
    expect(within(study).getByRole('article', { name: '债券久期原理' }).classList.contains('past')).toBe(true);
  });

  it('直接做检测时静默挂载路径，在同一舞台和小宇会话中显示第一题', async () => {
    let bindPath: () => void = noop;
    const pendingPathBinding = new Promise<void>(resolve => { bindPath = resolve; });
    const post = renderWorkbench({ pendingPathBinding });
    const chat = await openBlockLearning();
    const study = await chat.findByRole('region', { name: '本块学习流' });
    const pane = study.closest('.um-agent-scroll');
    const composer = chat.getByRole<HTMLTextAreaElement>('textbox', { name: '和小宇对话' });
    const studyHeader = chat.getByRole('heading', { name: savedSession.title }).closest('header');
    const ask = '哪种情况下久期近似不再可靠？';
    fireEvent.change(composer, { target: { value: ask } });
    const url = screen.getByTestId('current-url').textContent;

    fireEvent.click(within(study).getByRole('button', { name: '我有基础，直接做本块检测' }));
    const loading = await chat.findByText('正在为你准备本块检测题…');
    expect(loading.closest('.um-agent-scroll')).toBe(pane);
    await waitFor(() => expect(post).toHaveBeenCalledWith(resourcesPath(durationBlock.id),
      expect.objectContaining({ action: 'ensure_project', project_id: projectId })));
    expect(post.mock.calls.some(([path]) => path === quizPath(durationBlock.id))).toBe(false);
    expect(screen.queryByText(/采用包含此知识块的学习路径/)).toBeNull();

    bindPath();
    const heading = await chat.findByText(assessmentStem);
    expect(heading.closest('.um-agent-scroll')).toBe(pane);
    const title = chat.getByRole('heading', { name: /B02 通关检测/ });
    expect(title.closest('header')).toBe(studyHeader);
    expect(chat.getByRole('progressbar', { name: '检测题目进度' })).toBeTruthy();
    expect(chat.getByText('1 / 1')).toBeTruthy();
    expect(chat.getByRole('button', { name: /防坑档案/ })).toBeTruthy();
    expect(chat.getAllByRole('textbox', { name: '和小宇对话' })).toEqual([composer]);
    expect(composer.value).toBe(ask);
    expect(screen.getByTestId('current-url').textContent).toBe(url);
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(chat.queryByRole('tab', { name: '项目检测' })).toBeNull();
    expect(post).toHaveBeenCalledWith(quizPath(durationBlock.id),
      expect.objectContaining({ project_id: projectId, action: 'generate', mode: 'objective' }));

    fireEvent.click(chat.getByRole('button', { name: '发送消息' }));
    await waitFor(() => expect(readChatStream).toHaveBeenCalledWith(expect.objectContaining({
      body: expect.objectContaining({
        conversation_id: savedSession.conversation_id, project_id: projectId, message: ask,
        learning_activity: expect.objectContaining({ block_id: durationBlock.id }),
      }),
    })));
    await chat.findByText('我们来计算债券久期。');

    fireEvent.click(chat.getByRole('button', { name: /返回本块学习/ }));
    expect(await chat.findByText(microLessonSummary)).toBeTruthy();
    expect(chat.getByRole('textbox', { name: '和小宇对话' })).toBe(composer);
    expect(chat.getByText('我们来计算债券久期。')).toBeTruthy();
    expect(post.mock.calls.filter(([path]) => path === `/ai/projects/${projectId}/block-conversations/`)).toHaveLength(1);
  });

  it('跳级通关后刷新项目进度，返回图谱显示初通状态', async () => {
    renderWorkbench({ assessmentResult: 'pass' });
    const chat = await openBlockLearning();
    const study = within(await chat.findByRole('region', { name: '本块学习流' }));
    fireEvent.click(study.getByRole('button', { name: '我有基础，直接做本块检测' }));
    const assessment = within(await chat.findByRole('region', { name: '本块通关检测' }));
    fireEvent.click(await assessment.findByRole('button', { name: /价格下跌/ }));
    fireEvent.click(await assessment.findByRole('button', { name: /查看结算/ }));
    expect(await assessment.findByRole('heading', { name: '本块已初通' })).toBeTruthy();
    expect(assessment.getByText('跳级通关')).toBeTruthy();
    expect(assessment.getByText(/72 小时后图谱将提醒 10 秒闭卷回血/)).toBeTruthy();

    vi.mocked(api.get).mockClear();
    fireEvent.click(assessment.getByRole('button', { name: /返回图谱，点亮本块并解锁下一块/ }));
    const graph = within(await findGraph());
    expect(await graph.findByRole('button', { name: /债券久期.*初通完成/ })).toBeTruthy();
    expect(api.get).toHaveBeenCalledWith(`/ai/projects/${projectId}/learning/`, expect.anything());
  });

  it('学完最后一幕原地检测，结算时可返回答错知识点所在的幕', async () => {
    renderWorkbench({ assessmentResult: 'fail' });
    const chat = await openBlockLearning();
    const study = await chat.findByRole('region', { name: '本块学习流' });
    const pane = study.closest('.um-agent-scroll');
    const composer = chat.getByRole('textbox', { name: '和小宇对话' });

    fireEvent.click(within(study).getByRole('button', { name: /秒懂，下一幕/ }));
    await within(study).findByRole('heading', { name: '用久期估算价格变动' });
    fireEvent.click(within(study).getByRole('button', { name: /完成本块，生成认知卡片/ }));
    fireEvent.click(await within(study).findByRole('button', { name: /开始本块通关检测/ }));

    expect((await chat.findByText(assessmentStem)).closest('.um-agent-scroll')).toBe(pane);
    expect(chat.getByRole('textbox', { name: '和小宇对话' })).toBe(composer);
    expect(screen.queryByRole('dialog')).toBeNull();

    fireEvent.click(chat.getByRole('button', { name: /价格上涨/ }));
    const continueToResult = await chat.findByRole('button', { name: /查看结算/ });
    expect(chat.getByText('收益率上升会导致未来现金流折现值下降。')).toBeTruthy();
    expect(chat.getByRole('button', { name: /防坑档案 1/ })).toBeTruthy();
    fireEvent.click(continueToResult);
    const weakSpots = within(await chat.findByRole('list', { name: '待补的知识点' }));
    expect(weakSpots.getByText(weakAssessmentAtom.name, { exact: false })).toBeTruthy();
    fireEvent.click(chat.getByRole('button', { name: /只补这 1 幕漏洞/ }));

    const learning = within(await chat.findByRole('region', { name: '本块学习流' }));
    const target = await learning.findByRole('article', { name: '债券久期原理' });
    expect(target.dataset.active).toBe('true');
    const progress = within(chat.getByRole('list', { name: '本块学习步骤' }));
    expect(progress.getByRole('button', { name: /债券久期原理/, current: 'step' })).toBeTruthy();
    expect(chat.getByRole('textbox', { name: '和小宇对话' })).toBe(composer);
  });

  it('从图谱进入知识块后显示块标题和分段步骤进度，学习路径仍按图谱排序', async () => {
    renderWorkbench();
    const graph = await findGraph();
    const sidebar = within(screen.getByTestId('project-sidebar'));
    await sidebar.findByRole('button', { name: '知识图谱' });
    expect(sidebar.queryByRole('button', { name: /B01 · 现金流折现|B02 · 债券久期/ })).toBeNull();
    expect(screen.queryByPlaceholderText('查找知识块或知识点')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: '查找知识块或知识点' }));
    expect(screen.getByPlaceholderText('查找知识块或知识点')).toBeTruthy();
    expect(screen.queryByRole('button', { name: /项目全局小宇对话/ })).toBeNull();
    expect(screen.queryByRole('region', { name: '学习路径画布' })).toBeNull();

    const enterLearning = within(graph).getByRole('button', { name: durationLearningButton });
    expect(within(enterLearning.closest('article')!).getAllByRole('button')).toEqual([enterLearning]);
    fireEvent.click(enterLearning);
    const chat = within(await screen.findByRole('region', { name: '项目对话' }));
    expect(chat.getByRole('heading', { name: savedSession.title })).toBeTruthy();
    const ribbon = within(chat.getByRole('list', { name: '本块学习步骤' }));
    const active = ribbon.getByRole('button', { name: /债券久期原理/, current: 'step' });
    expect(active.getAttribute('title')).toBe('债券久期原理');
    expect(ribbon.getAllByRole('button')).toHaveLength(durationBlock.steps.length);
    expect(chat.getByText('1 / 2')).toBeTruthy();
    expect(screen.queryByRole('region', { name: '知识结构画布' })).toBeNull();
    expect(screen.queryByRole('region', { name: '学习路径画布' })).toBeNull();
    expect(chat.queryByRole('group', { name: '本块递进步骤' })).toBeNull();
    expect(chat.queryByText(/核心讲义速览/)).toBeNull();
    expect(chat.queryByRole('button', { name: /四步脉络导读|让小宇从 Step|用通俗例子讲清|梳理本节的核心对比|概念辨析题考考我/ })).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: '打开学习路径' }));
    const path = within(await screen.findByRole('region', { name: '学习路径画布' }));
    expect(path.getByRole('heading', { name: '项目全局学习路径 (0/2 块)' })).toBeTruthy();
    expect(path.getByRole('button', { name: /B01 · 现金流折现/ })).toBeTruthy();
    expect(path.getByText('当前学习中 · Step 0/2')).toBeTruthy();
    expect(path.queryByText('债券久期计算')).toBeNull();
    expect(path.queryByText(/^STEP 1\b/)).toBeNull();
  });

  it('进入知识块自动切换 Focus，临时打开侧栏后返回图谱恢复导航', async () => {
    renderWorkbench();
    const graph = await findGraph();
    const sidebar = within(screen.getByTestId('project-sidebar'));
    await sidebar.findByRole('button', { name: '知识图谱' });
    fireEvent.click(screen.getByRole('button', { name: '打开学习路径' }));
    await screen.findByRole('region', { name: '学习路径画布' });

    fireEvent.click(within(graph).getByRole('button', { name: durationLearningButton }));
    const chat = within(await screen.findByRole('region', { name: '项目对话' }));
    await waitFor(() => expect(sidebar.queryByRole('button', { name: '知识图谱' })).toBeNull());
    expect(screen.queryByRole('region', { name: '学习路径画布' })).toBeNull();
    expect(screen.queryByRole('heading', { name: '资料源' })).toBeNull();
    expect(screen.queryByRole('button', { name: '学习路径', exact: true })).toBeNull();
    expect(screen.getAllByRole('button', { name: '资料与笔记' })).toHaveLength(1);

    const navigation = chat.getByRole('button', { name: '打开侧栏', expanded: false });
    expect(navigation.id).toBe('um-focus-navigation-toggle');
    fireEvent.click(navigation);
    expect(await sidebar.findByRole('button', { name: '知识图谱' })).toBeTruthy();
    expect(sidebar.queryByText(/B01 · 现金流折现|B02 · 债券久期/)).toBeNull();
    fireEvent.click(chat.getByRole('button', { name: '打开侧栏', expanded: true }));
    expect(sidebar.queryByRole('button', { name: '知识图谱' })).toBeNull();

    fireEvent.click(chat.getByRole('button', { name: '资料与笔记', expanded: false }));
    expect(await screen.findByRole('heading', { name: '资料源' })).toBeTruthy();
    fireEvent.click(chat.getByRole('button', { name: '资料与笔记', expanded: true }));
    expect(screen.queryByRole('heading', { name: '资料源' })).toBeNull();

    fireEvent.click(chat.getByRole('button', { name: '返回知识图谱' }));
    expect(await findGraph()).toBeTruthy();
    expect(await sidebar.findByRole('button', { name: '知识图谱' })).toBeTruthy();
    expect(screen.queryByRole('button', { name: '打开侧栏' })).toBeNull();
  });

  it('首幕自动加载微课件，快检只在真实微课就绪后出现并在当前幕反馈', async () => {
    let finishLesson: (lesson: AtomMicroLessonResponse) => void = noop;
    const pending = new Promise<AtomMicroLessonResponse>(resolve => { finishLesson = resolve; });
    renderWorkbench({ lesson: atomId => atomId === 2000 ? pending : lessonFor(atomId) });
    const chat = await openBlockLearning();
    const stream = within(await chat.findByRole('region', { name: '本块学习流' }));
    expect(stream.getByText('小宇正在为本幕准备微课与快检…')).toBeTruthy();
    expect(stream.queryByText('能完成计算')).toBeNull();
    expect(stream.queryByRole('heading', { name: '30 秒快检题' })).toBeNull();
    expect(stream.queryByText(microLessonSummary)).toBeNull();

    finishLesson(lessonFor(2000));
    expect(await stream.findByText(microLessonSummary)).toBeTruthy();
    expect(stream.getByText('久期示意图')).toBeTruthy();
    expect(stream.getByText(durationQuickCheck.question)).toBeTruthy();
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(api.get).toHaveBeenCalledWith(microLessonPath(2000), expect.objectContaining({ params: { learner_level: 'novice', style: 'intuition' } }));
    expect(queryClient.getQueryData(['knowledge-atom-micro-lesson', user.id, buildId, 2000, 'novice', 'intuition'])).toMatchObject({
      hook_summary: microLessonSummary, quick_check: durationQuickCheck,
    });
    fireEvent.click(stream.getByRole('button', { name: /价格上涨/ }));
    expect(stream.getByText(durationQuickCheck.explanation)).toBeTruthy();
    fireEvent.click(stream.getByRole('button', { name: /价格下跌/ }));
    expect(stream.getByText('答对了')).toBeTruthy();
  });

  it('微课正文字段缺失时不渲染假题或辨析表，自动生成失败后可重试', async () => {
    const incomplete: AtomMicroLessonResponse = {
      ...lessonFor(2000), hook_summary: '', narration_script: '', visuals: [],
      quick_check: { ...durationQuickCheck, question: '核心在于把握：债券久期计算' },
    };
    let failLesson: (lesson: AtomMicroLessonResponse) => void = noop;
    const pending = new Promise<AtomMicroLessonResponse>(resolve => { failLesson = resolve; });
    const generateLesson = vi.fn((atomId: number): AtomMicroLessonResponse | Promise<AtomMicroLessonResponse> => lessonFor(atomId))
      .mockImplementationOnce(() => pending);
    const post = renderWorkbench({ lesson: () => incomplete, generateLesson });
    const chat = await openBlockLearning();
    const stream = within(await chat.findByRole('region', { name: '本块学习流' }));
    await waitFor(() => expect(post).toHaveBeenCalledWith(microLessonPath(2000),
      { regenerate: true, style: 'intuition', learner_level: 'novice' }, { timeout: 75_000 }));
    expect(stream.getByText('小宇正在为本幕准备微课与快检…')).toBeTruthy();
    expect(stream.queryByRole('table')).toBeNull();
    expect(stream.queryByText(/核心在于把握|需结合.+场景验证|忽略前提条件直接套用结论/)).toBeNull();
    expect(stream.queryByRole('heading', { name: '30 秒快检题' })).toBeNull();

    failLesson({ ...incomplete, status: 'failed' });
    const retry = await stream.findByRole('button', { name: '重新生成本幕微课' });
    expect(stream.getByRole('alert').textContent).toBe('暂时无法生成微课件。');
    expect(stream.queryByRole('heading', { name: '30 秒快检题' })).toBeNull();
    expect(generateLesson).toHaveBeenCalledTimes(1);
    fireEvent.click(retry);
    expect(await stream.findByText(microLessonSummary)).toBeTruthy();
    expect(stream.getByText(durationQuickCheck.question)).toBeTruthy();
    expect(generateLesson).toHaveBeenCalledTimes(2);
  });

  it('微课正在生成时查询就绪状态，不重复发起生成', async () => {
    const lesson = vi.fn((atomId: number) => lessonFor(atomId))
      .mockImplementationOnce(atomId => ({ ...lessonFor(atomId), status: 'generating' }));
    const post = renderWorkbench({ lesson });
    const chat = await openBlockLearning();
    const stream = within(await chat.findByRole('region', { name: '本块学习流' }));
    expect(await stream.findByText('小宇正在为本幕准备微课与快检…')).toBeTruthy();
    expect(stream.queryByText(microLessonSummary)).toBeNull();
    expect(await stream.findByText(microLessonSummary, {}, { timeout: 4000 })).toBeTruthy();
    expect(lesson).toHaveBeenCalledTimes(2);
    expect(api.get).toHaveBeenCalledWith(microLessonPath(2000), expect.objectContaining({
      params: { learner_level: 'novice', style: 'intuition', poll_generation: true },
    }));
    expect(post.mock.calls.some(([path]) => path === microLessonPath(2000))).toBe(false);
  });

  it('点选下一幕保留历史幕，Space 和 Enter 可以继续，输入框内的按键留给小宇提问', async () => {
    const extraAtom: TreeAtomPoint = { ...makeAtom(durationBlock), id: 2003, code: 'B02A4', name: '久期适用条件' };
    const extended = { ...durationBlock, steps: [...durationBlock.steps, {
      ...durationBlock.steps[0], id: 202, step_index: 3, step_title: '久期适用条件',
      step_atoms: [{ atom: extraAtom.id, membership_type: 'core', position: 0 }],
    }] };
    renderWorkbench({ currentTree: { ...tree, blocks: [discountBlock, extended], atoms: [...tree.atoms, extraAtom] } });
    const chat = await openBlockLearning();
    const stream = within(await chat.findByRole('region', { name: '本块学习流' }));
    fireEvent.click(stream.getByRole('button', { name: /秒懂，下一幕/ }));
    expect(await stream.findByRole('heading', { name: '用久期估算价格变动' })).toBeTruthy();
    expect(stream.getByRole('heading', { name: '债券久期原理' }).closest('article')?.classList.contains('past')).toBe(true);
    const ribbon = within(chat.getByRole('list', { name: '本块学习步骤' }));
    expect(ribbon.getByRole('button', { name: /债券久期原理/ }).dataset.state).toBe('done');
    expect(ribbon.getByRole('button', { name: /用久期估算价格变动/, current: 'step' })).toBeTruthy();

    const input = chat.getByRole('textbox', { name: '和小宇对话' });
    input.focus();
    fireEvent.keyDown(input, { key: ' ', code: 'Space' });
    fireEvent.keyDown(input, { key: 'Enter', code: 'Enter' });
    expect(stream.queryByRole('heading', { name: '久期适用条件' })).toBeNull();
    input.blur();
    fireEvent.keyDown(document.body, { key: ' ', code: 'Space' });
    expect(await stream.findByRole('heading', { name: '久期适用条件' })).toBeTruthy();
    fireEvent.keyDown(document.body, { key: 'Enter', code: 'Enter' });
    expect(await stream.findByRole('heading', { name: '本块认知卡片' })).toBeTruthy();
    expect(stream.getByRole('button', { name: /开始本块通关检测/ })).toBeTruthy();
  });

  it.each([false, true])('快检仅在首次答对时提供弹性快进，切换知识点后保留误选记录（先误选：%s）', async wrongFirst => {
    const extension: TreeAtomPoint = { ...makeAtom(durationBlock), id: 2005, code: 'B02A6', name: '债券定价示例' };
    const [first, ...later] = durationBlock.steps;
    const firstStep = { ...first, step_atoms: [...first.step_atoms, { atom: extension.id, membership_type: 'extension', position: 1 }] };
    const extraSteps = ['久期适用条件', '利率变动练习'].map((title, index) => {
      const atom: TreeAtomPoint = { ...makeAtom(durationBlock), id: 2003 + index, code: `B02A${4 + index}`, name: title };
      return {
        atom,
        step: { ...durationBlock.steps[0], id: 202 + index, step_index: 3 + index, step_title: title,
          step_atoms: [{ atom: atom.id, membership_type: 'core', position: 0 }] },
      };
    });
    renderWorkbench({ currentTree: {
      ...tree,
      blocks: [discountBlock, { ...durationBlock, steps: [firstStep, ...later, ...extraSteps.map(({ step }) => step)] }],
      atoms: [...tree.atoms, extension, ...extraSteps.map(({ atom }) => atom)],
    } });
    const chat = await openBlockLearning();
    const stream = within(await chat.findByRole('region', { name: '本块学习流' }));
    if (wrongFirst) {
      fireEvent.click(await stream.findByRole('button', { name: /价格上涨/ }));
      const pills = within(stream.getByRole('group', { name: '本步知识点' }));
      fireEvent.click(pills.getByRole('button', { name: extension.name }));
      expect(pills.getByRole('button', { name: extension.name, pressed: true })).toBeTruthy();
      expect(stream.queryByText(durationQuickCheck.question)).toBeNull();
      fireEvent.click(pills.getByRole('button', { name: '债券久期计算' }));
      expect(await stream.findByRole('button', { name: /价格上涨/, pressed: true })).toBeTruthy();
      expect(stream.getByText('小宇点拨')).toBeTruthy();
      expect(stream.getByText(durationQuickCheck.explanation)).toBeTruthy();
    }
    fireEvent.click(await stream.findByRole('button', { name: /价格下跌/ }));
    const skip = stream.queryByRole('button', { name: /直接快进跳过下一步/ });
    if (wrongFirst) {
      expect(skip).toBeNull();
      return;
    }

    expect(stream.getByRole('button', { name: '按顺序继续' })).toBeTruthy();
    fireEvent.click(skip!);
    expect(await stream.findByRole('heading', { name: '久期适用条件' })).toBeTruthy();
    const skipped = within(stream.getByRole('article', { name: '用久期估算价格变动' }));
    expect(skipped.getByText('已跳过')).toBeTruthy();
    expect(skipped.queryByRole('group', { name: '本步知识点' })).toBeNull();
    expect(vi.mocked(api.get).mock.calls.some(([url]) => url === microLessonPath(2001))).toBe(false);
    expect(stream.queryByRole('heading', { name: '利率变动练习' })).toBeNull();
    const ribbon = within(chat.getByRole('list', { name: '本块学习步骤' }));
    expect(ribbon.getByRole('button', { name: /用久期估算价格变动/ }).dataset.state).toBe('skipped');
    expect(ribbon.getByRole('button', { name: /久期适用条件/, current: 'step' })).toBeTruthy();
    expect(ribbon.getByRole('button', { name: /利率变动练习/ }).dataset.state).toBe('pending');
    expect(chat.getByText('3 / 4')).toBeTruthy();
  });

  it('快检答错时显示所选选项的错因，重选答对后高亮下一幕', async () => {
    const wrongOptionFeedback = '收益率上升会拉高分母中的折现率，所以原有债券的价格会下降。';
    renderWorkbench({ lesson: atomId => ({
      ...lessonFor(atomId),
      ...(atomId === 2000 ? { quick_check: {
        ...durationQuickCheck, option_feedback: { B: wrongOptionFeedback },
      } } : {}),
    }) });
    const chat = await openBlockLearning();
    const stream = within(await chat.findByRole('region', { name: '本块学习流' }));
    const wrongOption = await stream.findByRole('button', { name: /B\. 价格上涨/ });
    const check = within(wrongOption.closest('section')!);
    const advance = () => stream.getByRole('button', { name: '秒懂，下一幕 →' });
    expect(advance().classList.contains('um-zen-secondary')).toBe(true);
    expect(within(wrongOption).getByText('B.').classList.contains('whitespace-nowrap')).toBe(true);
    expect(within(wrongOption).getByText('B.').classList.contains('shrink-0')).toBe(true);

    fireEvent.click(wrongOption);
    expect(check.getByRole('status').textContent).toContain(wrongOptionFeedback);
    expect(advance().classList.contains('um-zen-secondary')).toBe(true);
    fireEvent.click(stream.getByRole('button', { name: /A\. 价格下跌/ }));
    expect(check.getByRole('status').textContent).toContain('答对了');
    expect(stream.getByText(durationQuickCheck.explanation)).toBeTruthy();
    expect(stream.getByRole('button', { name: '进入下一幕 →' }).classList.contains('um-zen-primary')).toBe(true);
  });

  it('兴趣小结可选择讲给小宇听，按需查看骨架，退出时保留同一输入框的两份草稿', async () => {
    const post = renderWorkbench({
      currentTree: { ...tree, requirements: { intent_mode: 'quick_concept' } },
      currentProject: { ...project, stage_progress: {
        [durationBlock.id]: { status: 'explored', completed_step_ids: [200, 201] },
      } },
    });
    const chat = await openBlockLearning();
    const open = await chat.findByRole('button', { name: '讲给小宇听' });
    const input = chat.getByRole<HTMLTextAreaElement>('textbox', { name: '和小宇对话' });
    fireEvent.change(input, { target: { value: '待会儿问凸性' } });
    fireEvent.click(open);
    const explain = within(chat.getByRole('region', { name: '讲给小宇听' }));
    expect(explain.getByRole('heading', { name: durationBlock.core_question })).toBeTruthy();
    expect(chat.getByRole('textbox', { name: '和小宇对话' })).toBe(input);
    expect(input.value).toBe('');
    expect(explain.getByText('给我一点提示').closest('details')?.open).toBe(false);
    fireEvent.click(explain.getByText('给我一点提示'));
    expect(explain.getByText('一句话说清「债券久期」是什么。')).toBeTruthy();
    expect(explain.getByText('串起本块的要点：债券久期原理 · 用久期估算价格变动')).toBeTruthy();
    fireEvent.change(input, { target: { value: '利率上升时' } });
    fireEvent.click(explain.getByRole('button', { name: '返回本块学习' }));
    expect(input.value).toBe('待会儿问凸性');
    fireEvent.click(chat.getByRole('button', { name: '讲给小宇听' }));
    expect(input.value).toBe('利率上升时');
    expect(readChatStream).not.toHaveBeenCalled();
    fireEvent.click(chat.getByRole('button', { name: '发送消息' }));
    await chat.findByText('我们来计算债券久期。');
    expect(readChatStream.mock.calls[0][0].body).toMatchObject({
      conversation_id: savedSession.conversation_id, learning_activity: expect.objectContaining(activity),
      message: '【讲给小宇听】\n知识块：B02 · 债券久期\n核心问题：债券价格对利率有多敏感？\n\n【我的解释】\n利率上升时',
    });
    expect(input.value).toBe('');
    fireEvent.click(chat.getByRole('button', { name: '返回本块学习' }));
    expect(input.value).toBe('待会儿问凸性');
    expect(chat.getByRole('heading', { name: '本块小结' })).toBeTruthy();
    expect(chat.queryByText(/通关检测/)).toBeNull();
    expect(post.mock.calls.some(([path]) => path.endsWith('/quiz/') || path.endsWith('/stage-signal/'))).toBe(false);
  });

  it('讲述失败保留原文，返回后不向普通提问框写入上下文，仍能参加检测', async () => {
    readChatStream.mockImplementationOnce(async function* () {
      yield { done: true, is_error: true, full_content: '未能发送' };
    });
    renderWorkbench({ currentProject: { ...project, stage_progress: {
      [durationBlock.id]: { status: 'partial', completed_step_ids: [200, 201] },
    } } });
    const chat = await openBlockLearning();
    fireEvent.click(await chat.findByRole('button', { name: '讲给小宇听' }));
    const input = chat.getByRole<HTMLTextAreaElement>('textbox', { name: '和小宇对话' });
    fireEvent.change(input, { target: { value: '我想讲一个例子' } });
    fireEvent.click(chat.getByRole('button', { name: '发送消息' }));
    await waitFor(() => expect(readChatStream).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(input.disabled).toBe(false));
    expect(input.value).toBe('我想讲一个例子');
    fireEvent.click(chat.getByRole('button', { name: '返回本块学习' }));
    expect(input.value).toBe('');
    fireEvent.click(chat.getByRole('button', { name: /开始本块通关检测/ }));
    expect(await chat.findByText(assessmentStem)).toBeTruthy();
    expect(chat.queryByRole('button', { name: '讲给小宇听' })).toBeNull();
  });

  it('互动末幕可以带上当前知识块的实验继续讲述，回到原幕时不重复提交', async () => {
    const post = renderWorkbench({
      currentProject: { ...project, stage_progress: {
        [durationBlock.id]: { status: 'partial', completed_step_ids: [200] },
      } },
      lesson: id => ({ ...duelLesson(id), experiments_available: true }),
    });
    const { experiment_id } = mockExperiment();
    const chat = await openBlockLearning();
    await answerDurationDuel(chat, 2001, '看现金流时间');
    expect(chat.queryByRole('button', { name: '讲给小宇听' })).toBeNull();
    fireEvent.click(chat.getByRole('button', { name: /完成本幕/ }));
    await chat.findByRole('button', { name: '讲给小宇听' });
    const input = chat.getByRole<HTMLTextAreaElement>('textbox', { name: '和小宇对话' });
    fireEvent.change(input, { target: { value: '想试试调整利率' } });
    fireEvent.click(chat.getByRole('button', { name: '发送消息' }));
    const frame = await chat.findByTitle('利率变化', { selector: 'iframe' });
    fireEvent.click(chat.getByRole('button', { name: '讲给小宇听' }));
    expect(chat.getByTitle('利率变化', { selector: 'iframe' })).toBe(frame);
    fireEvent.change(input, { target: { value: '久期越长，价格通常越敏感。' } });
    fireEvent.click(chat.getByRole('button', { name: '发送消息' }));
    await chat.findByText('我们来计算债券久期。');
    expect(readChatStream.mock.calls[1][0].body.message).toContain(`实验 ID：${experiment_id}\n\n【我的解释】`);
    expect(chat.getByText('久期越长，价格通常越敏感。')).toBeTruthy();
    expect(chat.queryByText(/【讲给小宇听】|实验 ID：|【我的解释】/)).toBeNull();
    fireEvent.click(chat.getByRole('button', { name: '返回本块学习' }));
    expect(chat.getByRole('button', { name: '开始本块通关检测' })).toBeTruthy();
    expect(post.mock.calls.filter(([path, body]) => path === atomStageSignalPath(2001) && body.action === 'complete')).toHaveLength(1);
  });

  it('兴趣了解保留两幕互动与防坑记录，末步直接展示小结，不创建检测', async () => {
    const post = renderWorkbench({
      currentTree: { ...tree, requirements: { intent_mode: 'quick_concept' } }, lesson: duelLesson,
      saveStageSignal: () => unscheduledStage,
    });
    const chat = await openBlockLearning();
    await chat.findByRole('heading', { name: '认识久期' });
    expect(chat.queryByText(/直接做本块检测|快检题/)).toBeNull();
    await answerDurationDuel(chat, 2000, '只看面值');
    fireEvent.click(chat.getByRole('button', { name: /继续探索/ }));
    await answerDurationDuel(chat, 2001, '看现金流时间');
    expect(post).toHaveBeenCalledWith(stageSignalPath, expect.objectContaining({ action: 'pitfall' }));
    fireEvent.click(chat.getByRole('button', { name: /查看本块小结/ }));
    expect(await chat.findByRole('heading', { name: '本块小结' })).toBeTruthy();
    expect(chat.queryByText(/通关检测|快检题|已掌握|闭卷回血|已初通/)).toBeNull();
    expect(post.mock.calls.some(([path]) => path.endsWith('/quiz/'))).toBe(false);
    fireEvent.click(chat.getByRole('button', { name: /继续探索.*现金流折现/ }));
    expect(await chat.findByRole('heading', { name: /B01 · 现金流折现/ })).toBeTruthy();
  });

  it('兴趣了解普通微课隐藏快检，阅读进度保存失败后可重试，最后一块可回图谱', async () => {
    let reads = 0;
    const post = renderWorkbench({
      currentTree: { ...tree, requirements: { intent_mode: 'quick_concept' } },
      currentProject: { ...project, stage_progress: {
        10: { status: 'explored', completed_step_ids: [100, 101] },
        20: { status: 'exploring', completed_step_ids: [201] },
      } },
      lesson: atomId => ({ ...lessonFor(atomId), version: 1 }),
      saveStageSignal: signal => {
        if (signal.action === 'explore' && ++reads === 1) throw new Error('offline');
        return unscheduledStage;
      },
    });
    const graph = within(await findGraph());
    expect(graph.getByRole('button', { name: /现金流折现.*已了解/ })).toBeTruthy();
    expect(graph.getByRole('button', { name: /债券久期.*探索中/ })).toBeTruthy();
    const chat = await openBlockLearning();
    await chat.findByText(microLessonSummary);
    fireEvent.click(screen.getByRole('button', { name: '打开学习路径' }));
    const path = within(await screen.findByRole('region', { name: '学习路径画布' }));
    expect(path.getByRole('heading', { name: '项目全局学习路径 (1/2 块)' })).toBeTruthy();
    expect(path.getByText('当前学习中 · Step 1/2')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: '打开学习路径' }));
    expect(chat.queryByText(durationQuickCheck.question)).toBeNull();
    expect(chat.queryByText(/直接做本块检测|快检题/)).toBeNull();
    fireEvent.click(chat.getByRole('button', { name: /查看本块小结/ }));
    expect(await chat.findByText(/探索进度未保存/)).toBeTruthy();
    fireEvent.click(chat.getByRole('button', { name: '重试' }));
    expect(await chat.findByRole('heading', { name: '本块小结' })).toBeTruthy();
    expect(post).toHaveBeenCalledWith(stageSignalPath, expect.objectContaining({ action: 'explore', lesson_version: 1 }));
    expect(chat.queryByText(/开始本块通关检测|继续探索：/)).toBeNull();
    fireEvent.click(chat.getByRole('button', { name: '返回图谱继续探索' }));
    expect(await findGraph()).toBeTruthy();
  });

  it('兴趣了解进入已读完的知识块显示小结，旧复习安排不再拦截', async () => {
    renderWorkbench({
      currentTree: { ...tree, requirements: { intent_mode: 'quick_concept' } }, lesson: duelLesson,
      currentProject: { ...project, stage_progress: {
        20: { status: 'due', review_atom_id: 2000, completed_step_ids: [200, 201] },
      } },
    });
    const graph = within(await findGraph());
    expect(graph.getByRole('button', { name: /现金流折现.*未探索/ })).toBeTruthy();
    expect(graph.getByRole('button', { name: /债券久期.*已了解/ })).toBeTruthy();
    expect(graph.queryByText(/闭卷回血|待闭卷回血|前置锁定/)).toBeNull();
    const chat = await openBlockLearning();
    expect(await chat.findByRole('heading', { name: '本块小结' })).toBeTruthy();
    expect(chat.queryByText(/通关检测|直接做本块检测/)).toBeNull();
  });

  it.each(['hands_on', 'deep_exam'] as const)('%s 追问答错且未安排复习时，末幕只推进一次，后续步骤结束后不再绕回错题', async intent => {
    const post = renderWorkbench({
      currentTree: { ...tree, requirements: { intent_mode: intent } }, lesson: duelLesson, assessmentResult: 'pass',
    });
    const chat = await openBlockLearning();
    await answerDurationDuel(chat, 2000, '只看面值');
    expect(chat.getByText('2 / 2')).toBeTruthy();
    expect(chat.queryByRole('button', { name: /继续下一幕/ })).toBeNull();
    fireEvent.click(chat.getByRole('button', { name: /继续学习下一步/ }));

    await answerDurationDuel(chat, 2001, '看现金流时间');
    const attempts = (atomId: number) => post.mock.calls.filter(([path, body]) =>
      path === atomStageSignalPath(atomId) && body.action === 'complete');
    expect(attempts(2000)).toHaveLength(1);
    expect(attempts(2000)[0][1].choices.reason_id).toBe('wrong');
    fireEvent.click(chat.getByRole('button', { name: /完成本幕/ }));

    const assess = await chat.findByRole<HTMLButtonElement>('button', { name: '开始本块通关检测' });
    await waitFor(() => expect(assess.disabled).toBe(false));
    expect(attempts(2001)).toHaveLength(1);
    expect(attempts(2001)[0][1].choices.reason_id).toBe('right');
    expect(chat.queryByRole('button', { name: /继续下一幕|继续学习下一步|完成本幕/ })).toBeNull();
    fireEvent.click(assess);

    const assessment = within(await chat.findByRole('region', { name: '本块通关检测' }));
    expect(await assessment.findByText(assessmentStem)).toBeTruthy();
    fireEvent.click(assessment.getByRole('button', { name: /价格下跌/ }));
    fireEvent.click(await assessment.findByRole('button', { name: /查看结算/ }));
    expect(await assessment.findByRole('heading', { name: '本块已初通' })).toBeTruthy();
    expect(assessment.queryByText('跳级通关')).toBeNull();
    fireEvent.click(assessment.getByRole('button', { name: /返回图谱，点亮本块并解锁下一块/ }));
    expect(await within(await findGraph()).findByRole('button', { name: /债券久期.*初通完成/ })).toBeTruthy();
  });

  it('从服务器恢复乱序学习进度，跳过中间已完成的步骤', async () => {
    const extraAtom: TreeAtomPoint = { ...makeAtom(durationBlock), id: 2003, code: 'B02A4', name: '久期适用条件' };
    const finishedStep = durationBlock.steps[1];
    const extended = { ...durationBlock, steps: [...durationBlock.steps, {
      ...finishedStep, id: 202, step_index: 3, step_title: extraAtom.name, intra_lines: [],
      step_atoms: [{ atom: extraAtom.id, membership_type: 'core', position: 0 }],
    }] };
    const post = renderWorkbench({
      currentTree: { ...tree, blocks: [discountBlock, extended], atoms: [...tree.atoms, extraAtom] },
      currentProject: {
        ...project,
        stage_progress: { [durationBlock.id]: { status: 'partial', completed_step_ids: [finishedStep.id] } },
      },
      lesson: duelLesson,
    });
    const chat = await openBlockLearning();
    await answerDurationDuel(chat, 2000, '看现金流时间');
    fireEvent.click(chat.getByRole('button', { name: /继续学习下一步/ }));
    await answerDurationDuel(chat, 2003, '只看面值');
    expect(api.get).not.toHaveBeenCalledWith(microLessonPath(2001), expect.anything());
    expect(post.mock.calls.some(([path]) => path === atomStageSignalPath(2001))).toBe(false);
    fireEvent.click(chat.getByRole('button', { name: /完成本幕/ }));
    const assess = await chat.findByRole<HTMLButtonElement>('button', { name: '开始本块通关检测' });
    await waitFor(() => expect(assess.disabled).toBe(false));
    expect(chat.queryByRole('button', { name: /继续下一幕|继续学习下一步|完成本幕/ })).toBeNull();
  });

  it('复习提示已过期时回到真正未完成的学习步骤', async () => {
    const post = renderWorkbench({
      currentProject: {
        ...project,
        stage_progress: {
          [durationBlock.id]: {
            status: 'partial', review_atom_id: 2001, completed_step_ids: [durationBlock.steps[1].id],
          },
        },
      },
      lesson: duelLesson,
    });
    const chat = await openBlockLearning(/债券久期.*闭卷回血/);
    await waitFor(() => expect(api.get).toHaveBeenCalledWith(atomStageSignalPath(2001), expect.anything()));
    await answerDurationDuel(chat, 2000, '只看面值');
    fireEvent.click(chat.getByRole('button', { name: /完成本幕/ }));
    const assess = await chat.findByRole<HTMLButtonElement>('button', { name: '开始本块通关检测' });
    await waitFor(() => expect(assess.disabled).toBe(false));

    expect(post).toHaveBeenCalledWith(stageSignalPath, expect.objectContaining({
      action: 'complete', choices: { prediction_id: 'short', reason_id: 'wrong' },
    }));
    expect(post.mock.calls.some(([path, body]) => path === atomStageSignalPath(2001) && body.action === 'complete')).toBe(false);
  });

  it('重新进入已经学完但未安排复习的知识块，可直接开始通关检测', async () => {
    const post = renderWorkbench({
      currentProject: {
        ...project,
        stage_progress: {
          [durationBlock.id]: { status: 'partial', completed_step_ids: durationBlock.steps.map(step => step.id) },
        },
      },
      lesson: duelLesson,
    });
    const chat = await openBlockLearning();
    const stream = within(await chat.findByRole('region', { name: '本块学习流' }));
    const assess = await stream.findByRole('button', { name: /开始本块通关检测/ });
    expect(stream.queryByRole('button', { name: /继续下一幕|继续学习下一步|完成本幕/ })).toBeNull();
    fireEvent.click(assess);
    expect(await chat.findByText(assessmentStem)).toBeTruthy();
    expect(post.mock.calls.some(([path, body]) => path.endsWith('/stage-signal/') && body.action === 'complete')).toBe(false);
  });

  it('双击保存只提交一次，错题和完成记录均保存成功后才从重试推进', async () => {
    const pitfallFailure = Promise.withResolvers<StageSignalsResponse>();
    const completeFailure = Promise.withResolvers<StageSignalsResponse>();
    const pitfallRetry = Promise.withResolvers<StageSignalsResponse>();
    const completeRetry = Promise.withResolvers<StageSignalsResponse>();
    const pitfallResponses = [pitfallFailure.promise, pitfallRetry.promise];
    const completeResponses = [completeFailure.promise, completeRetry.promise];
    const savedPitfall = { ...unscheduledStage, pitfalls: [{ id: 3, title: '只看面值', body: '核对现金流时间。' }] };
    const post = renderWorkbench({
      lesson: duelLesson,
      saveStageSignal: signal => {
        if (signal.action === 'pitfall') return pitfallResponses.shift()!;
        if (signal.action === 'complete') return completeResponses.shift()!;
        return unscheduledStage;
      },
    });
    const chat = await openBlockLearning();
    await answerDurationDuel(chat, 2000, '只看面值');

    const submissions = () => post.mock.calls
      .filter(([path, body]) => path === stageSignalPath && ['pitfall', 'complete'].includes(body.action))
      .map(([, body]) => body.action);
    const proceed = chat.getByRole('button', { name: /继续学习下一步/ });
    act(() => {
      fireEvent.click(proceed);
      fireEvent.click(proceed);
    });
    expect(chat.getByRole('heading', { name: duelPrompts[2000] })).toBeTruthy();
    expect(chat.queryByRole('button', { name: /开始本块通关检测/ })).toBeNull();

    await waitFor(() => expect(submissions()).toEqual(['pitfall']));
    await act(async () => pitfallFailure.reject(new Error('temporary pitfall save failure')));
    await waitFor(() => expect(submissions()).toEqual(['pitfall', 'complete']));
    await act(async () => completeFailure.reject(new Error('temporary completion save failure')));

    const alert = await chat.findByRole('alert');
    expect(alert.textContent).toContain('学习记录暂时无法保存');
    const retry = within(alert).getByRole<HTMLButtonElement>('button', { name: '重试' });
    await waitFor(() => expect(retry.disabled).toBe(false));
    act(() => {
      fireEvent.click(retry);
      fireEvent.click(retry);
    });
    await waitFor(() => expect(submissions()).toEqual(['pitfall', 'complete', 'pitfall']));
    expect(chat.getByRole('heading', { name: duelPrompts[2000] })).toBeTruthy();
    await act(async () => pitfallRetry.resolve(savedPitfall));
    await waitFor(() => expect(submissions()).toEqual(['pitfall', 'complete', 'pitfall', 'complete']));
    expect(chat.getByRole('heading', { name: duelPrompts[2000] })).toBeTruthy();
    expect(await chat.findByRole('button', { name: /防坑档案 1/ })).toBeTruthy();
    expect(post).toHaveBeenCalledWith(stageSignalPath, expect.objectContaining({
      action: 'pitfall', source: 'reason', item_id: 'wrong',
    }));
    await act(async () => completeRetry.resolve(savedPitfall));
    await answerDurationDuel(chat, 2001, '看现金流时间');
    expect(submissions()).toEqual(['pitfall', 'complete', 'pitfall', 'complete']);
    expect(chat.queryByRole('alert')).toBeNull();
  });

  it('末幕没有答题选项时仍保存步骤，离开后返回可重试并进入检测', async () => {
    const firstSave = Promise.withResolvers<StageSignalsResponse>();
    const saves = [firstSave.promise, unscheduledStage];
    const currentTree = { ...tree, blocks: [discountBlock, { ...durationBlock, steps: [durationBlock.steps[0]] }] };
    const post = renderWorkbench({
      currentTree,
      lesson: atomId => {
        const lesson = duelLesson(atomId);
        return { ...lesson, stages: lesson.stages!.slice(0, 1) };
      },
      saveStageSignal: signal => signal.action === 'complete' ? saves.shift()! : unscheduledStage,
    });
    const submissions = () => post.mock.calls.filter(([path, body]) => path === stageSignalPath && body.action === 'complete');
    const chat = await openBlockLearning();
    const returnToGraph = chat.getByRole('button', { name: '返回知识图谱' });
    fireEvent.click(await chat.findByRole('button', { name: /完成本幕/ }));
    const blockedAssessment = await chat.findByRole<HTMLButtonElement>('button', { name: '开始本块通关检测' });
    expect(blockedAssessment.disabled).toBe(true);
    await waitFor(() => expect(submissions()).toHaveLength(1));
    expect(submissions()[0][1]).toMatchObject({ stage_index: 0, stage_id: 'intro', choices: {} });

    fireEvent.click(returnToGraph);
    await findGraph();
    await act(async () => firstSave.reject(new Error('temporary save failure')));
    const reopened = await openBlockLearning();
    const alert = await reopened.findByRole('alert');
    expect(alert.textContent).toContain('学习记录暂时无法保存');
    const assessment = reopened.getByRole<HTMLButtonElement>('button', { name: '开始本块通关检测' });
    expect(assessment.disabled).toBe(true);
    fireEvent.click(within(alert).getByRole('button', { name: '重试' }));

    await waitFor(() => expect(assessment.disabled).toBe(false));
    expect(submissions()).toHaveLength(2);
    expect(submissions()[1][1]).toEqual(submissions()[0][1]);
    fireEvent.click(assessment);
    expect(await reopened.findByText(assessmentStem)).toBeTruthy();
  });

  it('v2 互动舞台提交归类结果后，最后一幕可原地进入本块检测', async () => {
    const prompt = '按利率敏感度归类这两只债券';
    const currentTree = { ...tree, blocks: [discountBlock, { ...durationBlock, steps: [durationBlock.steps[0]] }] };
    const post = renderWorkbench({ currentTree, lesson: atomId => atomId === 2000 ? {
      ...lessonFor(atomId),
      version: 2,
      schema_version: 'v2',
      stages: [{
        kind: 'asset_sort', stage_id: 'duration-sort', prompt,
        buckets: [
          { id: 'lower', title: '较低敏感度', sub: '价格对利率的变化幅度较小' },
          { id: 'higher', title: '较高敏感度', sub: '价格对利率的变化幅度较大' },
        ],
        items: [
          { id: 'one-year', label: '一年期零息债券', target_bucket_id: 'lower', wrong_hint: '现金流更早收回。' },
          { id: 'ten-years', label: '十年期零息债券', target_bucket_id: 'higher', wrong_hint: '现金流更晚收回。' },
        ],
      }],
    } : lessonFor(atomId) });

    const chat = await openBlockLearning();
    await chat.findByRole('heading', { name: prompt });
    const stream = within(chat.getByRole('region', { name: '本块学习流' }));
    expect(chat.getByRole('list', { name: '互动舞台进度' })).toBeTruthy();
    expect(chat.getByText('1 / 1')).toBeTruthy();
    expect(stream.queryByText(durationQuickCheck.question)).toBeNull();

    fireEvent.click(stream.getByRole('button', { name: '一年期零息债券' }));
    fireEvent.click(stream.getByRole('button', { name: /较低敏感度/ }));
    fireEvent.click(stream.getByRole('button', { name: '十年期零息债券' }));
    fireEvent.click(stream.getByRole('button', { name: /较高敏感度/ }));
    fireEvent.click(stream.getByRole('button', { name: /完成归类/ }));
    await waitFor(() => expect(post).toHaveBeenCalledWith(stageSignalPath, {
      action: 'complete', project_id: projectId, block_id: durationBlock.id, lesson_version: 2, stage_index: 0, stage_id: 'duration-sort',
      choices: { placements: { 'one-year': 'lower', 'ten-years': 'higher' } },
    }));

    const start = await stream.findByRole<HTMLButtonElement>('button', { name: '开始本块通关检测' });
    await waitFor(() => expect(start.disabled).toBe(false));
    const composer = chat.getByRole('textbox', { name: '和小宇对话' });
    const pane = start.closest('.um-agent-scroll');
    fireEvent.click(start);
    expect((await chat.findByText(assessmentStem)).closest('.um-agent-scroll')).toBe(pane);
    expect(chat.getByRole('textbox', { name: '和小宇对话' })).toBe(composer);
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('保留旧微课，主动更新失败后可以重试并打开新阶段', async () => {
    const stage = {
      kind: 'decision_probe' as const, stage_id: 'old-probe', title: '旧情境', lead: '判断价格方向',
      clues: [
        { title: '利率', body: '市场利率上升' },
        { title: '现金流', body: '未来现金流固定' },
      ],
      options: [
        { id: 'drop', label: '下跌', is_correct: true, feedback: '现金流折现值下降' },
        { id: 'rise', label: '上涨', is_correct: false, feedback: '更高的折现率会压低价格' },
      ],
    };
    const previous: AtomMicroLessonResponse = {
      ...lessonFor(2000), id: 41, version: 2, schema_version: 'v2',
      upgrade_available: true, stale_reason: 'new_source_aligned', stages: [stage],
    };
    const refreshed: AtomMicroLessonResponse = {
      ...previous, version: 3, upgrade_available: false, stale_reason: '',
      stages: [{ ...stage, stage_id: 'new-probe', title: '更新后的情境' }],
    };
    const first = Promise.withResolvers<AtomMicroLessonResponse>();
    const generateLesson = vi.fn<() => AtomMicroLessonResponse | Promise<AtomMicroLessonResponse>>()
      .mockReturnValueOnce(first.promise).mockReturnValueOnce(refreshed);
    const lesson = vi.fn((atomId: number) => atomId === 2000 ? previous : lessonFor(atomId));
    const post = renderWorkbench({ lesson, generateLesson });
    const chat = await openBlockLearning();

    expect(await chat.findByRole('heading', { name: '旧情境' })).toBeTruthy();
    expect(chat.getByText('新讲义已对齐')).toBeTruthy();
    expect(generateLesson).not.toHaveBeenCalled();
    await waitFor(() => expect(post).toHaveBeenCalledWith(stageSignalPath, {
      action: 'start', project_id: projectId, block_id: durationBlock.id, lesson_version: 2,
    }));

    fireEvent.click(chat.getByRole('button', { name: '更新微课' }));
    expect(await chat.findByRole('button', { name: '正在更新…' })).toHaveProperty('disabled', true);
    expect(chat.getByRole('heading', { name: '旧情境' })).toBeTruthy();
    const refreshError = '生成内容未通过教学检查，请重试。';
    lesson.mockReturnValueOnce({ ...previous, status: 'ready', failure_reason: 'novice_first_stage', error_message: refreshError });
    first.resolve({ ...previous, exists: false, status: 'generating' });
    await waitFor(() => expect(queryClient.getQueryData([
      'knowledge-atom-micro-lesson', user.id, buildId, 2000, 'novice', 'intuition',
    ])).toMatchObject({ status: 'generating' }));
    expect(chat.getByRole('heading', { name: '旧情境' })).toBeTruthy();
    expect(chat.getByRole('button', { name: '正在更新…' })).toHaveProperty('disabled', true);
    expect(await chat.findByText(refreshError, {}, { timeout: 4000 })).toBeTruthy();
    expect(chat.getByRole('heading', { name: '旧情境' })).toBeTruthy();
    expect(generateLesson).toHaveBeenCalledTimes(1);

    fireEvent.click(chat.getByRole('button', { name: '更新微课' }));
    expect(await chat.findByRole('heading', { name: '更新后的情境' })).toBeTruthy();
    expect(chat.queryByRole('button', { name: '更新微课' })).toBeNull();
    expect(post).toHaveBeenCalledWith(microLessonPath(2000), {
      regenerate: true, style: 'intuition', learner_level: 'novice',
    }, { timeout: 75_000 });
  });

  it('动手试试只发送当前幕的任务，继续讲解、返回时保留原会话、作答和草稿', async () => {
    const post = renderWorkbench({ lesson: experimentLesson });
    const { goal, experiment } = experimentLesson(2000).teaching_plan.stage_plan[1];
    const chat = await openBlockLearning();
    const next = await chat.findByRole('button', { name: /继续下一幕/ });
    const stream = within(chat.getByRole('region', { name: '本块学习流' }));
    expect(stream.queryByRole('button', { name: '动手试试' })).toBeNull();
    fireEvent.click(next);
    fireEvent.click(await stream.findByRole('button', { name: /短久期/ }));
    const input = chat.getByRole('textbox', { name: '和小宇对话' }) as HTMLTextAreaElement;
    fireEvent.change(input, { target: { value: '稍后再问这个问题' } });
    const { conversation_id, experiment_id } = mockExperiment();
    expect(stream.getByText(experiment)).toBeTruthy();
    expect(readChatStream).not.toHaveBeenCalled();
    fireEvent.click(stream.getByRole('button', { name: '动手试试' }));
    const explain = await chat.findByRole('button', { name: '继续讲解' });
    expect(chat.getByTitle('利率变化', { selector: 'iframe' })).toBeTruthy();
    expect(chat.queryByText(/【本幕资料】/)).toBeNull();
    expect(chat.getByText(/我想动手试试/).textContent).toContain(experiment);
    expect(readChatStream).toHaveBeenCalledTimes(1);
    expect(readChatStream.mock.calls[0][0].body).toMatchObject({
      conversation_id, project_id: projectId, learning_activity: expect.objectContaining(activity),
      message: '我想动手试试，请为这幕微课制作交互实验。\n\n【本幕资料】\n知识点「债券久期计算」\n本幕目标「' + goal + '」\n动手任务「' + experiment + '」',
    });
    expect(input.value).toBe('稍后再问这个问题');
    fireEvent.click(explain);
    await chat.findByText('我们来计算债券久期。');
    expect(readChatStream.mock.calls[1][0].body).toMatchObject({ conversation_id, message: expect.stringContaining(experiment_id) });
    expect(readChatStream.mock.calls[1][0].body.message).toContain('"rate":5');
    const pane = input.closest('.um-agent-chat-body')!.querySelector<HTMLElement>('.um-agent-scroll')!;
    pane.scrollTop = 800;
    fireEvent.click(chat.getByRole('button', { name: '回到本幕' }));
    expect(pane.scrollTop).toBe(0);
    expect(chat.getByRole('textbox', { name: '和小宇对话' })).toBe(input);
    expect(input.value).toBe('稍后再问这个问题');
    expect(stream.getByRole('button', { name: /短久期/ }).getAttribute('aria-pressed')).toBe('true');
    expect(post.mock.calls.some(([path, body]) => path === stageSignalPath && body.action !== 'start')).toBe(false);
  });

  it('动手试试发送失败时，实验指令不填入空白提问框', async () => {
    renderWorkbench({ lesson: experimentLesson });
    readChatStream.mockImplementationOnce(async function* () {
      yield { done: true, is_error: true, full_content: '未能发送' };
    });
    const chat = await openBlockLearning();
    fireEvent.click(await chat.findByRole('button', { name: /继续下一幕/ }));
    const button = await chat.findByRole<HTMLButtonElement>('button', { name: '动手试试' });
    fireEvent.click(button);
    await waitFor(() => expect(readChatStream).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(button.disabled).toBe(false));
    expect(chat.getByRole<HTMLTextAreaElement>('textbox', { name: '和小宇对话' }).value).toBe('');
    expect(chat.getByRole('heading', { name: duelPrompts[2000] })).toBeTruthy();
  });

  it.each([
    { available: false, closedBook: false },
    { available: true, closedBook: true },
  ])('账号未开放实验或正在闭卷复习时不展示实验任务（闭卷：$closedBook）', async ({ available, closedBook }) => {
    renderWorkbench({ lesson: atomId => ({
      ...duelLesson(atomId), experiments_available: available,
      teaching_plan: {
        knowledge_logic: { type: '并列', elements: ['短久期', '长久期'], relation: '对比' },
        stage_plan: [
          { kind: 'diagram_anatomy', action: '区分', goal: '分辨两只债券', experiment: '拖动利率' },
          { kind: 'scenario_duel', action: '预测', goal: '预测价格变化', experiment: '' },
        ],
      },
    }) });
    if (closedBook) {
      const get = vi.mocked(api.get).getMockImplementation()!;
      vi.mocked(api.get).mockImplementation(async (url, options) => url === stageSignalPath
        ? { data: { ...unscheduledStage, review_status: 'due',
          review_question: { kind: 'choice', prompt: '闭卷判断利率风险', options: [{ id: 'a', label: '债券甲' }] } } }
        : get(url, options));
    }
    const chat = await openBlockLearning();
    await chat.findByRole('heading', { name: closedBook ? '闭卷判断利率风险' : '认识久期' });
    expect(chat.queryByRole('button', { name: '动手试试' })).toBeNull();
    expect(chat.queryByText('拖动利率')).toBeNull();
  });

  it('请求大白话讲解时在当前幕下方追加对话并保留原微课', async () => {
    const post = renderWorkbench();
    const chat = await openBlockLearning();
    const stream = within(await chat.findByRole('region', { name: '本块学习流' }));
    const lesson = await stream.findByText(microLessonSummary);
    const activeScene = lesson.closest('article')!;
    fireEvent.click(stream.getByRole('button', { name: '有点晕，换种大白话讲' }));
    await waitFor(() => expect(readChatStream).toHaveBeenCalledWith(expect.objectContaining({
      body: expect.objectContaining({
        conversation_id: savedSession.conversation_id,
        message: expect.stringContaining('把本幕的「债券久期计算」用大白话重新讲一遍'),
        learning_activity: expect.objectContaining(activity),
      }),
    })));
    const reply = await chat.findByText('我们来计算债券久期。');
    expect(activeScene.nextElementSibling?.contains(reply)).toBe(true);
    expect(stream.getByText(microLessonSummary)).toBe(lesson);
    expect(post.mock.calls.some(([path]) => path === microLessonPath(2000))).toBe(false);
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('底部提问保留学习上下文，返回图谱后复用会话与当前幕', async () => {
    const post = renderWorkbench();
    const graph = within(await findGraph());
    expect(graph.getByText(firstStage.title)).toBeTruthy();
    expect(graph.getByText(secondStage.title)).toBeTruthy();
    expect(graph.getAllByTitle('未读')).toHaveLength(2);
    const chat = await openBlockLearning(/债券久期.*进入学习/);
    const stream = within(await chat.findByRole('region', { name: '本块学习流' }));
    fireEvent.click(stream.getByRole('button', { name: /秒懂，下一幕/ }));
    await stream.findByRole('heading', { name: '用久期估算价格变动' });
    const input = chat.getByRole('textbox', { name: '和小宇对话' });
    fireEvent.change(input, { target: { value: '如何计算债券久期？' } });
    fireEvent.click(chat.getByRole('button', { name: '发送消息' }));
    await waitFor(() => expect(readChatStream).toHaveBeenCalledWith(expect.objectContaining({ body: expect.objectContaining({
      conversation_id: savedSession.conversation_id, project_id: projectId, message: '如何计算债券久期？',
      learning_activity: expect.objectContaining(activity),
    }) })));
    await chat.findByText('我们来计算债券久期。');
    expect(stream.getByRole('heading', { name: '用久期估算价格变动' })).toBeTruthy();
    fireEvent.click(chat.getByRole('button', { name: '返回知识图谱' }));
    expect(within(await findGraph()).getByTitle('未读').closest('button')?.textContent).toContain(discountBlock.short_title);
    const reopened = await openBlockLearning(/债券久期.*继续学习/);
    expect(await reopened.findByText('我们来计算债券久期。')).toBeTruthy();
    expect(within(reopened.getByRole('list', { name: '本块学习步骤' })).getByRole('button', {
      name: /用久期估算价格变动/, current: 'step',
    })).toBeTruthy();
    expect(screen.queryByRole('region', { name: '学习路径画布' })).toBeNull();
    const createCalls = post.mock.calls.filter(([url]) => url === `/ai/projects/${projectId}/block-conversations/`);
    expect(createCalls).toHaveLength(1);
    expect(createCalls[0][1]).toMatchObject({ title: savedSession.title, learning_activity: expect.objectContaining(activity) });
  });

  it('正文仅标注去重后的术语，点词可读解释并在当前幕接着问', async () => {
    const concept = '价格敏感度';
    const explanation = '价格敏感度描述利率变化时，债券价格会变动多少。同样涨一个基点，敏感度高的债券跌得更多。';
    renderWorkbench({ lesson: atomId => atomId === 2001 ? {
      ...lessonFor(atomId),
      hook_summary: '修正久期衡量债券的价格敏感度，估算收益率小幅变化时的价格变动。',
      narration_script: '收益率曲线大致平行移动时，用基点表示收益率变化，再用价格敏感度估算债券的价格变动。持有期收益还会受到利息收入的影响。',
      key_terms: [
        { term: concept, explanation },
        { term: concept, explanation },
        { term: '敏感度', explanation },
        { term: '修正久期', explanation: '修正久期度量债券价格随收益率变化的敏感度。' },
        { term: '收益率曲线', explanation: '把不同期限的债券收益率连成一条线。它反映投资者为持有不同期限的债券所要求的收益。' },
        { term: '基点', explanation: '一个基点是 0.01 个百分点。例如利率从 3% 升到 3.05%，就上升了 5 个基点。' },
        { term: '持有期收益', explanation: '持有期收益反映一段时间内投资带来的回报。利息和价格变动都会影响这笔回报。' },
      ],
    } : lessonFor(atomId) });
    const chat = await openBlockLearning();
    const ribbon = within(chat.getByRole('list', { name: '本块学习步骤' }));
    const next = ribbon.getByRole('button', { name: /用久期估算价格变动/ });
    expect(next.getAttribute('title')).toBe('用久期估算价格变动');
    fireEvent.click(next);
    expect(ribbon.getByRole('button', { name: /用久期估算价格变动/, current: 'step' })).toBeTruthy();
    const stream = within(chat.getByRole('region', { name: '本块学习流' }));
    const atoms = within(await stream.findByRole('group', { name: '本步知识点' }));
    expect(atoms.getByRole('button', { name: modifiedDurationAtom.name, pressed: true })).toBeTruthy();
    expect(await stream.findByRole('button', { name: concept })).toBeTruthy();
    fireEvent.click(atoms.getByRole('button', { name: convexityAtom.name }));
    expect(atoms.getByRole('button', { name: convexityAtom.name, pressed: true })).toBeTruthy();
    expect(api.get).toHaveBeenCalledWith(microLessonPath(2002), expect.anything());
    fireEvent.click(atoms.getByRole('button', { name: modifiedDurationAtom.name }));

    const trigger = stream.getByRole('button', { name: concept });
    const lessonCard = trigger.closest('.um-zen-lesson')!;
    expect(trigger.closest('p')?.className).toBe('um-zen-hook');
    expect(Array.from(lessonCard.querySelectorAll('.um-zen-term'), term => term.textContent)).toEqual([concept]);
    fireEvent.click(stream.getByRole('button', { name: '展开详细例子', expanded: false }));
    expect(Array.from(lessonCard.querySelectorAll('.um-zen-term'), term => term.textContent))
      .toEqual([concept, '收益率曲线', '基点']);
    expect(lessonCard.querySelector('.um-zen-concepts')).toBeNull();
    expect(stream.queryByRole('button', { name: '收益率与价格反向变动' })).toBeNull();
    fireEvent.click(trigger);
    const popover = within(await screen.findByRole('dialog', { name: concept }));
    expect(popover.getByText(explanation)).toBeTruthy();
    fireEvent.click(popover.getByRole('button', { name: '让小宇展开讲' }));
    await waitFor(() => expect(readChatStream).toHaveBeenCalledWith(expect.objectContaining({
      body: expect.objectContaining({ conversation_id: savedSession.conversation_id, learning_activity: expect.objectContaining(activity) }),
    })));
    const [{ body }] = readChatStream.mock.calls[0];
    for (const context of [durationBlock.short_title, modifiedDurationAtom.name, concept]) expect(body.message).toContain(context);
    expect(await chat.findByText('我们来计算债券久期。')).toBeTruthy();
    expect(stream.getByRole('button', { name: concept })).toBe(trigger);
    expect(stream.getByRole('heading', { name: '用久期估算价格变动' })).toBeTruthy();
  });

  it('完成最后一幕后汇总核心要点，可以接着学习下一块', async () => {
    renderWorkbench();
    const chat = await openBlockLearning(/^现金流折现 · .*进入学习$/);
    const stream = within(await chat.findByRole('region', { name: '本块学习流' }));
    expect(await stream.findByText(discountSummary)).toBeTruthy();
    fireEvent.click(stream.getByRole('button', { name: /秒懂，下一幕/ }));
    expect(await stream.findByText(reinvestmentSummary)).toBeTruthy();
    fireEvent.click(stream.getByRole('button', { name: /完成本块，生成认知卡片/ }));
    const card = within((await stream.findByRole('heading', { name: '本块认知卡片' })).closest('article')!);
    expect(card.getByText(discountSummary)).toBeTruthy();
    expect(card.getByText(reinvestmentSummary)).toBeTruthy();
    const ribbon = within(chat.getByRole('list', { name: '本块学习步骤' }));
    expect(ribbon.getAllByRole('button').map(button => button.dataset.state)).toEqual(['done', 'done']);
    expect(card.getByRole('button', { name: /返回图谱看进度/ })).toBeTruthy();
    fireEvent.click(card.getByRole('button', { name: /下一块：B02 · 债券久期/ }));
    expect(await chat.findByRole('heading', { name: savedSession.title })).toBeTruthy();
    expect(screen.queryByRole('region', { name: '学习路径画布' })).toBeNull();
  });

  it('保留全屏步骤图与其中的资源和任务入口', async () => {
    renderWorkbench();
    const chat = await openBlockLearning();
    fireEvent.click(chat.getByRole('button', { name: '全屏查看本块步骤图' }));
    const fullscreen = within(await screen.findByRole('dialog', { name: savedSession.title }));
    const stepSummary = fullscreen.getByText('本块学习步骤', { selector: 'summary' });
    const stepDetails = stepSummary.closest('details')!;
    expect(stepDetails.open).toBe(false);
    expect(fullscreen.getByLabelText('知识块步骤图')).toBeTruthy();
    fireEvent.click(stepSummary);
    expect(stepDetails.open).toBe(true);
    expect(within(fullscreen.getByRole('list', { name: '本块学习步骤' })).getByText(/第\s*1\s*步/)).toBeTruthy();
    expect(fullscreen.getByText(/需要先会：B01 · 现金流折现计算/).title).toBe('用现金流现值衡量久期。');
    fireEvent.click(fullscreen.getByRole('button', { name: /退出全屏/ }));
    expect(screen.queryByLabelText('知识块步骤图')).toBeNull();

    fireEvent.click(chat.getByRole('button', { name: '全屏查看本块步骤图' }));
    const reopened = within(await screen.findByRole('dialog', { name: savedSession.title }));
    expect(reopened.getByText('本块学习步骤', { selector: 'summary' }).closest('details')?.open).toBe(false);
    fireEvent.click(reopened.getByRole('button', { name: '资源与任务' }));
    expect(await screen.findByRole('heading', { name: '资料源' })).toBeTruthy();
    expect(chat.getByRole('button', { name: '资料与笔记', expanded: true })).toBeTruthy();
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('学习顶栏和学习路径可打开资料，已对齐切片可定位原文', async () => {
    const post = renderWorkbench();
    const chat = await openBlockLearning();
    expect(chat.queryByRole('button', { name: /已对齐 1 处资料/ })).toBeNull();
    fireEvent.click(chat.getByRole('button', { name: '资料与笔记' }));
    expect(await screen.findByRole('heading', { name: '资料源' })).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: '打开学习路径' }));
    const path = () => within(screen.getByRole('region', { name: '学习路径画布' }));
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
    expect(post).toHaveBeenCalledWith(`/ai/projects/${projectId}/block-conversations/`, expect.objectContaining({
      learning_activity: expect.objectContaining({ block_id: 10, stage_id: firstStage.id }),
    }));
    fireEvent.click(screen.getByRole('button', { name: '打开学习路径' }));
    expect(path().getByText('当前学习中 · Step 0/2')).toBeTruthy();
    const bindFromPath = await path().findByRole('button', { name: /本块暂未绑定专属资料/ });
    fireEvent.click(bindFromPath);
    expect(await screen.findByRole('heading', { name: '资料源' })).toBeTruthy();
    expect(screen.queryByRole('region', { name: '学习路径画布' })).toBeNull();
    expect(chat.queryByRole('button', { name: /绑定资料/ })).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: '打开学习路径' }));
    fireEvent.click(path().getByRole('button', { name: '查看知识图谱' }));
    expect(await findGraph()).toBeTruthy();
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

  it('兴趣了解首课直接继续探索，兼容旧首课缓存且不发送快检信号', async () => {
    const post = await launchStreamingBuild({ status: 'STREAMING' });
    fireEvent.click(await screen.findByRole('button', { name: /(?=.*现金流折现)(?=.*进入学习)/ }));
    const chat = within(await screen.findByRole('region', { name: '项目对话' }));
    const stream = within(await chat.findByRole('region', { name: '本块学习流' }));
    const advance = await stream.findByRole('button', { name: /继续探索/ });
    expect(stream.queryByText(entryCheck.question)).toBeNull();
    expect(stream.queryByRole('button', { name: /换算到同一时点/ })).toBeNull();
    fireEvent.click(advance);
    expect(await stream.findByRole('heading', { name: '再投资收益率' })).toBeTruthy();
    expect(post).toHaveBeenCalledWith(atomStageSignalPath(1000), expect.objectContaining({ action: 'explore' }));
    expect(post.mock.calls.some(([path]) => path.endsWith('/learner-signal/'))).toBe(false);
  });

  it('B01 就绪后手动进入，学习时上报校准信号并接收图谱进度', async () => {
    const streaming: StreamingScenario = { status: 'STREAMING', intent: 'hands_on' };
    const post = await launchStreamingBuild(streaming);
    expect(await screen.findByRole('button', { name: '生成中 1/2' })).toBeTruthy();
    expect(post.mock.calls.some(([path]) => path.endsWith('/block-conversations/'))).toBe(false);
    fireEvent.click(screen.getByRole('button', { name: /(?=.*现金流折现)(?=.*进入学习)/ }));

    const chat = within(await screen.findByRole('region', { name: '项目对话' }, { timeout: 4_500 }));
    expect(chat.getByRole('heading', { name: 'B01 · 现金流折现' })).toBeTruthy();
    expect(post).toHaveBeenCalledWith(`/ai/projects/${projectId}/block-conversations/`, expect.objectContaining({
      learning_activity: expect.objectContaining({ block_id: 10, stage_id: firstStage.id, version_id: 4 }),
    }));
    expect(chat.queryByRole('button', { name: '生成中 1/2' })).toBeNull();
    fireEvent.click(chat.getByRole('button', { name: '资料与笔记' }));
    fireEvent.click(screen.getByRole('button', { name: '打开学习路径' }));
    const growth = await screen.findByRole('button', { name: '生成中 1/2' });
    fireEvent.click(growth);
    const radar = within(await screen.findByRole('list', { name: '图谱生成进度' }));
    expect(radar.getByText('已就绪')).toBeTruthy();
    expect(radar.getByText('生成中…')).toBeTruthy();
    fireEvent.click(growth);

    const signalUrl = `/knowledge-builder/${buildId}/learner-signal/`;
    const stream = within(await chat.findByRole('region', { name: '本块学习流' }));
    const extraStep: TreeAtomPoint = { ...makeAtom(discountBlock), id: 1002, code: 'B01A3', name: '折现率估算' };
    void extraStep;
    fireEvent.click(await stream.findByRole('button', { name: /换算到同一时点/ }));
    expect(await stream.findByText(/答对了/)).toBeTruthy();
    expect(post).toHaveBeenCalledWith(signalUrl, {
      block_code: 'B01', event: 'quick_check_first_try_pass',
      detail: { source: 'quick_check', atom_code: 'B01A1', step_index: 1, lesson_version: 1 },
    });
    fireEvent.click(stream.getByRole('button', { name: '有点晕，换种大白话讲' }));
    expect(post).toHaveBeenCalledWith(signalUrl, {
      block_code: 'B01', event: 'need_intuition', detail: { atom_code: 'B01A1', step_index: 1 },
    });
    fireEvent.click(stream.getByRole('button', { name: '进入下一幕 →' }));
    expect(await stream.findByRole('heading', { name: '再投资收益率' })).toBeTruthy();
    streaming.status = 'COMPLETED';
    await waitFor(() => expect(growth.isConnected).toBe(false), { timeout: 3_500 });
  }, 10_000);

  it('立即进入 B01 后，快检答错只上报该次误解', async () => {
    const post = await launchStreamingBuild({ status: 'STREAMING', intent: 'deep_exam' });
    fireEvent.click(await screen.findByRole('button', { name: /(?=.*现金流折现)(?=.*进入学习)/ }));
    const chat = within(await screen.findByRole('region', { name: '项目对话' }));
    const stream = within(await chat.findByRole('region', { name: '本块学习流' }));
    fireEvent.click(await stream.findByRole('button', { name: /直接相加/ }));
    expect(await stream.findByText(entryCheck.explanation, { exact: false })).toBeTruthy();
    const correctOption = stream.getByRole<HTMLButtonElement>('button', { name: /换算到同一时点/ });
    fireEvent.click(correctOption);
    expect(await stream.findByText('答对了')).toBeTruthy();
    const signalUrl = `/knowledge-builder/${buildId}/learner-signal/`;
    expect(post.mock.calls.filter(([path]) => path === signalUrl)).toEqual([[signalUrl, {
      block_code: 'B01', event: 'misconception',
      detail: { source: 'quick_check', atom_code: 'B01A1', step_index: 1, lesson_version: 1, tag: '直接相加' },
    }]]);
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
    await screen.findByRole('button', { name: /返回知识图谱/ });
  });

  it('重新打开项目时复用已绑定且尚未发消息的知识块会话', async () => {
    const post = renderWorkbench({ saved: true });
    const graph = await findGraph();
    const sidebar = within(screen.getByTestId('project-sidebar'));
    await sidebar.findByRole('button', { name: '知识图谱' });
    expect(sidebar.queryByText(savedSession.title)).toBeNull();
    fireEvent.click(within(graph).getByRole('button', { name: /债券久期.*继续学习/ }));
    await screen.findByRole('button', { name: /返回知识图谱/ });
    expect(post.mock.calls.filter(([url]) => url === `/ai/projects/${projectId}/block-conversations/`)).toHaveLength(0);
  });
});
