import { useState } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { LearningPathCanvas } from '@/components/LearningPathCanvas';
import type { LearningWorkspace } from '@/components/LearningWorkspace';
import { WorkbenchSidebarContext, type WorkbenchSidebarView } from '@/components/WorkspaceContext';
import { WorkbenchCitationContext } from '@/components/workbench/workbenchCitations';
import { setLocale } from '@/i18n';
import api from '@/lib/api';
import { getBlockResources, getKnowledgeBuildDetail } from '@/lib/knowledgeBuilderApi';
import type { LearningBuilderAtom, LearningKnowledgeNode, LearningStage, LearningTask, ProjectLearning } from '@/lib/projectLearning';
import type { KnowledgeTreeBuildDetail, LearningBlock, SourceAlignmentItem } from '@/types/knowledgeBuilder';
import type { ProjectSourceSummary, SourceAnchor } from '@/types/workbench';

const { showBlockStudy } = vi.hoisted(() => ({ showBlockStudy: vi.fn() }));
vi.mock('@/components/BlockStudyDialog', () => ({
  BlockStudyDialog: (props: unknown) => {
    showBlockStudy(props);
    return <section aria-label="原生微课件" />;
  },
}));
vi.mock('@/components/LearningKnowledgeView', () => ({
  LearningKnowledgeView: ({ onLocateStage }: { onLocateStage: (stage: string) => void }) =>
    <button type="button" onClick={() => onLocateStage('later')}>定位第二阶段</button>,
}));
vi.mock('@/lib/knowledgeBuilderApi', async importOriginal => ({
  ...await importOriginal<typeof import('@/lib/knowledgeBuilderApi')>(),
  getKnowledgeBuildDetail: vi.fn(),
  getBlockResources: vi.fn(),
}));

setLocale('zh-CN');

const stage: LearningStage = {
  id: 'phase', title: '理解利率', outcome: '阶段摘要', task: '阶段练习', prerequisites: [], sources: [], knowledge_nodes: ['kb_11'],
};
const compound: LearningBuilderAtom = {
  id: 5, step: '理解复利', step_index: 2, step_title: '理解复利', step_id: 7, block_id: 11,
  title: '复利计算', membership: 'extension', difficulty_tier: 'L3', outcome: '能够计算三期终值',
};
const interest: LearningBuilderAtom = {
  id: 3, step: '认识利息', step_index: 1, step_title: '认识利息', step_id: 6, block_id: 11,
  title: '利息定义', membership: 'core', difficulty_tier: 'L1', outcome: '能够区分本金与利息',
};
const node: LearningKnowledgeNode = {
  id: 'kb_11', title: '利率节点', outcome: stage.outcome, prerequisites: [],
  citation: { resource_id: 1, revision: 1, quote: '', url: '', title: '', read_at: '' },
  builder_block_ids: [11], builder_atoms: [compound, interest], core_question: '为什么会产生利息？',
};
const project: ProjectLearning = {
  project_id: 91, revision: 2, conversation_id: 'chat', name: '金融数学', instructions: '', status: 'active',
  planning_enabled: true, reminders_enabled: false, server_time: '2026-12-04T09:00:00Z',
  plan: { stages: [stage] }, resources: [], current_stage: stage.id, pending_plan: {},
  feedback: '', next_action: '', followup_at: null, followup_text: '', resume_at: null, events: [],
  knowledge: { version_id: 4, builder: { build_id: 'interest-tree' }, algorithm: '', path: null, nodes: [node], recommendations: [] },
};
const blockForCompound = { id: 11, short_title: '利率', steps: [{
  id: 7, step_index: 2, step_title: '理解复利', step_atoms: [{ atom: 5, membership_type: 'extension' }],
}] };
const tree = { id: 'interest-tree', atoms: [], blocks: [blockForCompound] } as unknown as KnowledgeTreeBuildDetail;
const alignedAnchor = { source_id: 'finance-textbook', source_title: '金融数学教材', chunk_id: 41, locator: '第 12 页' };
const generatedResource = {
  id: 'graph-resource', title: '知识图谱快照', source_kind: 'generated_graph',
  url: '/xiaoyu/knowledge-builder/interest-tree?snapshot=version', excerpt: '图谱快照摘要', read_at: '2026-12-04T09:00:00Z',
};

