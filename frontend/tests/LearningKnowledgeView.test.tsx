import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { LearningKnowledgeView } from '@/components/LearningKnowledgeView';
import { ProjectKnowledgeGraph } from '@/components/ProjectKnowledgeGraph';
import { setLocale } from '@/i18n';
import api from '@/lib/api';
import { getKnowledgeBuildDetail } from '@/lib/knowledgeBuilderApi';
import { learningKey, type ProjectLearning } from '@/lib/projectLearning';
import type { KnowledgeTreeBuildDetail, LearningBlock } from '@/types/knowledgeBuilder';

vi.mock('@/store/useAuthStore', () => ({
  useAuthStore: (select: (state: { user: { id: number } }) => unknown) => select({ user: { id: 7 } }),
}));
vi.mock('@/pages/xiaoyu/xiaoYuChatContext', () => ({
  useXiaoYuChat: () => ({ chat: { projectId: 21, conversationId: 'conversation' } }),
}));
vi.mock('@/lib/api', () => ({ default: { get: vi.fn(), post: vi.fn() } }));
vi.mock('@/lib/knowledgeBuilderApi', async importOriginal => ({
  ...await importOriginal<typeof import('@/lib/knowledgeBuilderApi')>(),
  getKnowledgeBuildDetail: vi.fn(),
}));
vi.mock('@/components/BlockStudyDialog', () => ({
  BlockStudyDialog: ({ tree, block, project, inProjectWorkspace, onClose }: {
    tree: KnowledgeTreeBuildDetail; block: LearningBlock; project: ProjectLearning; inProjectWorkspace: boolean; onClose: () => void;
  }) => <div role="dialog" aria-label="项目资源与任务" data-build={tree.id} data-block={block.id}
    data-project={project.project_id} data-in-workspace={inProjectWorkspace}>
    <button type="button" onClick={onClose}>关闭资源</button>
  </div>,
}));

const buildId = 'build-finance';
function learningBlock(id: number, title: string): LearningBlock {
  return { id, code: `B${id}`, short_title: title, narrative_summary: '', core_question: '', structure_type: '',
    intra_lines: [], layer: 1, contraction_group: '', is_entry_block: true, node_shape: {}, order: id, steps: [] };
}
const tree: KnowledgeTreeBuildDetail = {
  id: buildId, subject: '金融基础', status: 'COMPLETED', can_resume: false, current_stage: 'done',
  archetype: 'institution_mechanism_theory', dispatch_profile: {}, requirements: {}, build_track: 'ungrounded',
  grounding_mode: 'ungrounded', project_id: null, parent_build_id: null, source_ids: [], version: 1,
  stats: {}, error_message: '', created_at: '', updated_at: '', completed_at: '',
  modules: [], atoms: [], atom_edges: [], block_edges: [], interfaces: [],
  blocks: [learningBlock(10, '现金流折现'), learningBlock(20, '债券久期')],
};
const project: ProjectLearning = {
  project_id: 21, revision: 6, name: '金融基础项目', instructions: '', planning_enabled: true, status: 'active',
  conversation_id: 'conversation', server_time: '', reminders_enabled: false, feedback: '', next_action: '',
  current_stage: 'discount', followup_at: null, followup_text: '', resume_at: null, events: [], resources: [],
  pending_plan: {},
  plan: { stages: [{ id: 'discount', title: '折现阶段', outcome: '', task: '',
    knowledge_nodes: ['kb_10'], prerequisites: [], sources: [] }] },
  knowledge: { title: '金融来源', version_id: 11, revision: 1, algorithm: 'sample',
    builder: { build_id: buildId }, path: { version_id: 11, targets: ['kb_10'], depth: 'transfer' },
    nodes: [{ id: 'kb_10', title: '折现原理', outcome: '能够计算现值', builder_block_ids: [10],
      learning_status: 'supported', prerequisites: [], citation: { resource_id: 1, revision: 1, quote: '', url: '',
        title: '金融讲义', read_at: '' } }], recommendations: [] },
};

function renderView(learning = project) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const onProposal = vi.fn();
  const onLocateStage = vi.fn();
  render(<QueryClientProvider client={client}><MemoryRouter initialEntries={['/xiaoyu?project=21&conversation=conversation']}>
    <LearningKnowledgeView project={learning} selected="kb_10" tasks={[]} tasksLoading={false}
      onSelect={vi.fn()} onStudy={vi.fn()} onTask={vi.fn()} onBack={vi.fn()}
      onProposal={onProposal} onLocateStage={onLocateStage} />
  </MemoryRouter></QueryClientProvider>);
  return { client, onProposal, onLocateStage };
}

async function openGraph() {
  fireEvent.click(screen.getByRole('button', { name: '结构图谱' }));
  return screen.findByRole('region', { name: '知识结构画布' });
}

