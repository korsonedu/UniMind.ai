import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { ProjectKnowledgeIntake } from '@/components/ProjectKnowledgeIntake';
import { setLocale } from '@/i18n';
import api from '@/lib/api';
import type { ProjectLearning } from '@/lib/projectLearning';
import { useWorkbenchMotherTrees } from '@/lib/workbenchMotherTree';
import type { ProjectSourceSummary } from '@/types/workbench';

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

it('starts a build for this project with the chosen subject and sources', async () => {
  setLocale('zh-CN');
  const build = {
    id: 'build', project_id: 8, source_ids: ['source-1'], status: 'PENDING',
  };
  const get = vi.spyOn(api, 'get').mockImplementation(async url => {
    if (url === '/knowledge-builder/') return { data: [] };
    if (url === '/knowledge-builder/build/status/') return { data: { ...build, status: 'COMPLETED' } };
    throw new Error(`Unexpected GET ${url}`);
  });
  const post = vi.spyOn(api, 'post').mockResolvedValue({ data: build });
  const openSources = vi.fn();
  const onStartBuild = vi.fn();
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const project = { project_id: 8, name: '公司法实务' } as ProjectLearning;
  const source = { id: 'source-1', is_selected: true, status: 'ready' } as ProjectSourceSummary;
  function Intake() {
    const motherTrees = useWorkbenchMotherTrees(project.project_id);
    if (motherTrees.list.data?.some(row => row.status === 'COMPLETED')) return <p>图谱已构建</p>;
    return <ProjectKnowledgeIntake project={project} motherTrees={motherTrees} selected={[source]} onOpenSources={openSources}
      onStartBuild={onStartBuild} />;
  }

  render(<QueryClientProvider client={client}><Intake /></QueryClientProvider>);
  await waitFor(() => expect(get).toHaveBeenCalledWith('/knowledge-builder/', expect.objectContaining({ params: { project: 8 } })));
  expect(screen.getByRole('heading', { name: '让我们一起来构建一个知识图谱' })).toBeTruthy();
  expect(screen.getByRole<HTMLInputElement>('textbox', { name: '学习主题' }).value).toBe('公司法实务');
  fireEvent.click(screen.getByRole('button', { name: '添加资料' }));
  expect(openSources).toHaveBeenCalledTimes(1);
  fireEvent.change(screen.getByRole('textbox', { name: '学习主题' }), { target: { value: '公司治理' } });
  fireEvent.click(screen.getByRole('button', { name: '构建知识图谱' }));

  await waitFor(() => expect(post).toHaveBeenCalledWith('/knowledge-builder/', {
    project_id: 8, subject: '公司治理', source_ids: ['source-1'],
  }, expect.anything()));
  expect((await screen.findByRole('status')).textContent).toBe('等待构建');
  expect(screen.getByRole<HTMLButtonElement>('button', { name: '构建知识图谱' }).disabled).toBe(true);
  expect(onStartBuild).toHaveBeenCalledTimes(1);
  expect(await screen.findByText('图谱已构建', undefined, { timeout: 4000 })).toBeTruthy();
});

it('uses a compact entry above an existing conversation and closes it when opening sources', () => {
  setLocale('zh-CN');
  vi.spyOn(api, 'get').mockResolvedValue({ data: [] });
  const openSources = vi.fn();
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const project = { project_id: 8, name: '公司法实务' } as ProjectLearning;
  function Intake() {
    const motherTrees = useWorkbenchMotherTrees(project.project_id);
    return <ProjectKnowledgeIntake project={project} motherTrees={motherTrees} selected={[]} onOpenSources={openSources} compact />;
  }

  render(<QueryClientProvider client={client}><Intake /></QueryClientProvider>);
  expect(screen.queryByRole('textbox', { name: '学习主题' })).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: '让我们一起来构建一个知识图谱' }));
  expect(screen.getByRole('dialog', { name: '让我们一起来构建一个知识图谱' })).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: '添加资料' }));
  expect(openSources).toHaveBeenCalledTimes(1);
  expect(screen.queryByRole('dialog')).toBeNull();
});
