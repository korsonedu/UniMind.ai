import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { FullscreenBlock, KnowledgeBuilderGraph } from '@/components/KnowledgeBuilderGraph';
import { setLocale } from '@/i18n';
import { KNOWLEDGE_MICRO_LESSONS_ENABLED } from '@/lib/knowledgeBuilderApi';
import { adaptKnowledgeTree } from '@/lib/knowledgeBuilderLayout';
import type { KnowledgeTreeBuildDetail, TreeAtomPoint } from '@/types/knowledgeBuilder';

const tree: KnowledgeTreeBuildDetail = {
  id: 'finance-build', subject: '金融学', status: 'COMPLETED', can_resume: false, current_stage: 'done',
  archetype: 'institution_mechanism_theory', dispatch_profile: {}, requirements: {}, build_track: 'ungrounded',
  grounding_mode: 'ungrounded', project_id: null, parent_build_id: null, source_ids: [], version: 1,
  stats: {}, error_message: '', created_at: '', updated_at: '', completed_at: '',
  modules: [], atoms: [], atom_edges: [], block_edges: [], interfaces: [],
  blocks: [{
    id: 10, code: 'B10', short_title: '债券久期', narrative_summary: '', core_question: '',
    structure_type: '', intra_lines: [], layer: 1, contraction_group: '', is_entry_block: true, node_shape: {}, order: 1,
    steps: [{ id: 101, step_index: 1, step_title: '久期计算', step_role: '', branch_condition: '', intra_lines: [], step_atoms: [] }],
  }],
};