type CanvasOptions = {
  onSelect?: (anchor: SourceAnchor) => void;
  projectSources?: readonly ProjectSourceSummary[];
  onOpenSidebar?: (view: WorkbenchSidebarView) => void;
  onOpenBlock?: (blockId: number) => void;
  onOpenKnowledgeGraph?: (buildId: string) => void;
};

function renderCanvas(overrides: Partial<LearningWorkspace> = {}, options: CanvasOptions = {}) {
  const ask = vi.fn();
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } });
  const { onSelect, projectSources, onOpenSidebar = vi.fn(), onOpenBlock, onOpenKnowledgeGraph } = options;
  function Canvas() {
    const [view, setView] = useState<LearningWorkspace['view']>(overrides.view ?? { kind: 'path' });
    const workspace = {
      project, ask, nextStage: stage, completedStages: new Set(), tasks: [],
      sidebar: { visible: true }, query: {}, taskQuery: {}, refresh: vi.fn(), ...overrides, view,
      show: (kind: 'path' | 'proposal' | 'knowledge' | 'report') => setView({ kind }),
      locateStage: (id: string) => setView({ kind: 'path', stage: { id } }),
    } as unknown as LearningWorkspace;
    return <LearningPathCanvas conversationId="chat" messages={[]} workspace={workspace}
      onOpenBlock={onOpenBlock} onOpenKnowledgeGraph={onOpenKnowledgeGraph} />;
  }
  return {
    ask,
    ...render(<QueryClientProvider client={client}><MemoryRouter>
      <WorkbenchSidebarContext.Provider value={{ host: null, view: null, toolboxOpenRequest: 0, open: onOpenSidebar, close: vi.fn() }}>
        {onSelect ? <WorkbenchCitationContext.Provider value={{ conversationId: 'chat', onSelect, projectSources }}>
          <Canvas />
        </WorkbenchCitationContext.Provider> : <Canvas />}
      </WorkbenchSidebarContext.Provider>
    </MemoryRouter></QueryClientProvider>),
  };
}

const atomRow = (title: string) => within(screen.getByText(title).closest('li')!);

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  vi.restoreAllMocks();
});

