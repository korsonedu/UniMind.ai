import { act, cleanup, fireEvent, render, renderHook, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import NativeSessionSidebar, { type ProjectSidebarNavigation } from '@/components/NativeSessionSidebar';
import type { ConversationSession } from '@/hooks/useAgentConversation';
import { toast } from 'sonner';
import { useConversationProjects } from '@/hooks/useConversationProjects';
import api from '@/lib/api';
import { setLocale } from '@/i18n';

setLocale('zh-CN');
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

const project = { id: 91, name: '金融数学', instructions: '', section_id: null, has_knowledge_graph: true };
const secondProject = { id: 92, name: '计量经济学', instructions: '', section_id: null, has_knowledge_graph: true };
const blockSession: ConversationSession = {
  id: 11, conversationId: 'block-11', projectId: 91, label: '已有知识块对话', lastTime: '', messages: [],
};
const generalSession: ConversationSession = {
  id: 12, conversationId: 'general-12', projectId: 91, label: '项目通用对话', lastTime: '', messages: [],
};

function renderSidebar(options: Partial<Parameters<typeof NativeSessionSidebar>[0]> = {}, entry = '/xiaoyu') {
  const controls = {
    projects: [project, secondProject], sections: [], projectId: project.id, pending: false, uploadProgress: null, error: false,
    saveSection: vi.fn(), removeSection: vi.fn(), moveProject: vi.fn(),
    open: vi.fn(), reload: vi.fn(), create: vi.fn(), update: vi.fn(), remove: vi.fn(),
  };
  const props = {
    sessions: [blockSession, generalSession], activeSessionId: generalSession.id, botDisplayName: '小宇',
    onSelect: vi.fn(), onNew: vi.fn(), claimMenuRequest: vi.fn(), projectControls: controls,
    onUpdate: vi.fn(), onNewInProject: vi.fn(), onOpenProjectGraph: vi.fn(), ...options,
  };
  render(<MemoryRouter initialEntries={[entry]}><NativeSessionSidebar {...props} /></MemoryRouter>);
  return props;
}

describe('NativeSessionSidebar', () => {
  it('同一分区可以收起多个项目和对话，其他项目保持可见', async () => {
    const section = { id: 7, name: '专业课' };
    const extra = { ...project, id: 93, name: '英语' };
    vi.spyOn(api, 'get').mockResolvedValueOnce({ data: [
      { ...project, section_id: section.id }, { ...secondProject, section_id: section.id }, extra,
    ] }).mockResolvedValueOnce({ data: [section] });
    const { result } = renderHook(() => useConversationProjects(false, project.id, vi.fn(), vi.fn(), vi.fn()));
    await act(async () => result.current.reload());
    const create = vi.fn();
    renderSidebar({ projectControls: { ...result.current, create } });
    const group = within(screen.getByRole('region', { name: '分区：专业课' }));
    expect(group.getAllByRole('region')).toHaveLength(2);
    expect(group.getByRole('button', { name: generalSession.label })).toBeTruthy();
    fireEvent.click(group.getByRole('button', { name: section.name }));
    expect(group.queryByRole('region')).toBeNull();
    expect(screen.getByRole('region', { name: '项目：英语' })).toBeTruthy();
    fireEvent.click(group.getByRole('button', { name: '在分区「专业课」中新建项目' }));
    const dialog = within(screen.getByRole('dialog', { name: '新建项目' }));
    fireEvent.change(dialog.getByLabelText('项目名称'), { target: { value: '公司金融' } });
    fireEvent.click(dialog.getByRole('button', { name: '创建项目' }));
    expect(create).toHaveBeenCalledWith('公司金融', '', false, [], section.id);
  });

  it('移动项目只提交分区编号；失败不改变归属，删除分区保留原项目和会话', async () => {
    const section = { id: 7, name: '复习' };
    const grouped = { ...project, section_id: section.id };
    const setSessions = vi.fn();
    const open = vi.fn();
    const { result } = renderHook(() => useConversationProjects(false, project.id, vi.fn(), setSessions, open));
    vi.spyOn(api, 'get').mockResolvedValueOnce({ data: [project] }).mockResolvedValueOnce({ data: [] });
    vi.spyOn(api, 'post').mockResolvedValueOnce({ data: section });
    const patch = vi.spyOn(api, 'patch').mockResolvedValueOnce({ data: grouped }).mockRejectedValueOnce(new Error('offline'));
    const remove = vi.spyOn(api, 'delete').mockResolvedValueOnce({});
    vi.spyOn(toast, 'error').mockReturnValue(1);
    await act(async () => result.current.reload());
    await act(async () => { await result.current.saveSection(section.name); });
    expect(result.current.sections).toEqual([section]);
    await act(async () => { await result.current.moveProject(project.id, section.id); });
    expect(patch).toHaveBeenCalledWith('/ai/projects/91/', { section_id: section.id });
    await act(async () => { expect(await result.current.moveProject(project.id, null)).toBe(false); });
    expect(result.current.projects).toEqual([grouped]);
    await act(async () => { await result.current.removeSection(section.id); });
    expect(remove).toHaveBeenCalledExactlyOnceWith('/ai/project-sections/7/');
    expect(result.current.projects).toEqual([project]);
    expect(result.current.sections).toEqual([]);
    expect(setSessions).not.toHaveBeenCalled();
    expect(open).not.toHaveBeenCalled();
  });

  it('新建项目只需名称，规划入口自动保留规划设置', async () => {
    const { projectControls } = renderSidebar({ claimMenuRequest: () => true }, '/xiaoyu?new=project&planning=1');
    const dialog = within(await screen.findByRole('dialog', { name: '新建项目' }));
    expect(dialog.queryByRole('radio')).toBeNull();
    const create = dialog.getByRole<HTMLButtonElement>('button', { name: '创建项目' });
    expect(create.disabled).toBe(true);
    fireEvent.change(dialog.getByLabelText('项目名称'), { target: { value: '公司金融' } });
    fireEvent.click(create);
    expect(projectControls.create).toHaveBeenCalledExactlyOnceWith('公司金融', '', true, [], undefined);
  });

  it('选取和拖入的多份资料可移除，提交时只上传到新项目', async () => {
    const open = vi.fn();
    const post = vi.spyOn(api, 'post').mockResolvedValueOnce({ data: secondProject }).mockResolvedValueOnce({ data: { sources: [] } });
    const { result } = renderHook(() => useConversationProjects(false, project.id, vi.fn(), vi.fn(), open));
    renderSidebar({ projectControls: result.current });
    fireEvent.click(screen.getByRole('button', { name: '创建项目' }));
    const form = screen.getByRole('dialog', { name: '新建项目' });
    const dialog = within(form);
    const pdf = new File(['pdf'], '讲义.pdf');
    const note = new File(['note'], '笔记.md');
    fireEvent.change(form.querySelector('input[type=file]')!, { target: { files: [pdf, new File(['old'], '旧版.pdf')] } });
    fireEvent.drop(dialog.getByRole('button', { name: /选择文件或拖到这里/ }), { dataTransfer: { files: [note] } });
    fireEvent.click(dialog.getByRole('button', { name: '移除 旧版.pdf' }));
    expect(post).not.toHaveBeenCalled();
    fireEvent.change(dialog.getByLabelText('项目名称'), { target: { value: secondProject.name } });
    fireEvent.change(dialog.getByLabelText('项目背景与要求'), { target: { value: ' 结合例题 ' } });
    await act(async () => { fireEvent.click(dialog.getByRole('button', { name: '创建项目' })); });
    expect(post).toHaveBeenNthCalledWith(1, '/ai/projects/', { name: secondProject.name, instructions: '结合例题', planning_enabled: false });
    expect(post).toHaveBeenNthCalledWith(2, `/ai/projects/${secondProject.id}/sources/upload/`, expect.any(FormData), expect.any(Object));
    expect((post.mock.calls[1][1] as FormData).getAll('files')).toEqual([pdf, note]);
    expect(open).toHaveBeenCalledWith(secondProject.id, undefined, '结合例题');
  });

  it('资料上传失败时保留已创建的项目，提示在资料源中重新上传', async () => {
    const open = vi.fn();
    const error = vi.spyOn(toast, 'error').mockReturnValue(1);
    const post = vi.spyOn(api, 'post').mockResolvedValueOnce({ data: secondProject }).mockRejectedValueOnce(new Error('文件过大'));
    const { result } = renderHook(() => useConversationProjects(false, project.id, vi.fn(), vi.fn(), open));
    await act(async () => {
      expect(await result.current.create(secondProject.name, '', false, [new File(['abc'], '讲义.pdf')])).toBe(true);
    });
    expect(post).toHaveBeenCalledTimes(2);
    expect(result.current.projects).toEqual([secondProject]);
    expect(open).toHaveBeenCalledWith(secondProject.id, undefined, '');
    expect(error).toHaveBeenCalledWith(expect.stringContaining('项目已创建'), { description: '文件过大' });
  });

  it('保留图谱和普通对话入口，隐藏已被图谱匹配的旧对话', () => {
    const navigation: ProjectSidebarNavigation = {
      projectId: project.id, graphActive: true, onOpenGraph: vi.fn(),
      blockIdBySession: new Map([[blockSession.id, 11]]),
    };
    const { onSelect, onOpenProjectGraph, projectControls } = renderSidebar({ projectNavigation: navigation });
    const directory = within(screen.getByRole('region', { name: '项目：金融数学' }));
    const graph = directory.getByRole('button', { name: '知识图谱' });
    const general = directory.getByRole('button', { name: '项目通用对话' });
    expect(directory.getAllByRole('listitem')).toEqual([graph.closest('li'), general.closest('li')]);
    expect(graph.getAttribute('aria-current')).toBe('page');
    expect(general.hasAttribute('aria-current')).toBe(false);
    expect(directory.queryByText('已有知识块对话')).toBeNull();

    fireEvent.click(graph);
    const name = directory.getByRole('button', { name: '进入项目：金融数学' });
    fireEvent.click(name);
    expect(directory.queryByRole('button', { name: generalSession.label })).toBeNull();
    fireEvent.click(name);
    fireEvent.click(general);
    expect(navigation.onOpenGraph).toHaveBeenCalledTimes(1);
    expect(onSelect).toHaveBeenCalledExactlyOnceWith(generalSession);

    const secondDirectory = within(screen.getByRole('region', { name: '项目：计量经济学' }));
    expect(secondDirectory.queryByRole('button', { name: '知识图谱' })).toBeNull();
    fireEvent.click(secondDirectory.getByRole('button', { name: '进入项目：计量经济学' }));
    expect(directory.getByRole('button', { name: generalSession.label })).toBeTruthy();
    fireEvent.click(secondDirectory.getByRole('button', { name: '知识图谱' }));
    expect(onOpenProjectGraph).toHaveBeenNthCalledWith(1, secondProject.id);
    expect(onOpenProjectGraph).toHaveBeenNthCalledWith(2, secondProject.id);
    expect(projectControls.open).not.toHaveBeenCalled();
  });

  it('图谱已有知识块但没有会话时仅显示图谱入口', () => {
    const navigation: ProjectSidebarNavigation = {
      projectId: project.id, graphActive: false, activeBlockId: 11, onOpenGraph: vi.fn(), blockIdBySession: new Map(),
    };
    renderSidebar({ sessions: [], projectNavigation: navigation });
    const directory = within(screen.getByRole('region', { name: '项目：金融数学' }));
    const graph = directory.getByRole('button', { name: '知识图谱' });
    expect(directory.getAllByRole('listitem')).toEqual([graph.closest('li')]);
    fireEvent.click(graph);
    expect(navigation.onOpenGraph).toHaveBeenCalledTimes(1);
  });

  it('项目列表、自由对话和搜索都不显示已绑定或已匹配的知识块对话', () => {
    const savedBlock: ConversationSession = {
      id: 21, conversationId: 'block-21', projectId: secondProject.id, label: 'B03 · 最小二乘法', lastTime: '',
      messages: [{ role: 'user', content: '估计量的方差怎么推导？' }], learningActivity: { block_id: 22 }, isPinned: true,
    };
    const orphan = { ...savedBlock, id: 22, conversationId: 'block-22', projectId: null, label: '未归类的知识块' };
    const free = { ...generalSession, id: 23, conversationId: 'free-23', projectId: null, label: '讨论知识结构' };
    const navigation: ProjectSidebarNavigation = {
      projectId: project.id, graphActive: false, activeBlockId: 11, onOpenGraph: vi.fn(),
      blockIdBySession: new Map([[blockSession.id, 11]]),
    };
    renderSidebar({
      sessions: [blockSession, generalSession, savedBlock, orphan, free], activeSessionId: blockSession.id,
      projectNavigation: navigation,
    });
    const directory = within(screen.getByRole('navigation', { name: '会话列表' }));
    expect(directory.queryByText(/已有知识块对话|最小二乘法|未归类的知识块/)).toBeNull();
    expect(directory.getByText(free.label)).toBeTruthy();
    expect(directory.getByText(generalSession.label)).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: '搜索对话' }));
    const results = within(screen.getByRole('navigation', { name: '搜索结果' }));
    expect(results.getAllByRole('listitem')).toHaveLength(2);
    expect(results.getByText(generalSession.label)).toBeTruthy();
    expect(results.getByText(free.label)).toBeTruthy();
    fireEvent.change(screen.getByRole('textbox', { name: '搜索标题或对话内容' }), { target: { value: '估计量' } });
    expect(results.getByText('没有匹配的对话')).toBeTruthy();
  });

  it('未加载图谱时也隐藏已绑定的对话，原有记录不变', () => {
    const sessions = [{ ...blockSession, learningActivity: { block_id: 11 } }, generalSession];
    renderSidebar({ sessions });
    expect(screen.queryByText(blockSession.label)).toBeNull();
    expect(screen.getByText(generalSession.label)).toBeTruthy();
    expect(sessions.map(session => session.id)).toEqual([blockSession.id, generalSession.id]);
  });

  it('普通对话仍可移动、重命名、置顶或删除', () => {
    renderSidebar({ sessions: [generalSession], onDelete: vi.fn() });
    fireEvent.keyDown(screen.getByRole('button', { name: `对话菜单：${generalSession.label}` }), { key: 'Enter' });
    const menu = within(screen.getByRole('menu'));
    expect(menu.getByRole('menuitem', { name: '移动到项目' }).hasAttribute('data-disabled')).toBe(false);
    expect(menu.getByRole('menuitem', { name: '重命名' }).hasAttribute('data-disabled')).toBe(false);
    expect(menu.getByRole('menuitem', { name: '置顶' }).hasAttribute('data-disabled')).toBe(false);
    expect(menu.getByRole('menuitem', { name: '删除对话' }).hasAttribute('data-disabled')).toBe(false);
  });
});
