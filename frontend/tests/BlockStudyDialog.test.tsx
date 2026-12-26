import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { BlockStudyDialog } from '@/components/BlockStudyDialog';
import { WorkbenchCitationContext } from '@/components/workbench/workbenchCitations';
import { setLocale } from '@/i18n';
import { learningKey, type LearningActivityReference, type LearningPlan, type ProjectLearning } from '@/lib/projectLearning';
import type { KnowledgeTreeBuildDetail, LearningBlock, SourceAlignmentItem, TreeAtomPoint } from '@/types/knowledgeBuilder';
import type { ProjectSourceSummary } from '@/types/workbench';

const api = vi.hoisted(() => ({
  ensureBlockProject: vi.fn(),
  getBlockResources: vi.fn(),
}));

const chat = vi.hoisted(() => ({
  blockId: undefined as number | undefined,
  openProject: vi.fn(),
  setPageHooks: vi.fn(),
  activate: vi.fn(),
  doSend: vi.fn(),
}));

vi.mock('@/lib/knowledgeBuilderApi', async importOriginal => {
  const actual = await importOriginal<typeof import('@/lib/knowledgeBuilderApi')>();
  return {
    ...actual,
    ...api,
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

const citation = {
    alignment_id: 4, source_id: 'book', project_source_id: 'project-book', source_chunk_id: 18,
    heading_path: '第一章 · 货币时间价值', title: '金融学教材', source_kind: 'pdf', section_title: '贴现',
    locator: 'P.12', quote: '将未来值折算为现值。', full_excerpt: '将未来值折算为现值。折现率体现了资金的机会成本。',
    url: 'https://example.com/finance.pdf', alignment_role: 'primary_textbook', is_verified: true,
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

const originalAlignment: SourceAlignmentItem = {
  id: citation.alignment_id, source_document: citation.source_id, project_source_id: citation.project_source_id,
  source_chunk_id: citation.source_chunk_id, heading_path: citation.heading_path, source_title: citation.title,
  source_kind: citation.source_kind, block: block.id, block_title: block.short_title,
  atom: calculation.id, atom_name: calculation.name, source_node_id: 'intro',
  section_title: citation.section_title, locator: citation.locator, source_url: citation.url,
  excerpt_quote: citation.quote, full_excerpt: citation.full_excerpt!,
  alignment_role: citation.alignment_role, match_reason: '', confidence: 1, is_verified: true,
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
) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: 30_000 } } });
  client.setQueryData(learningKey(7, currentProject.project_id, 'zh-CN'), currentProject);
  if (cachedAlignments) {
    client.setQueryData(['knowledge-block-resources', 7, tree.id, block.id], { resources: [], source_alignments: cachedAlignments });
  }
  const onClose = vi.fn();
  const onSelect = vi.fn();
  const content = () => <QueryClientProvider client={client}>
    <MemoryRouter>
      <WorkbenchCitationContext.Provider value={{ conversationId: 'live-conversation', projectSources, onSelect }}>
        <BlockStudyDialog inProjectWorkspace project={currentProject} tree={tree} block={block}
          initialAtomId={calculation.id} learningActivity={learningActivity} connectBlockChat={connectBlockChat}
          onClose={onClose} onChanged={vi.fn()} />
      </WorkbenchCitationContext.Provider>
    </MemoryRouter>
  </QueryClientProvider>;
  const view = render(content());
  return { onClose, onSelect, refresh: () => view.rerender(content()), ...view };
}

beforeEach(() => {
  vi.resetAllMocks();
  chat.blockId = undefined;
  setLocale('zh-CN');
  api.getBlockResources.mockResolvedValue({ resources: [], source_alignments: [originalAlignment], internal_candidates: [], web_candidates: [] });
  chat.doSend.mockResolvedValue(undefined);
});

afterEach(cleanup);

describe('项目工作台中的学习资料', () => {
  it('默认显示可用资料并可查看原文切片', async () => {
    renderInProject(project, undefined, [projectSource]);

    expect(screen.getByRole('heading', { name: '学习资料' })).toBeTruthy();
    expect(screen.queryByRole('tablist')).toBeNull();
    expect(screen.getByRole('textbox', { name: '向小宇提问' })).toBeTruthy();
    const source = await screen.findByText('《金融学教材》');
    const trigger = within(source.closest('article')!).getByRole('button', { name: '查看原文切片' });
    fireEvent.click(trigger);
    expect(screen.getByText(citation.quote, { selector: 'mark' }).parentElement?.textContent).toBe(citation.full_excerpt);
    fireEvent.keyDown(trigger, { key: 'Escape' });
    expect(screen.queryByText(citation.quote, { selector: 'mark' })).toBeNull();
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

    fireEvent.click(screen.getByRole('button', { name: /启动小宇交互带练/ }));
    expect(chat.doSend).toHaveBeenCalledWith(expect.stringContaining('应用公式'), false, {
      learningActivity: pendingActivity, preserveDraft: true,
    });

  });

  it.each([
    ['计划范围外', { ...project, knowledge: { ...project.knowledge!, nodes: [] } }],
    ['项目暂停时', { ...project, status: 'paused' as const }],
  ])('%s仍支持看资料和询问小宇', async (_, currentProject) => {
    renderInProject(currentProject);
    expect(screen.getByText('已连入项目：金融学复习')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: /启动小宇交互带练/ }));
    expect(chat.doSend).toHaveBeenCalledTimes(1);

    expect(api.ensureBlockProject).not.toHaveBeenCalled();
    expect(chat.openProject).not.toHaveBeenCalled();
    expect(chat.setPageHooks).not.toHaveBeenCalled();
  });
});
