import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { setLocale, t } from '@/i18n';
import { MainLayout } from '@/layouts/MainLayout';
import api from '@/lib/api';
import type { NoteSummary } from '@/lib/notes';
import { queryClient } from '@/lib/queryClient';
import { XiaoYu } from '@/pages/XiaoYu';
import type { ProjectMotherTreeSummary } from '@/types/motherTree';
import type { ProjectNote, ProjectQuestionBankSummary, ProjectSourceSummary, StudioArtifact } from '@/types/workbench';

const chat = vi.hoisted(() => ({
  projectId: 8 as number | null,
  conversationId: 'conversation',
  hasConversation: true,
  initialized: true,
  activeSessionId: 1,
  messages: [],
  sessions: [],
}));

vi.mock('@/pages/xiaoyu/xiaoYuChatContext', () => ({
  useXiaoYuChat: () => ({ chat, openingProject: false, initError: false }),
}));
vi.mock('@/components/AgentChatLayout', () => ({ default: () => null }));

const tree: ProjectMotherTreeSummary = {
  id: 'mother-tree', subject: '货币金融学', project_id: 8, status: 'COMPLETED', can_resume: false,
  current_stage: 'completed', archetype: 'auto', dispatch_profile: {}, build_track: 'fast',
  grounding_mode: 'source_grounded', parent_build_id: null, source_ids: [], requirements: {}, version: 1,
  stats: { block_count: 3, atom_count: 12 }, error_message: '', created_at: '', updated_at: '', completed_at: null,
};

const bank: ProjectQuestionBankSummary = {
  id: 'bank-1', project_id: 8, title: '历年题库', status: 'ready', error_message: '', source_ids: [], answer_source_ids: [],
  total_units: 1, processed_units: 1, question_count: 1, answered_count: 0, correct_count: 0, wrong_count: 0,
  favorite_count: 0, schema_version: '1', metadata: {}, created_at: '', updated_at: '',
};

const guide: StudioArtifact = {
  id: 'guide-1', title: '货币政策导读', status: 'ready', kind: 'study_guide', source_ids: [],
  content_markdown: '梳理货币政策的传导过程。', linked_note: null, citations: [], error_message: '', created_at: '', updated_at: '',
};
const note: ProjectNote = {
  id: 41, notebook_id: 7, title: guide.title, content: guide.content_markdown, version: 1, updated_at: '',
};

function openSidebar({ projectId = 8, trees = [], sources = [], generated }: {
  projectId?: number | null;
  trees?: ProjectMotherTreeSummary[];
  sources?: ProjectSourceSummary[];
  generated?: Promise<StudioArtifact>;
} = {}) {
  chat.projectId = projectId;
  let artifacts = [guide];
  let savedNote: NoteSummary | undefined;
  const get = vi.spyOn(api, 'get').mockImplementation(async (url, config) => {
    switch (url) {
      case '/users/institution/me/features/':
        return { data: { features: ['ai.assistant'], is_platform_admin: false } };
      case '/ai/projects/8/sources/':
        return { data: {
          project_id: 8, sources, total_count: sources.length,
          selected_count: sources.filter(source => source.is_selected).length,
          ready_count: sources.filter(source => source.status === 'ready').length,
        } };
      case '/ai/projects/8/studio/':
        return { data: { artifacts } };
      case '/ai/projects/8/question-banks/':
        return { data: { banks: [bank] } };
      case '/notes/lookup/':
        return { data: savedNote && config?.params?.ids === String(savedNote.id) ? [savedNote] : [] };
      case '/knowledge-builder/':
        return { data: trees };
      default:
        throw new Error(`Unexpected GET ${url}`);
    }
  });
  const post = vi.spyOn(api, 'post').mockImplementation(async url => {
    if (url === '/ai/projects/8/studio/' && generated) {
      const artifact = await generated;
      artifacts = [artifact, ...artifacts];
      return { data: artifact };
    }
    if (url !== '/ai/projects/8/studio/guide-1/save-note/') throw new Error(`Unexpected POST ${url}`);
    artifacts = artifacts.map(artifact => artifact.id === guide.id ? { ...artifact, linked_note: note.id } : artifact);
    savedNote = { id: note.id, title: note.title, notebook: note.notebook_id, version: note.version };
    return { data: note };
  });

  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}>
    <MemoryRouter initialEntries={['/xiaoyu']}>
      <Routes><Route element={<MainLayout />}><Route path="/xiaoyu" element={<XiaoYu />} /></Route></Routes>
    </MemoryRouter>
  </QueryClientProvider>);
  fireEvent.click(screen.getByRole('button', { name: t('切换右侧栏') }));
  return { get, post };
}

beforeEach(() => {
  setLocale('zh-CN');
  vi.stubGlobal('ResizeObserver', class {
    observe() {}
    disconnect() {}
  });
});