describe('LearningPathCanvas', () => {
  it('按服务端建议关联原题复测，不从同阶段任取一道题', () => {
    const { ask } = renderCanvas({ project: { ...project, teaching_guidance: {
      status: 'recheck', task_id: null, basis_task_id: 'original', stage_id: stage.id, review_stage_ids: [],
      next_action: '', reason: '', feedback: '', stalled: false,
    } } });
    fireEvent.click(screen.getByRole('button', { name: '换题独立复测' }));
    expect(ask).toHaveBeenCalledWith(expect.any(String), { stage_id: stage.id, task_id: 'original' });
  });

  it('历史错题可以复盘，但不重开已复查阶段的补练', () => {
    const task = { id: 'old', stage_id: stage.id, status: 'completed', title: '旧练习', instructions: '练习',
      summary: { total_score: 0, max_score: 10 }, payload: { questions: [] } } as unknown as LearningTask;
    renderCanvas({ tasks: [task], completedStages: new Set([stage.id]), nextStage: undefined,
      view: { kind: 'task', id: task.id, back: { kind: 'path' } } });
    expect(screen.getByRole('button', { name: '让小宇复盘' })).toBeTruthy();
    expect(screen.queryByText('复盘错因并换题再测')).toBeNull();
  });

  it('按步骤序号展示核心问题、难度和成员类型，并把选中原子点的上下文发给小宇', () => {
    const { ask } = renderCanvas();
    expect(screen.getByText(node.core_question!)).toBeTruthy();
    expect(screen.getAllByRole('heading', { name: /^STEP / }).map(heading => heading.textContent)).toEqual([
      'STEP 1 · 认识利息', 'STEP 2 · 理解复利',
    ]);
    expect(atomRow(interest.title).getByText('🟢 L1')).toBeTruthy();
    expect(atomRow(interest.title).getByText('核心')).toBeTruthy();
    expect(atomRow(compound.title).getByText('🔴 L3')).toBeTruthy();
    expect(atomRow(compound.title).getByText('拓展')).toBeTruthy();
    expect(getKnowledgeBuildDetail).not.toHaveBeenCalled();

    fireEvent.click(atomRow(compound.title).getByRole('button', { name: '小宇带练' }));
    expect(ask).toHaveBeenCalledWith(expect.stringContaining(
      '【阶段】理解利率\n【步骤】STEP 2 · 理解复利\n【知识点】复利计算\n【掌握目标】能够计算三期终值',
    ), { stage_id: 'phase', node_id: 'kb_11', version_id: 4 });
  });

  it('暂时隐藏计划阶段的微课件入口，不加载课件依赖的构建详情', () => {
    renderCanvas();
    expect(atomRow(compound.title).queryByRole('button', { name: '微课件' })).toBeNull();
    expect(atomRow(compound.title).getByRole('button', { name: '小宇带练' })).toBeTruthy();
    expect(getKnowledgeBuildDetail).not.toHaveBeenCalled();
    expect(showBlockStudy).not.toHaveBeenCalled();
  });

  it('旧快照多个块有同名步骤时，按 Atom 找到正确的块与难度', async () => {
    const otherBlock = { ...blockForCompound, id: 12, short_title: '复利应用', steps: [{
      ...blockForCompound.steps[0], id: 9, step_atoms: [{ atom: 6, membership_type: 'core' }],
    }] };
    const legacyAtom = { id: 5, step: compound.step, title: compound.title, membership: compound.membership, outcome: compound.outcome };
    const legacyProject = { ...project, knowledge: { ...project.knowledge!, nodes: [{
      ...node, builder_block_ids: [11, 12], builder_atoms: [legacyAtom, {
        ...legacyAtom, id: 6, title: '利息再投资', membership: 'core' as const,
      }],
    }] } };
    vi.mocked(getKnowledgeBuildDetail).mockResolvedValue({ ...tree, blocks: [otherBlock, blockForCompound],
      atoms: [{ id: 5, difficulty_tier: 'L3' }, { id: 6, difficulty_tier: 'L2' }] } as unknown as KnowledgeTreeBuildDetail);
    renderCanvas({ project: legacyProject });
    const secondBlock = (await screen.findByRole('heading', { name: '复利应用' })).parentElement!;
    expect(within(secondBlock).getByText('🟡 L2')).toBeTruthy();
    expect(within(secondBlock).getByText('利息再投资')).toBeTruthy();
    expect(within(secondBlock).queryByRole('button', { name: '微课件' })).toBeNull();
  });

  it('读取待确认计划版本，并保留新阶段的教材切片和带练上下文', async () => {
    const pendingStage = { ...stage, id: 'proposed-phase', title: '新阶段' };
    const pendingNode = { ...node, core_question: '怎样区分名义利率与实际利率？', project_source_anchors: [alignedAnchor] };
    const onSelect = vi.fn();
    const get = vi.spyOn(api, 'get').mockResolvedValue({ data: {
      version_id: 9, nodes: [pendingNode], builder: project.knowledge!.builder,
    } });
    const pendingProject: ProjectLearning = { ...project, pending_plan: { plan: {
      goal: '新路径', stages: [pendingStage], deadline: null, weekly_minutes: 0,
      knowledge_path: { version_id: 9, targets: [node.id], depth: 'apply' },
    } } };
    const { ask } = renderCanvas({ project: pendingProject, view: { kind: 'proposal' } }, { onSelect });
    expect(await screen.findByText(pendingNode.core_question)).toBeTruthy();
    expect(get).toHaveBeenCalledWith('/ai/projects/91/learning/knowledge/', expect.objectContaining({ params: { version_id: 9 } }));
    expect(screen.queryByText(node.core_question!)).toBeNull();
    expect(screen.getByRole('button', { name: '采用调整' })).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: /金融数学教材.*第 12 页/ }));
    expect(onSelect).toHaveBeenCalledWith({ sourceId: 'finance-textbook', chunkId: 41 });

    expect(atomRow(compound.title).queryByRole('button', { name: '微课件' })).toBeNull();
    fireEvent.click(atomRow(compound.title).getByRole('button', { name: '小宇带练' }));
    expect(ask).toHaveBeenCalledWith(expect.stringContaining(pendingStage.title), {
      stage_id: pendingStage.id, node_id: pendingNode.id, version_id: 9,
    });
    expect(showBlockStudy).not.toHaveBeenCalled();
  });

  it('每个阶段合并重复引文并保留同一资料中的不同切片及图谱材料', () => {
    const onSelect = vi.fn();
    const laterAnchor = { ...alignedAnchor, chunk_id: 44, locator: '第 16 页' };
    const secondNode = { ...node, id: 'kb_12', title: '实际利率', builder_block_ids: [12],
      builder_atoms: [{ ...interest, id: 6, block_id: 12, step_id: 9 }], project_source_anchors: [alignedAnchor, laterAnchor] };
    const sourceStage = { ...stage, knowledge_nodes: [node.id, secondNode.id], sources: [generatedResource.id] };
    const sourceProject = { ...project,
      plan: { stages: [sourceStage] }, resources: [generatedResource],
      knowledge: { ...project.knowledge!, nodes: [{ ...node, project_source_anchors: [alignedAnchor] }, secondNode] },
    };
    renderCanvas({ project: sourceProject }, { onSelect });

    const materials = within(screen.getByRole('heading', { name: '课程与资料' }).closest('section')!);
    const anchors = within(materials.getByRole('list', { name: '已对齐的教材切片' }));
    expect(anchors.getAllByRole('button')).toHaveLength(2);
    expect(materials.getAllByText(generatedResource.title)).toHaveLength(1);
    fireEvent.click(anchors.getByRole('button', { name: /金融数学教材.*第 16 页/ }));
    expect(onSelect).toHaveBeenCalledExactlyOnceWith({ sourceId: 'finance-textbook', chunkId: 44 });
  });

  it('无资料源面板的项目仍显示原有材料', () => {
    const sourceProject = { ...project,
      plan: { stages: [{ ...stage, sources: [generatedResource.id] }] }, resources: [generatedResource],
      knowledge: { ...project.knowledge!, nodes: [{ ...node, project_source_anchors: [alignedAnchor] }] },
    };
    renderCanvas({ project: sourceProject });
    const materials = within(screen.getByRole('heading', { name: '课程与资料' }).closest('section')!);
    expect(materials.getByText(generatedResource.title)).toBeTruthy();
    expect(materials.queryByRole('list', { name: '已对齐的教材切片' })).toBeNull();
  });

  it('从知识关系定位时展开正确的阶段卡片', () => {
    const later = { ...stage, id: 'later', title: '后来阶段' };
    const scrollIntoView = vi.fn();
    Object.defineProperty(HTMLElement.prototype, 'scrollIntoView', { configurable: true, value: scrollIntoView });
    try {
      renderCanvas({ project: { ...project, plan: { stages: [stage, later] } } });
      expect(screen.getByText(later.title).closest('details')?.open).toBe(false);
      fireEvent.click(screen.getByRole('button', { name: '知识关系' }));
      fireEvent.click(screen.getByRole('button', { name: '定位第二阶段' }));
      expect(screen.getByText(later.title).closest('details')?.open).toBe(true);
      expect(scrollIntoView).toHaveBeenCalledWith({ block: 'nearest' });
    } finally {
      Reflect.deleteProperty(HTMLElement.prototype, 'scrollIntoView');
    }
  });

  it('普通项目仍展示原有阶段目标和练习', () => {
    renderCanvas({ project: { ...project, knowledge: undefined } });
    expect(screen.getByText(stage.outcome)).toBeTruthy();
    expect(screen.getByText(stage.task)).toBeTruthy();
    expect(screen.queryByRole('button', { name: '小宇带练' })).toBeNull();
  });

  describe('知识块项目目录', () => {
    const currentBlock: LearningBlock = {
      id: 11, code: 'B02', short_title: '理解复利', core_question: '复利如何增长？', narrative_summary: '',
      structure_type: '', intra_lines: [], layer: 1, order: 2, contraction_group: '', is_entry_block: false, node_shape: {},
      steps: [interest, compound].map(atom => ({
        id: atom.step_id!, step_index: atom.step_index!, step_title: atom.step_title!,
        step_role: '', branch_condition: '', intra_lines: [],
        step_atoms: [{ atom: atom.id, membership_type: atom.membership, position: 1 }],
      })),
    };
    const firstBlock = { ...currentBlock, id: 12, code: 'B01', short_title: '认识单利', layer: 0, order: 1 };
    const lastBlock = { ...currentBlock, id: 13, code: 'B03', short_title: '实际利率', order: 3 };
    const blockTree = { ...tree, modules: [], block_edges: [], interfaces: [], blocks: [lastBlock, currentBlock, firstBlock] };
    const view = { kind: 'block', block: { buildId: blockTree.id, blockId: currentBlock.id } } as const;

    it('按图谱顺序展示整个项目的知识块和进度，并支持切换知识块与返回图谱', async () => {
      const onOpenBlock = vi.fn();
      const onOpenKnowledgeGraph = vi.fn();
      const onSelect = vi.fn();
      const alignment = {
        id: 1, project_source_id: alignedAnchor.source_id, source_chunk_id: alignedAnchor.chunk_id,
        source_title: alignedAnchor.source_title, locator: alignedAnchor.locator, full_excerpt: '复利按每期余额计息',
      } as SourceAlignmentItem;
      const source = { id: alignedAnchor.source_id } as ProjectSourceSummary;
      vi.mocked(getKnowledgeBuildDetail).mockResolvedValue(blockTree);
      vi.mocked(getBlockResources).mockResolvedValue({ resources: [], web_candidates: [], internal_candidates: [], source_alignments: [alignment] });
      const projectWithProgress = { ...project, knowledge: { ...project.knowledge!, nodes: [
        { ...node, learning_status: 'review' as const },
        { ...node, id: 'kb_12', builder_block_ids: [firstBlock.id], learning_status: 'supported' as const },
      ] } };
      renderCanvas({ project: projectWithProgress, view }, { onOpenBlock, onOpenKnowledgeGraph, onSelect, projectSources: [source] });

      const progressLabel = '项目全局学习路径 (1/3 块)';
      expect(await screen.findByRole('heading', { name: progressLabel })).toBeTruthy();
      const progressBar = screen.getByRole<HTMLProgressElement>('progressbar');
      expect([progressBar.value, progressBar.max]).toEqual([1, 3]);
      const current = screen.getByText('当前学习中 · Step 1/2').closest('[aria-current="step"]');
      expect(current?.textContent).toContain('B02 · 理解复利');
      const before = screen.getByRole('button', { name: /B01 · 认识单利.*已完成/ });
      const after = screen.getByRole('button', { name: /B03 · 实际利率.*待学 · 2 步/ });
      expect(before.compareDocumentPosition(current!)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
      expect(current!.compareDocumentPosition(after)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
      expect(screen.queryByRole('heading', { name: /^STEP / })).toBeNull();
      expect(screen.queryByText(compound.title)).toBeNull();

      fireEvent.click(after);
      expect(onOpenBlock).toHaveBeenCalledExactlyOnceWith(lastBlock.id);
      fireEvent.click(screen.getByRole('button', { name: '查看知识图谱' }));
      expect(onOpenKnowledgeGraph).toHaveBeenCalledExactlyOnceWith(blockTree.id);

      const sources = await screen.findByText('本块已对齐的资料切片');
      expect(sources.closest('details')?.open).toBe(false);
      fireEvent.click(sources);
      fireEvent.click(screen.getByText('金融数学教材 · 第 12 页'));
      expect(screen.getByText(alignment.full_excerpt)).toBeTruthy();
      fireEvent.click(screen.getByRole('button', { name: '打开原文' }));
      expect(onSelect).toHaveBeenCalledExactlyOnceWith({ sourceId: alignedAnchor.source_id, chunkId: alignedAnchor.chunk_id });
      expect(getBlockResources).toHaveBeenCalledWith(blockTree.id, currentBlock.id, undefined, { includeCandidates: false });
    });

    it('项目未采用学习计划且本块没有对齐切片时，仍展示全局目录并引导打开资料源', async () => {
      const onOpenSidebar = vi.fn();
      vi.mocked(getKnowledgeBuildDetail).mockResolvedValue(blockTree);
      vi.mocked(getBlockResources).mockResolvedValue({ resources: [], web_candidates: [], internal_candidates: [], source_alignments: [] });
      renderCanvas({ project: { ...project, planning_enabled: false, plan: {}, knowledge: undefined }, view }, { onOpenSidebar });

      expect(await screen.findByRole('heading', { name: '项目全局学习路径 (0/3 块)' })).toBeTruthy();
      expect(screen.getByText('当前学习中 · Step 0/2')).toBeTruthy();
      fireEvent.click(await screen.findByRole('button', { name: /本块暂未绑定专属资料 · 点击上传或对齐资料源/ }));
      expect(onOpenSidebar).toHaveBeenCalledExactlyOnceWith('project-sources');
      expect(screen.queryByText('本块已对齐的资料切片')).toBeNull();
    });
  });
});
