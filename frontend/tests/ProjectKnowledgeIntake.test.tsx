import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { ProjectKnowledgeIntake } from '@/components/ProjectKnowledgeIntake';
import { setLocale } from '@/i18n';
import api from '@/lib/api';
import type { ProjectLearning } from '@/lib/projectLearning';
import { selectedReadySources } from '@/lib/workbenchApi';
import { useWorkbenchMotherTrees } from '@/lib/workbenchMotherTree';
import type { IntakeResponsePayload } from '@/types/knowledgeBuilder';
import type { ProjectSourceSummary } from '@/types/workbench';

const project = { project_id: 8, name: '公司法实务' } as ProjectLearning;
const source = (id: string, overrides: Partial<ProjectSourceSummary> = {}) => ({
  id, is_selected: true, status: 'ready', word_count: 500, unit_count: 3, ...overrides,
} as ProjectSourceSummary);
const build = { id: 'build', project_id: 8, source_ids: ['source-1'], status: 'PENDING' };
const skipQuestionnaire = '跳过问答，直接默认构建';
const intakeTitle = '让我们一起来构建一个知识图谱';
const intake: IntakeResponsePayload = {
  subject: '公司法实务', mode: 'card', needs_diagnostic: true, ready_to_build: true,
  assistant_reply: '从股东会的决议规则开始学习。',
  catalog_match: {
    matched_subject: null, existing_modules: [], module_count: 0, kp_count: 0, edge_count: 0,
    existing_edges: [], assessed_kp_count: 0, avg_mastery: 0, mastered_topics: [], weak_topics: [], needs_diagnostic: true,
  },
  cards: [{
    id: 'scope', dimension: 'scope', title: '学习范围', question: '哪些章节需要重点学习？',
    options: [{ value: 'shareholders', label: '股东会', description: '' }], multi_select: true, allow_custom: true,
  }],
  diagnostic_questions: ['组织机构', '章程', '股东会', '决议效力'].map((topic, i) => ({
    id: `probe-${i}`, question_id: null, kp_id: null, topic, stem: `关于${topic}，哪项说法正确？`,
    options: [{ key: 'A', label: '选项一' }, { key: 'B', label: '选项二' }],
    correct_answer: 'A', explanation: '依据公司法。', source: 'ai_probe', signed_payload: `signed-${i}`,
  })),
  requirements_draft: {
    learning_goal: '分析公司治理案例', recommended_archetype: 'case_synthesis_deduction',
    scope_inclusions: ['股东会'], scope_exclusions: ['资本制度'], depth_preference: '核心主干', learner_background: '已有基础',
    baseline_summary: { answered_count: 0, correct_count: 0, accuracy: 0, known_topics: [], gap_topics: [], self_report: '',
      entry_strategy: '从决议效力入门', assessed_kp_count: 0, avg_mastery: 0, mastered_topics: [], weak_topics: [], results: [] },
    suggested_entry_topics: ['决议效力'], seed_modules: [], seed_edges: [],
    scale_budget: {
      preset: 'compact', min_top_level_modules: 3, max_top_level_modules: 6, min_blocks: 10, max_blocks: 24,
    },
  },
};

beforeEach(() => setLocale('zh-CN'));
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function renderIntake(selected: ProjectSourceSummary[], intakeResponse = intake) {
  const openSources = vi.fn();
  const onStartBuild = vi.fn();
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const get = vi.spyOn(api, 'get').mockImplementation(async url => {
    if (url === '/knowledge-builder/') return { data: [] };
    if (url === '/knowledge-builder/build/status/') return { data: { ...build, status: 'COMPLETED' } };
    throw new Error(`Unexpected GET ${url}`);
  });
  const post = vi.spyOn(api, 'post').mockImplementation(async (url, payload) => {
    if (url === '/knowledge-builder/intake/') {
      const includesShareholders = payload.card_answers?.scope?.selected.includes('shareholders');
      return { data: includesShareholders ? intakeResponse : {
        ...intakeResponse, requirements_draft: { ...intakeResponse.requirements_draft, scope_inclusions: [] },
      } };
    }
    if (url === '/knowledge-builder/') return { data: build };
    if (url === '/knowledge-builder/build/cancel/') {
      return { data: { ...build, status: 'CANCELLED', stop_reason: 'user_cancelled', planned_blocks: 4, completed_blocks: 1 } };
    }
    throw new Error(`Unexpected POST ${url}`);
  });

  function Intake() {
    const motherTrees = useWorkbenchMotherTrees(project.project_id);
    if (motherTrees.list.data?.some(row => row.status === 'COMPLETED')) return <p>图谱已构建</p>;
    return <ProjectKnowledgeIntake project={project} motherTrees={motherTrees} selected={selectedReadySources(selected)}
      onOpenSources={openSources} onStartBuild={onStartBuild} />;
  }

  render(<QueryClientProvider client={client}><Intake /></QueryClientProvider>);
  return { get, post, openSources, onStartBuild };
}

