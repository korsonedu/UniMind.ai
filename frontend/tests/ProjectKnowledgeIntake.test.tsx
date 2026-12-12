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

function renderIntake(sources: ProjectSourceSummary[] = [], intakeProject = project) {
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
    const motherTrees = useWorkbenchMotherTrees(intakeProject.project_id);
    return <ProjectKnowledgeIntake project={intakeProject} motherTrees={motherTrees} sources={sources}
      onStartBuild={onStartBuild} />;
  }

  render(<QueryClientProvider client={client}><Intake /></QueryClientProvider>);
  return { get, post, onStartBuild };
}

it.each([
  ['zh-CN', '学习目标', ['兴趣了解', '实战上手项目', '系统啃透·备考'], '已有基础', ['零基础', '懂点概念', '有实战经验'], '3 秒开局 →'],
  ['en', 'Learning goal', ['Explore for fun', 'Learn by doing', 'Study in depth'], 'Prior knowledge', ['Novice', 'Know the basics', 'Have hands-on experience'], 'Start in 3 seconds →'],
] as const)('%s 的学习目标、已有基础和启动按钮不带表情', (locale, goal, goals, baseline, levels, submit) => {
  setLocale(locale);
  renderIntake();
  const goalButton = screen.getByRole('button', { name: goal, exact: true });
  fireEvent.keyDown(goalButton, { key: 'Enter' });
  for (const name of goals) expect(screen.getByRole('menuitemradio', { name, exact: true })).toBeTruthy();
  fireEvent.keyDown(screen.getByRole('menu', { name: goal }), { key: 'Escape' });
  fireEvent.keyDown(screen.getByRole('button', { name: baseline, exact: true }), { key: 'Enter' });
  for (const name of levels) expect(screen.getByRole('menuitemradio', { name, exact: true })).toBeTruthy();
  expect(screen.getByRole('button', { name: submit, exact: true })).toBeTruthy();
});

it('用一个输入框提交主题和补充范围，并将新建图谱 ID 交给画布', async () => {
  const { get, post, onStartBuild } = renderIntake();
  await waitFor(() => expect(get).toHaveBeenCalledWith('/knowledge-builder/', expect.objectContaining({ params: { project: 8 } })));
  const launcher = within(screen.getByRole('region', { name: '今天想搞懂什么？' }));
  const subject = launcher.getByRole<HTMLTextAreaElement>('textbox', { name: '学习主题' });
  expect(subject.value).toBe('');
  expect(launcher.getAllByRole('textbox')).toHaveLength(1);

  fireEvent.change(subject, { target: { value: ' 公司治理\n只看第 3 章 ' } });
  expect(submitButton().type).toBe('submit');
  fireEvent.submit(subject.form!);
  await waitFor(() => expect(post).toHaveBeenCalledExactlyOnceWith('/knowledge-builder/', {
    project_id: 8, subject: '公司治理', source_ids: [], intent_mode: 'quick_concept', baseline_level: 'beginner',
    custom_note: '只看第 3 章',
  }, expect.anything()));
  await waitFor(() => expect(onStartBuild).toHaveBeenCalledExactlyOnceWith('build', true));
  expect(submitButton().disabled).toBe(true);
});

it('可打开资料菜单，构建时同时提交已选的 PDF 和仍在解析的视频', async () => {
  const { onStartBuild, post } = renderIntake([
    source('source-1', '公司法讲义'),
    source('video-1', '股东会案例', { source_type: 'external_video', status: 'processing', build_chunk_count: 0 }),
  ]);
  expect(screen.getByText('公司法讲义')).toBeTruthy();
  expect(screen.getByText(/股东会案例.*解析中/)).toBeTruthy();
  fireEvent.keyDown(screen.getByRole('button', { name: '添加资料' }), { key: 'Enter' });
  const sourceMenu = screen.getByRole('menu', { name: '添加资料' });
  expect(within(sourceMenu).getByRole('menuitem', { name: '网页或视频链接' })).toBeTruthy();
  fireEvent.keyDown(sourceMenu, { key: 'Escape' });
  fireEvent.click(submitButton());

  await waitFor(() => expect(post).toHaveBeenCalledWith('/knowledge-builder/', expect.objectContaining({
    source_ids: ['source-1', 'video-1'],
  }), expect.anything()));
  await waitFor(() => expect(onStartBuild).toHaveBeenCalledWith('build', true));
});

it('没有主题、项目名和资料时禁用提交', () => {
  const { post } = renderIntake([], { ...project, name: '' });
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