afterEach(() => {
  cleanup();
  queryClient.clear();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it('项目内的工具入口直接切换工具箱，资料源、笔记和学习路径保持常驻且支持键盘切换', () => {
  openSidebar();
  const entry = screen.getByRole('button', { name: '工具入口' });
  const tablist = within(screen.getByRole('tablist', { name: '侧栏功能' }));
  const tabs = tablist.getAllByRole('tab');
  expect(tabs.map(tab => tab.textContent)).toEqual(['资料源', '笔记', '学习路径']);
  expect(tablist.queryByRole('button', { name: /关闭.+标签/ })).toBeNull();
  expect(entry.getAttribute('aria-controls')).toBe('sidebar-panel-studio');
  expect(entry.getAttribute('aria-pressed')).toBe('true');
  expect(screen.getByRole('heading', { name: '工具箱' })).toBeTruthy();
  expect(screen.queryByRole('region', { name: '侧栏工具入口' })).toBeNull();

  fireEvent.click(tabs[0]);
  expect(screen.getByRole('tabpanel', { name: '资料源' })).toBeTruthy();
  expect(entry.getAttribute('aria-pressed')).toBe('false');
  fireEvent.keyDown(tabs[0], { key: 'ArrowRight' });
  expect(tabs[1].getAttribute('aria-selected')).toBe('true');
  expect(document.activeElement).toBe(tabs[1]);
  fireEvent.keyDown(tabs[1], { key: 'End' });
  expect(screen.getByRole('tabpanel', { name: '学习路径' })).toBeTruthy();
  expect(document.activeElement).toBe(tabs[2]);

  fireEvent.click(entry);
  expect(entry.getAttribute('aria-pressed')).toBe('true');
  expect(screen.getByRole('heading', { name: '工具箱' })).toBeTruthy();
  expect(tablist.getAllByRole('tab')).toEqual(tabs);
});

it('项目外的工具入口继续打开原来的侧栏工具页', () => {
  openSidebar({ projectId: null });
  const entry = screen.getByRole('button', { name: '工具入口' });
  const tablist = within(screen.getByRole('tablist', { name: '侧栏功能' }));
  fireEvent.click(tablist.getByRole('tab', { name: '笔记' }));
  fireEvent.click(entry);

  expect(entry.getAttribute('aria-pressed')).toBe('true');
  expect(screen.getByRole('region', { name: '侧栏工具入口' })).toBeTruthy();
  expect(screen.queryByRole('heading', { name: '工具箱' })).toBeNull();
  expect(tablist.queryByRole('tab', { name: '资料源' })).toBeNull();
});

it('工具箱平铺六张卡片，知识母树详情返回后恢复原卡片焦点', async () => {
  openSidebar({ trees: [tree] });
  const toolbox = within(screen.getByRole('region', { name: '工具入口' }));
  const counts = await toolbox.findByText('3 个块 · 12 个细点');
  const grid = within(counts.closest<HTMLElement>('.um-wb-studio-grid')!);
  const cardTitles = ['知识母树', '电子题库', '记忆闪卡', '出题自测', '资料导读', '精华简报'];
  expect(grid.getAllByRole('button')).toEqual(
    cardTitles.map(title => grid.getByRole('button', { name: new RegExp(`^${title}( |$)`) })),
  );
  expect(toolbox.queryByRole('textbox', { name: '母树主题' })).toBeNull();

  fireEvent.click(grid.getByRole('button', { name: /^知识母树/ }));
  const back = toolbox.getByRole('button', { name: '返回工具箱' });
  expect(toolbox.getByRole('button', { name: '新建知识图谱' })).toBeTruthy();
  expect(toolbox.queryByRole('textbox', { name: '母树主题' })).toBeNull();
  expect(document.activeElement).toBe(back);
  fireEvent.click(back);
  await waitFor(() => expect(document.activeElement).toBe(toolbox.getByRole('button', { name: /^知识母树/ })));

  fireEvent.click(toolbox.getByRole('button', { name: /^知识母树/ }));
  fireEvent.click(screen.getByRole('button', { name: '工具入口' }));
  expect(toolbox.getByRole('heading', { name: '工具箱' })).toBeTruthy();
});

it('电子题库创建弹窗关闭后将焦点还给电子题库卡片', async () => {
  openSidebar();
  const card = screen.getByRole('button', { name: /^电子题库 将上传/ });
  fireEvent.click(card);
  const dialog = screen.getByRole('dialog', { name: '新建电子题库' });
  fireEvent.keyDown(dialog, { key: 'Escape' });
  await waitFor(() => {
    expect(screen.queryByRole('dialog', { name: '新建电子题库' })).toBeNull();
    expect(document.activeElement).toBe(card);
  });
});

it('工具卡之后保留题库和生成记录，导读可保存并打开个人笔记', async () => {
  const { get } = openSidebar();
  const toolbox = within(screen.getByRole('region', { name: '工具入口' }));
  const record = await toolbox.findByRole('button', { name: /^货币政策导读/ });
  expect(await toolbox.findByRole('button', { name: bank.title })).toBeTruthy();
  expect(toolbox.getAllByRole('heading', { level: 3 }).map(heading => heading.textContent)).toEqual(['电子题库', '生成记录']);
  expect(toolbox.queryByRole('button', { name: '新建笔记' })).toBeNull();
  expect(toolbox.getByText('基于已选资料或主题构建知识图谱')).toBeTruthy();
  expect(get.mock.calls.map(([url]) => url)).not.toContain('/notes/lookup/');

  fireEvent.click(record);
  expect(toolbox.getByText(guide.content_markdown)).toBeTruthy();
  fireEvent.click(toolbox.getByRole('button', { name: '保存为个人笔记' }));
  expect((await toolbox.findByRole<HTMLButtonElement>('button', { name: '已保存' })).disabled).toBe(true);
  expect((await toolbox.findByRole('link', { name: '打开个人笔记' }, { timeout: 2500 })).getAttribute('href')).toBe('/notes/41');
  expect(get).toHaveBeenCalledWith('/notes/lookup/', expect.objectContaining({ params: { ids: '41' } }));
  expect(get.mock.calls.map(([url]) => url)).not.toContain('/ai/projects/8/notes/');
  fireEvent.click(toolbox.getByRole('button', { name: '返回工具箱' }));
  await waitFor(() => expect(document.activeElement).toBe(toolbox.getByRole('button', { name: /^货币政策导读/ })));
});


it('生成中重新打开工具箱，结果进入生成记录且继续显示工具箱', async () => {
  const source: ProjectSourceSummary = {
    id: 'source-1', project_id: 8, title: '金融讲义', source_type: 'pdf', mime_type: 'application/pdf', file_size: 100,
    source_url: '', course_id: null, companion_course_id: null, external_key: '', status: 'ready', error_message: '',
    is_selected: true, summary: '', unit_count: 2, word_count: 40, duration_seconds: 0, metadata: {},
    file_preview_url: null, companion_play_url: null, created_at: '', updated_at: '',
  };
  let finishGeneration!: (artifact: StudioArtifact) => void;
  const generated = new Promise<StudioArtifact>(resolve => { finishGeneration = resolve; });
  const { post } = openSidebar({ sources: [source], generated });
  const toolbox = within(screen.getByRole('region', { name: '工具入口' }));
  const card = toolbox.getByRole<HTMLButtonElement>('button', { name: /^资料导读/ });
  await waitFor(() => expect(card.disabled).toBe(false));
  fireEvent.click(card);
  expect(await toolbox.findByText('正在生成资料导读…')).toBeTruthy();
  expect(post).toHaveBeenCalledWith('/ai/projects/8/studio/', { kind: 'study_guide', source_ids: [source.id] }, expect.anything());

  fireEvent.click(screen.getByRole('button', { name: '工具入口' }));
  finishGeneration({ ...guide, id: 'guide-2', title: '新生成的导读', source_ids: [source.id] });

  expect(await toolbox.findByRole('button', { name: /^新生成的导读/ })).toBeTruthy();
  await waitFor(() => expect(toolbox.queryByText('正在生成资料导读…')).toBeNull());
  expect(toolbox.getByRole('heading', { name: '工具箱' })).toBeTruthy();
  expect(toolbox.queryByRole('button', { name: '返回工具箱' })).toBeNull();
});

it('英语工具箱显示英文标题、六张卡片及返回按钮', () => {
  setLocale('en');
  openSidebar();
  const toolbox = within(screen.getByRole('region', { name: 'Tools' }));
  expect(toolbox.getByRole('heading', { name: 'Toolbox' })).toBeTruthy();
  expect(toolbox.getByRole('heading', { name: 'Generation history' })).toBeTruthy();
  const knowledgeTree = toolbox.getByRole('button', { name: /^Knowledge tree/ });
  const grid = within(knowledgeTree.closest<HTMLElement>('.um-wb-studio-grid')!);
  const cardTitles = ['Knowledge tree', 'Question bank', 'Flashcards', 'Practice quiz', 'Reading guide', 'Study brief'];
  expect(grid.getAllByRole('button')).toEqual(
    cardTitles.map(title => grid.getByRole('button', { name: new RegExp(`^${title}( |$)`) })),
  );
  grid.getAllByRole('button').forEach(button => expect(button.textContent).not.toMatch(/\p{Script=Han}/u));

  fireEvent.click(knowledgeTree);
  expect(toolbox.getByRole('button', { name: 'Back to Toolbox' })).toBeTruthy();
});