it('默认展示向导，跳过问答的按钮在向导上方，可直接构建并跟踪完成', async () => {
  const { get, post, openSources, onStartBuild } = renderIntake([source('source-1')]);
  await waitFor(() => expect(get).toHaveBeenCalledWith('/knowledge-builder/', expect.objectContaining({ params: { project: 8 } })));
  expect(screen.getByRole('heading', { name: intakeTitle })).toBeTruthy();
  expect(screen.getByRole<HTMLInputElement>('textbox', { name: '学习主题' }).value).toBe('公司法实务');
  const wizard = screen.getByRole('region', { name: '构建前需求引导' });
  const skip = screen.getByRole<HTMLButtonElement>('button', { name: skipQuestionnaire });
  expect(skip.compareDocumentPosition(wizard) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(wizard.contains(skip)).toBe(false);
  expect(within(wizard).getByRole('tab', { name: '卡片模式（推荐）', selected: true })).toBeTruthy();
  expect(within(wizard).getByRole('button', { name: '生成需求卡片' })).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: /添加.*资料|管理资料/ }));
  expect(openSources).toHaveBeenCalledTimes(1);
  fireEvent.change(screen.getByRole('textbox', { name: '学习主题' }), { target: { value: '公司治理' } });
  fireEvent.click(skip);

  await waitFor(() => expect(post).toHaveBeenCalledWith('/knowledge-builder/', {
    project_id: 8, subject: '公司治理', source_ids: ['source-1'], build_track: 'auto', archetype: 'auto',
  }, expect.anything()));
  expect(post).toHaveBeenCalledTimes(1);
  expect(await screen.findByText('等待构建')).toBeTruthy();
  expect(screen.getByRole<HTMLButtonElement>('button', { name: skipQuestionnaire }).disabled).toBe(true);
  expect(onStartBuild).toHaveBeenCalledExactlyOnceWith('build');
  expect(await screen.findByText('图谱已构建', undefined, { timeout: 4000 })).toBeTruthy();
});

it('取消后显示已保存的块数并允许新建构建', async () => {
  const { post } = renderIntake([source('source-1')]);
  const submit = screen.getByRole<HTMLButtonElement>('button', { name: skipQuestionnaire });
  fireEvent.click(submit);
  fireEvent.click(await screen.findByRole('button', { name: '取消构建' }));

  await waitFor(() => expect(post).toHaveBeenCalledWith('/knowledge-builder/build/cancel/'));
  expect(await screen.findByText('构建已取消')).toBeTruthy();
  expect(screen.getByText('已保存 1 / 4 个知识块')).toBeTruthy();
  expect(screen.queryByRole('button', { name: '取消构建' })).toBeNull();
  expect(submit.disabled).toBe(false);
});