beforeEach(() => {
  setLocale('zh-CN');
  vi.mocked(getKnowledgeBuildDetail).mockResolvedValue(tree);
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} });
  vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(760);
  vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockReturnValue(460);
});
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe('项目知识关系', () => {
  it('保留未绑定图谱的项目节点详情', () => {
    const knowledge = { ...project.knowledge!, builder: undefined };
    renderView({ ...project, knowledge });
    expect(screen.getByRole('heading', { name: '折现原理' })).toBeTruthy();
    expect(screen.queryByRole('button', { name: '结构图谱' })).toBeNull();
    expect(getKnowledgeBuildDetail).not.toHaveBeenCalled();
  });

  it('按需载入图谱并标出已掌握的项目路径块，支持定位阶段和打开项目资源', async () => {
    const { onLocateStage } = renderView();
    expect(getKnowledgeBuildDetail).not.toHaveBeenCalled();
    const graph = await openGraph();
    expect(getKnowledgeBuildDetail).toHaveBeenCalledWith(buildId, expect.any(AbortSignal));
    const pathCard = within(graph).getByRole('button', { name: /现金流折现.*已掌握.*当前项目路径/ });
    expect(pathCard.closest('article')?.getAttribute('data-in-project-path')).toBe('true');
    const otherCard = within(graph).getByRole('button', { name: /债券久期.*可学/ });
    expect(otherCard.closest('article')?.hasAttribute('data-in-project-path')).toBe(false);
    fireEvent.click(pathCard);
    fireEvent.click(within(screen.getByRole('dialog', { name: '现金流折现' })).getByRole('button', { name: '查看对应阶段' }));
    expect(onLocateStage).toHaveBeenCalledWith('discount');
    fireEvent.click(otherCard);
    const preview = screen.getByRole('dialog', { name: '债券久期' });
    expect(within(preview).queryByRole('button', { name: '查看对应阶段' })).toBeNull();
    expect(within(preview).queryByRole('button', { name: '微课件' })).toBeNull();
    fireEvent.click(within(preview).getByRole('button', { name: '资源与任务' }));
    const dialog = screen.getByRole('dialog', { name: '项目资源与任务' });
    expect(dialog.getAttribute('data-build')).toBe(buildId);
    expect(dialog.getAttribute('data-block')).toBe('20');
    expect(dialog.getAttribute('data-project')).toBe('21');
    expect(dialog.getAttribute('data-in-workspace')).toBe('true');
    fireEvent.click(within(dialog).getByRole('button', { name: '关闭资源' }));
    fireEvent.click(screen.getByRole('button', { name: '节点详情' }));
    expect(screen.getByRole('heading', { name: '折现原理' })).toBeTruthy();
  });

  it('在工作台图谱中展开搜索，按知识点定位并进入学习', async () => {
    const atom = {
      id: 1, module: 0, code: 'A01', name: '久期缺口', goal_statement: '', parent_path: '', goal_type: '',
      granularity_minutes: 3, cognitive_level: '', key_elements: [], prerequisites_hint: [],
      common_misconceptions: [], branch_condition: '', order: 1, kind: '', overview_role: 'concrete' as const,
      point_question: '', parent_question: '', covered_concepts: [], source_support_count: 0,
      core_level: '', coverage_tier: '',
    };
    vi.mocked(getKnowledgeBuildDetail).mockResolvedValue({
      ...tree, atoms: [atom], blocks: [tree.blocks[0], { ...tree.blocks[1], steps: [{
        id: 30, step_index: 1, step_title: '久期应用', step_role: '', branch_condition: '', intra_lines: [],
        step_atoms: [{ atom: atom.id, membership_type: 'core', position: 1 }],
      }] }],
    });
    const onOpenBlockChat = vi.fn();
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(<QueryClientProvider client={client}>
      <ProjectKnowledgeGraph project={project} buildId={buildId} mode="workbench" onProposal={vi.fn()}
        onOpenBlockChat={onOpenBlockChat} />
    </QueryClientProvider>);
    expect(screen.getByRole('heading', { name: project.name })).toBeTruthy();
    const graph = await screen.findByRole('region', { name: '知识结构画布' });
    graph.scrollTo = vi.fn();
    expect(screen.queryByRole('textbox', { name: '查找知识块或知识点' })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: '查找知识块或知识点' }));
    fireEvent.change(screen.getByRole('textbox', { name: '查找知识块或知识点' }), { target: { value: atom.name } });
    fireEvent.click(screen.getByRole('button', { name: /债券久期.*通用模块/ }));
    expect(screen.queryByRole('textbox', { name: '查找知识块或知识点' })).toBeNull();
    expect(screen.queryByRole('dialog', { name: '债券久期' })).toBeNull();
    expect(graph.scrollTo).toHaveBeenCalledOnce();
    fireEvent.click(within(graph).getByRole('button', { name: /债券久期.*进入学习/ }));
    expect(onOpenBlockChat).toHaveBeenCalledWith(tree.blocks[1].id, expect.objectContaining({ shortTitle: '债券久期' }));
  });

  it('用服务端阶段状态提示前置进度，保留直接进入带学及复习状态', async () => {
    const previewTree = { ...tree, requirements: { stage_preview: 'finance_431_stage_preview' },
      blocks: [tree.blocks[0], { ...tree.blocks[1], layer: 2 }], block_edges: [{
        id: 1, from_block: 10, to_block: 20, edge_kind: 'unidirectional' as const, is_retained: true,
        directness_score: 1, hard_constraint_count: 0, hard_net: 0, similarity: 0, exclusion_reason: '', rationale: '',
      }],
    };
    vi.mocked(getKnowledgeBuildDetail).mockResolvedValue(previewTree);
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const onOpenBlockChat = vi.fn();
    const graph = (stageProgress?: ProjectLearning['stage_progress']) => <QueryClientProvider client={client}>
      <ProjectKnowledgeGraph project={{ ...project, knowledge: undefined, stage_progress: stageProgress }} buildId={buildId}
        mode="workbench" onProposal={vi.fn()} onOpenBlockChat={onOpenBlockChat} />
    </QueryClientProvider>;
    const view = render(graph());
    const suggested = await screen.findByRole<HTMLButtonElement>('button', { name: /债券久期.*前置未完成.*建议先学：现金流折现/ });
    fireEvent.click(suggested);
    expect(onOpenBlockChat).toHaveBeenCalledWith(20, expect.objectContaining({ id: 20 }));
    onOpenBlockChat.mockClear();
    view.rerender(graph({ 10: { status: 'partial' } }));
    expect(screen.getByRole('button', { name: /债券久期.*前置未完成/ })).toBeTruthy();

    view.rerender(graph({ 10: { status: 'initial' } }));
    expect(screen.getByRole('button', { name: /现金流折现.*初通完成/ })).toBeTruthy();
    const unlocked = screen.getByRole<HTMLButtonElement>('button', { name: /债券久期.*可学/ });
    expect(unlocked.disabled).toBe(false);
    fireEvent.click(unlocked);
    expect(onOpenBlockChat).toHaveBeenCalledWith(20, expect.objectContaining({ id: 20 }));

    view.rerender(graph({ 10: { status: 'due', review_atom_id: 101 } }));
    expect(screen.getByRole('button', { name: /现金流折现.*待复习/ })).toBeTruthy();
    view.rerender(graph({ 10: { status: 'mastered' } }));
    expect(screen.getByRole('button', { name: /现金流折现.*长期掌握/ })).toBeTruthy();
  });

  it('用当前项目和原学习深度生成待确认方案', async () => {
    const pendingPlan = { ...project, revision: 7, pending_plan: { reason: '根据新目标调整范围' } };
    vi.mocked(api.post).mockResolvedValue({ data: pendingPlan });
    const { client, onProposal } = renderView();
    const graph = await openGraph();
    const confirm = screen.getByRole<HTMLButtonElement>('button', { name: '查看并确认学习路径' });
    expect(confirm.disabled).toBe(true);
    const card = within(graph).getByRole('button', { name: /债券久期.*可学/ }).closest('article')!;
    fireEvent.click(within(card).getByRole('button', { name: '加入计划' }));
    expect(confirm.disabled).toBe(false);
    fireEvent.click(confirm);
    await waitFor(() => expect(onProposal).toHaveBeenCalledOnce());
    expect(api.post).toHaveBeenCalledWith('/ai/projects/21/learning/knowledge/', {
      action: 'from_build', build_id: buildId, block_ids: [10, 20], revision: 6, depth: 'transfer',
    });
    expect(client.getQueryData(learningKey(7, 21, 'zh-CN'))).toEqual(pendingPlan);
  });

  it('保留提交失败时选中的目标并提示错误', async () => {
    vi.mocked(api.post).mockRejectedValue(new Error('学习安排已更新，请重试。'));
    const { onProposal } = renderView();
    const graph = await openGraph();
    const card = within(graph).getByRole('button', { name: /债券久期.*可学/ }).closest('article')!;
    fireEvent.click(within(card).getByRole('button', { name: '加入计划' }));
    fireEvent.click(screen.getByRole('button', { name: '查看并确认学习路径' }));
    expect((await screen.findByRole('alert')).textContent).toBe('学习安排已更新，请重试。');
    expect(within(card).getByRole('button', { name: '移出计划' })).toBeTruthy();
    expect(onProposal).not.toHaveBeenCalled();
  });
});
