import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { ProjectKnowledgeIntake } from '@/components/ProjectKnowledgeIntake';
import { setLocale } from '@/i18n';
import api from '@/lib/api';
import type { ProjectLearning } from '@/lib/projectLearning';
import { useWorkbenchMotherTrees } from '@/lib/workbenchMotherTree';
import type { ProjectSourceSummary } from '@/types/workbench';

const project = { project_id: 8, name: '公司法实务' } as ProjectLearning;
const source = (id: string, title: string, overrides: Partial<ProjectSourceSummary> = {}): ProjectSourceSummary => ({
  id, title, is_selected: true, status: 'ready', word_count: 500, unit_count: 3, ...overrides,
} as ProjectSourceSummary);
const build = { id: 'build', project_id: 8, source_ids: ['source-1'], status: 'PENDING' };
const submitButton = () => screen.getByRole<HTMLButtonElement>('button', { name: /3 秒开局/ });

beforeEach(() => setLocale('zh-CN'));
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function renderIntake(selected: ProjectSourceSummary[] = []) {
  const openSources = vi.fn();
  const onStartBuild = vi.fn();
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const get = vi.spyOn(api, 'get').mockImplementation(async url => {
    if (url === '/knowledge-builder/') return { data: [] };
    if (url === '/knowledge-builder/build/status/') return { data: build };
    throw new Error(`Unexpected GET ${url}`);
  });
  const post = vi.spyOn(api, 'post').mockImplementation(async url => {
    if (url === '/knowledge-builder/') return { data: { ...build } };
    if (url === '/knowledge-builder/build/cancel/') {
      return { data: { ...build, status: 'CANCELLED', stop_reason: 'user_cancelled', planned_blocks: 4, completed_blocks: 1 } };
    }
    throw new Error(`Unexpected POST ${url}`);
  });

  function Intake() {
    const motherTrees = useWorkbenchMotherTrees(project.project_id);
    return <ProjectKnowledgeIntake project={project} motherTrees={motherTrees} selected={selected}
      onOpenSources={openSources} onStartBuild={onStartBuild} />;
  }

  render(<QueryClientProvider client={client}><Intake /></QueryClientProvider>);
  return { get, post, openSources, onStartBuild };
}

it.each([
  ['zh-CN', ['速通搞懂概念', '实战上手项目', '系统啃透·备考', '零基础', '懂点概念', '有实战经验', '3 秒开局 →']],
  ['en', ['Get the gist', 'Learn by doing', 'Study in depth', 'Novice', 'Know the basics', 'Have hands-on experience', 'Start in 3 seconds →']],
] as const)('%s 的学习目标、已有基础和启动按钮不带表情', (locale, labels) => {
  setLocale(locale);
  renderIntake();
  for (const name of labels) expect(screen.getByRole('button', { name })).toBeTruthy();
});

it('主题表单可直接提交，使用预选目标和基础，并将新建图谱 ID 交给画布', async () => {
  const { get, post, onStartBuild } = renderIntake();
  await waitFor(() => expect(get).toHaveBeenCalledWith('/knowledge-builder/', expect.objectContaining({ params: { project: 8 } })));
  const launcher = within(screen.getByRole('region', { name: '今天想搞懂什么？' }));
  const subject = launcher.getByRole<HTMLInputElement>('textbox', { name: '学习主题' });
  expect(subject.value).toBe('公司法实务');
  expect(launcher.getByRole('button', { name: /速通搞懂概念/, pressed: true })).toBeTruthy();
  expect(launcher.getByRole('button', { name: /零基础/, pressed: true })).toBeTruthy();

  fireEvent.change(subject, { target: { value: ' 公司治理 ' } });
  expect(submitButton().type).toBe('submit');
  fireEvent.submit(subject.form!);
  await waitFor(() => expect(post).toHaveBeenCalledExactlyOnceWith('/knowledge-builder/', {
    project_id: 8, subject: '公司治理', source_ids: [], intent_mode: 'quick_concept', baseline_level: 'beginner',
  }, expect.anything()));
  await waitFor(() => expect(onStartBuild).toHaveBeenCalledExactlyOnceWith('build', true));
  expect(submitButton().disabled).toBe(true);
});

it('可打开资料面板，构建时同时提交已选的 PDF 和仍在解析的视频', async () => {
  const { onStartBuild, openSources, post } = renderIntake([
    source('source-1', '公司法讲义'),
    source('video-1', '股东会案例', { source_type: 'external_video', status: 'processing', build_chunk_count: 0 }),
  ]);
  const selectedSources = within(screen.getByRole('list', { name: '已选资料' }));
  expect(selectedSources.getByText('公司法讲义')).toBeTruthy();
  expect(selectedSources.getByText(/股东会案例.*解析中/)).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: /添加 PDF/ }));
  expect(openSources).toHaveBeenCalledTimes(1);
  fireEvent.click(submitButton());

  await waitFor(() => expect(post).toHaveBeenCalledWith('/knowledge-builder/', expect.objectContaining({
    source_ids: ['source-1', 'video-1'],
  }), expect.anything()));
  await waitFor(() => expect(onStartBuild).toHaveBeenCalledWith('build', true));
});

it('主题为空时禁用提交', () => {
  const { post } = renderIntake();
  fireEvent.change(screen.getByRole('textbox', { name: '学习主题' }), { target: { value: '   ' } });
  expect(submitButton().disabled).toBe(true);
  expect(post).not.toHaveBeenCalled();
});

it('取消后显示已保存的块数并允许新建构建', async () => {
  const { post } = renderIntake([source('source-1', '公司法讲义')]);
  fireEvent.click(submitButton());
  fireEvent.click(await screen.findByRole('button', { name: '取消构建' }));

  await waitFor(() => expect(post).toHaveBeenCalledWith('/knowledge-builder/build/cancel/'));
  expect(await screen.findByText('构建已取消')).toBeTruthy();
  expect(screen.getByText('已保存 1 / 4 个知识块')).toBeTruthy();
  expect(screen.queryByRole('button', { name: '取消构建' })).toBeNull();
  expect(submitButton().disabled).toBe(false);
});