it.each([
  ['auto', 'case_synthesis_deduction'],
  ['formula_derivation_chain', 'formula_derivation_chain'],
])('使用范式 %s 时合并项目资料、通道和完整的需求确认单', async (archetype, expectedArchetype) => {
  const { post } = renderIntake([source('source-1'), source('unready', { status: 'processing' })]);
  fireEvent.change(screen.getByRole('combobox', { name: '构建通道' }), { target: { value: 'full' } });
  fireEvent.change(screen.getByRole('combobox', { name: /结构范式/ }), { target: { value: archetype } });
  fireEvent.click(screen.getByRole('tab', { name: '详细对话模式' }));
  expect(screen.getByRole('tabpanel', { name: '详细需求对话' })).toBeTruthy();
  fireEvent.click(screen.getByRole('tab', { name: '卡片模式（推荐）' }));
  fireEvent.click(screen.getByRole('button', { name: '生成需求卡片' }));
  await waitFor(() => expect(post).toHaveBeenCalledWith('/knowledge-builder/intake/', expect.objectContaining({
    project_id: 8, subject: '公司法实务', source_ids: ['source-1'], mode: 'card',
  })));
  fireEvent.click(await screen.findByRole('button', { name: '股东会', pressed: false }));
  const diagnostic = within(screen.getByRole('region', { name: '基础摸底' }));
  expect(diagnostic.getAllByRole('group')).toHaveLength(4);
  const summary = within(screen.getByRole('region', { name: '构建需求确认单' }));
  expect(summary.getByText('分析公司治理案例')).toBeTruthy();
  const submit = summary.getByRole<HTMLButtonElement>('button', { name: '按此需求构建知识树' });
  expect(submit.disabled).toBe(true);
  fireEvent.click(summary.getByRole('button', { name: '更新需求确认单' }));
  await waitFor(() => expect(post).toHaveBeenLastCalledWith('/knowledge-builder/intake/', expect.objectContaining({
    project_id: 8, source_ids: ['source-1'],
    card_answers: { scope: { selected: ['shareholders'], custom: '' } },
  })));
  expect(await summary.findByText('股东会')).toBeTruthy();
  expect(summary.getByText('核心主干 · 3–6 个顶层模块 · 10–24 个知识块')).toBeTruthy();
  fireEvent.click(submit);
  await waitFor(() => expect(post).toHaveBeenCalledWith('/knowledge-builder/', {
    project_id: 8, subject: '公司法实务', source_ids: ['source-1'], build_track: 'full', archetype: expectedArchetype,
    requirements: intake.requirements_draft,
  }, expect.anything()));
});

it('标准学科确认单显示顶层模块和知识块的预算', async () => {
  renderIntake([source('source-1')], {
    ...intake,
    requirements_draft: {
      ...intake.requirements_draft,
      depth_preference: '标准',
      scale_budget: {
        preset: 'standard', min_top_level_modules: 4, max_top_level_modules: 8, min_blocks: 20, max_blocks: 36,
      },
    },
  });
  fireEvent.click(screen.getByRole('button', { name: '生成需求卡片' }));
  const summary = within(await screen.findByRole('region', { name: '构建需求确认单' }));
  expect(summary.getByText('标准学科 · 4–8 个顶层模块 · 20–36 个知识块')).toBeTruthy();
});

it.each([
  { ready: 2, units: 30, words: 25_000, recommendation: '推荐快速通道' },
  { ready: 3, units: 30, words: 25_000, recommendation: '推荐完整母树' },
  { ready: 2, units: 31, words: 25_000, recommendation: '推荐完整母树' },
  { ready: 2, units: 30, words: 25_001, recommendation: '推荐完整母树' },
])('按已就绪的 $ready 份、$units 个内容单元和 $words 字推荐通道', ({ ready, units, words, recommendation }) => {
  renderIntake([
    source('first', { unit_count: units, word_count: words }),
    ...Array.from({ length: ready - 1 }, (_, i) => source(`ready-${i}`, { unit_count: 0, word_count: 0 })),
    source('processing', { status: 'processing', word_count: 50_000, unit_count: 50 }),
    source('unselected', { is_selected: false, word_count: 50_000, unit_count: 50 }),
  ]);
  expect(screen.getByText(new RegExp(`已选\\s*${ready}\\s*份就绪资料`))).toBeTruthy();
  expect(screen.getByText(new RegExp(`${units}\\s*个内容单元`))).toBeTruthy();
  expect(screen.getByText(new RegExp(recommendation))).toBeTruthy();
  expect(screen.getByRole<HTMLSelectElement>('combobox', { name: '构建通道' }).value).toBe('auto');
});

it('按后端实际可读取的字符数推荐通道，同时显示资料字数', () => {
  renderIntake([source('source-1', { build_chunk_count: 3, build_char_count: 25_001 })]);
  expect(screen.getByText(/已选 1 份就绪资料 · 500 字/)).toBeTruthy();
  expect(screen.getByText('推荐完整母树')).toBeTruthy();
});

it('已选资料没有可读取正文时，显示处理方式并暂停构建', () => {
  const { post } = renderIntake([source('empty', { build_chunk_count: 0, build_char_count: 0 })]);
  expect(screen.getByRole('alert').textContent).toContain('没有可读取正文');
  expect(screen.getByRole<HTMLButtonElement>('button', { name: skipQuestionnaire }).disabled).toBe(true);
  expect(post).not.toHaveBeenCalled();
});