beforeEach(() => {
  setLocale('zh-CN');
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} });
  vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(760);
  vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockReturnValue(460);
  Object.assign(HTMLDialogElement.prototype, {
    showModal(this: HTMLDialogElement) { this.open = true; },
    close(this: HTMLDialogElement) { this.open = false; },
  });
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe('知识图谱的知识块对话入口', () => {
  it('带学变式、微课进度和复查日程可以并存', () => {
    render(<QueryClientProvider client={new QueryClient()}><KnowledgeBuilderGraph tree={tree} stageProgress={{ 10: {
      status: 'initial', completed_step_ids: [101], ulp: 'applied', ulp_review_due: true,
    } }} /></QueryClientProvider>);
    expect(screen.getByRole('button', { name: /债券久期.*已完成变式.*初通完成.*待复查/ })).toBeTruthy();
  });

  it('保留块内连线，并直接显示由块间接口指定的先修知识点', () => {
    const makeAtom = (id: number, code: string, name: string): TreeAtomPoint => ({
      id, module: 1, code, name, goal_statement: '', parent_path: '', goal_type: '', granularity_minutes: 5,
      cognitive_level: '', key_elements: [], prerequisites_hint: [], common_misconceptions: [], branch_condition: '',
      order: id, kind: '', overview_role: 'concrete', point_question: '', parent_question: '', covered_concepts: [],
      source_support_count: 0, core_level: '', coverage_tier: '',
    });
    const [block] = tree.blocks;
    const [step] = block.steps;
    const line = { from_atom_code: 'a2', to_atom_code: 'a3', kind: 'progression' as const, reason: '从久期推到价格变动。' };
    const blockFirstTree: KnowledgeTreeBuildDetail = {
      ...tree,
      atoms: [makeAtom(1, 'a1', '现金流现值'), makeAtom(2, 'a2', '久期定义'), makeAtom(3, 'a3', '价格敏感度'),
        makeAtom(4, 'a4', '久期应用')],
      atom_edges: [{ id: 1, from_atom: 2, to_atom: 3, edge_strength: 'strong', relation_label: '推导',
        rationale: line.reason, confidence: 1, similarity: 0 }],
      blocks: [
        { ...block, id: 9, code: 'B09', short_title: '现金流折现', order: 0,
          steps: [{ ...step, id: 91, step_title: '计算现值', step_atoms: [{ atom: 1, membership_type: 'core', position: 0 }] }] },
        { ...block, layer: 2, is_entry_block: false, steps: [
          { ...step, intra_lines: [line], step_atoms: [{ atom: 2, membership_type: 'core', position: 0 },
            { atom: 3, membership_type: 'core', position: 1 }] },
          { ...step, id: 102, step_index: 2, step_title: '应用久期', step_atoms: [{ atom: 4, membership_type: 'core', position: 0 }] },
        ] },
      ],
      block_edges: [{ id: 4, from_block: 9, to_block: 10, edge_kind: 'unidirectional', directness_score: 1,
        hard_constraint_count: 0, hard_net: 0, similarity: 0, is_retained: true, exclusion_reason: '', rationale: '先掌握折现。' }],
      interfaces: [{ id: 1, block_edge: 4, from_block: 9, to_block: 10, from_atom: 1, to_atom: 2,
        target_step: 101, target_step_index: 1, interface_role: 'prerequisite_handoff', bridge_explanation: '用现值加权计算久期。' }],
    };

    const { blocks, edges } = adaptKnowledgeTree(blockFirstTree);
    expect(edges).toEqual([expect.objectContaining({ from: 9, to: 10, isRetained: true })]);
    expect(blocks[1].steps[0].intraLines).toEqual([line]);
    const onJump = vi.fn();
    render(<FullscreenBlock block={blocks[1]} tree={blockFirstTree} onClose={vi.fn()} onJump={onJump} />);
    const dialog = within(screen.getByRole('dialog', { name: 'B10 · 债券久期' }));
    const dependency = dialog.getByRole('button', { name: /需要先会：B09 · 现金流现值/ });
    expect(dependency.title).toBe('用现值加权计算久期。');
    fireEvent.click(dependency);
    expect(onJump).toHaveBeenCalledExactlyOnceWith(9);
  });

  it('从卡片和预览进入同一个知识块，保留资源入口', () => {
    const onOpenBlockChat = vi.fn();
    const onStudyBlock = vi.fn();
    render(<KnowledgeBuilderGraph tree={tree} onOpenBlockChat={onOpenBlockChat} onStudyBlock={onStudyBlock} />);

    fireEvent.click(screen.getByRole('button', { name: '进入小宇学习' }));
    expect(onOpenBlockChat).toHaveBeenLastCalledWith(10, expect.objectContaining({ id: 10, code: 'B10' }));

    const openPreview = () => {
      fireEvent.click(screen.getByRole('button', { name: /^债券久期 ·/ }));
      return within(screen.getByRole('dialog', { name: '债券久期' }));
    };
    fireEvent.click(openPreview().getByRole('button', { name: '一键进入小宇学习' }));
    expect(onOpenBlockChat).toHaveBeenCalledTimes(2);
    expect(onOpenBlockChat).toHaveBeenLastCalledWith(...onOpenBlockChat.mock.calls[0]);
    expect(screen.queryByRole('dialog')).toBeNull();

    fireEvent.click(openPreview().getByRole('button', { name: KNOWLEDGE_MICRO_LESSONS_ENABLED ? '微课件' : '资源与任务' }));
    expect(onStudyBlock).toHaveBeenCalledWith(10, undefined);
  });

  it('从预览展开全屏步骤图，再进入同一个知识块的对话', () => {
    const onOpenBlockChat = vi.fn();
    render(<KnowledgeBuilderGraph tree={tree} onOpenBlockChat={onOpenBlockChat} onStudyBlock={vi.fn()} />);

    fireEvent.click(screen.getByRole('button', { name: /^债券久期 ·/ }));
    fireEvent.click(within(screen.getByRole('dialog', { name: '债券久期' }))
      .getByRole('button', { name: '全屏查看步骤图' }));

    const fullscreen = within(screen.getByRole('dialog', { name: 'B10 · 债券久期' }));
    expect(fullscreen.getByText('久期计算')).toBeTruthy();
    expect(fullscreen.getByRole('button', { name: '资源与任务' })).toBeTruthy();
    expect(fullscreen.getByRole('button', { name: '退出全屏 (Esc)' })).toBeTruthy();
    fireEvent.click(fullscreen.getByRole('button', { name: '进入小宇学习此块' }));
    expect(onOpenBlockChat).toHaveBeenCalledExactlyOnceWith(10, expect.objectContaining({ id: 10, code: 'B10' }));
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('从对话打开全屏时，进度默认折叠，展开后显示完整步骤和当前进度', () => {
    const [block] = adaptKnowledgeTree(tree).blocks;
    const fullTitle = '计算不同现金流分布的债券久期并比较利率变化产生的价格影响';
    const steps = [block.steps[0],
      { ...block.steps[0], id: 102, stepIndex: 2, title: fullTitle },
      { ...block.steps[0], id: 103, stepIndex: 3, title: '使用久期估算价格变化' }];
    render(<FullscreenBlock block={{ ...block, steps }} tree={tree} stepProgress={{ completedSteps: 1 }} onClose={vi.fn()} />);

    const dialog = within(screen.getByRole('dialog', { name: 'B10 · 债券久期' }));
    const summary = dialog.getByText('本块学习步骤');
    const details = summary.closest('details');
    expect(details?.open).toBe(false);
    expect(dialog.getByRole('heading', { name: `第 2 步 ${fullTitle}` })).toBeTruthy();

    fireEvent.click(summary);
    expect(details?.open).toBe(true);
    const list = within(dialog.getByRole('list', { name: '本块学习步骤' }));
    const items = list.getAllByRole('listitem');
    expect(items.map(item => item.dataset.progress)).toEqual(['complete', 'current', 'pending']);
    expect(items[1].getAttribute('aria-current')).toBe('step');
    expect(list.getByText(`第 2 步 · ${fullTitle}`)).toBeTruthy();

    fireEvent.click(summary);
    expect(details?.open).toBe(false);
  });
});

describe('项目图谱卡片', () => {
  it('学习模式只保留进入学习，整张知识块卡片打开对应对话', () => {
    const onOpenBlockChat = vi.fn();
    const onToggleBlockSelection = vi.fn();
    const onStudyBlock = vi.fn();
    render(<KnowledgeBuilderGraph tree={tree} cardMode="study" onOpenBlockChat={onOpenBlockChat}
      onToggleBlockSelection={onToggleBlockSelection} onStudyBlock={onStudyBlock} />);

    const cardArea = within(screen.getByRole('region', { name: '知识结构画布' }));
    const card = cardArea.getByRole('button', { name: /^债券久期 · .*进入学习$/ });
    expect(cardArea.getAllByRole('button')).toEqual([card]);
    expect(card.getAttribute('aria-haspopup')).toBeNull();
    fireEvent.click(within(card).getByText('债券久期'));
    expect(onOpenBlockChat).toHaveBeenCalledExactlyOnceWith(10, expect.objectContaining({ id: 10, code: 'B10' }));
    expect(onToggleBlockSelection).not.toHaveBeenCalled();
    expect(onStudyBlock).not.toHaveBeenCalled();
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('选块模式用卡片切换选中状态', () => {
    const onOpenBlockChat = vi.fn();
    const onToggleBlockSelection = vi.fn();
    const { rerender } = render(<KnowledgeBuilderGraph tree={tree} cardMode="scope"
      onOpenBlockChat={onOpenBlockChat} onToggleBlockSelection={onToggleBlockSelection} />);

    const cardArea = within(screen.getByRole('region', { name: '知识结构画布' }));
    const card = cardArea.getByRole('button', { name: /^债券久期 · .*选择$/, pressed: false });
    expect(cardArea.getAllByRole('button')).toEqual([card]);
    fireEvent.click(card);
    expect(onToggleBlockSelection).toHaveBeenCalledExactlyOnceWith(10);
    expect(onOpenBlockChat).not.toHaveBeenCalled();
    expect(screen.queryByRole('dialog')).toBeNull();

    rerender(<KnowledgeBuilderGraph tree={tree} cardMode="scope" selectedBlockIds={new Set([10])}
      onOpenBlockChat={onOpenBlockChat} onToggleBlockSelection={onToggleBlockSelection} />);
    expect(cardArea.getByRole('button', { name: /^债券久期 · .*选择$/, pressed: true })).toBe(card);
    expect(within(card).getByText('已选择')).toBeTruthy();
  });

  it.each(['study', 'scope'] as const)('%s 模式下搜索知识块只移动并聚焦卡片', cardMode => {
    const onOpenBlockChat = vi.fn();
    const onToggleBlockSelection = vi.fn();
    render(<KnowledgeBuilderGraph tree={tree} cardMode={cardMode}
      onOpenBlockChat={onOpenBlockChat} onToggleBlockSelection={onToggleBlockSelection} />);

    const viewport = screen.getByRole('region', { name: '知识结构画布' });
    const scrollTo = vi.fn();
    Object.assign(viewport, { scrollTo });
    const card = within(viewport).getByRole('button', { name: /^债券久期 ·/ });
    fireEvent.change(screen.getByRole('textbox', { name: '查找知识块或知识点' }), { target: { value: 'B10' } });
    fireEvent.click(within(screen.getByLabelText('搜索结果')).getByRole('button', { name: /债券久期/ }));

    expect(scrollTo).toHaveBeenCalledOnce();
    expect(document.activeElement).toBe(card);
    expect(card.closest('article')?.classList.contains('flash')).toBe(true);
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(onOpenBlockChat).not.toHaveBeenCalled();
    expect(onToggleBlockSelection).not.toHaveBeenCalled();
  });
});
