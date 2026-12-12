import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import NativeSessionSidebar, { type ProjectSidebarNavigation } from '@/components/NativeSessionSidebar';
import type { ConversationSession } from '@/hooks/useAgentConversation';
import { setLocale } from '@/i18n';

setLocale('zh-CN');
afterEach(cleanup);

const project = { id: 91, name: '金融数学', instructions: '' };
const secondProject = { id: 92, name: '计量经济学', instructions: '' };
const blockSession: ConversationSession = {
  id: 11, conversationId: 'block-11', projectId: 91, label: '已有知识块对话', lastTime: '', messages: [],
};
const generalSession: ConversationSession = {
  id: 12, conversationId: 'general-12', projectId: 91, label: '项目通用对话', lastTime: '', messages: [],
};

function renderSidebar(options: Partial<Parameters<typeof NativeSessionSidebar>[0]> = {}) {
  const controls = {
    projects: [project, secondProject], projectId: project.id, pending: false, error: false,
    open: vi.fn(), reload: vi.fn(), create: vi.fn(), update: vi.fn(), remove: vi.fn(),
  };
  const props = {
    sessions: [blockSession, generalSession], activeSessionId: generalSession.id, botDisplayName: '小宇',
    onSelect: vi.fn(), onNew: vi.fn(), claimMenuRequest: vi.fn(), projectControls: controls,
    onUpdate: vi.fn(), onNewInProject: vi.fn(), onOpenProjectGraph: vi.fn(), ...options,
  };
  render(<MemoryRouter><NativeSessionSidebar {...props} /></MemoryRouter>);
  return props;
}

describe('NativeSessionSidebar', () => {
  it('保留图谱和普通对话入口，隐藏已被图谱匹配的旧对话', () => {
    const navigation: ProjectSidebarNavigation = {
      projectId: project.id, graphActive: true, onOpenGraph: vi.fn(),
      blockIdBySession: new Map([[blockSession.id, 11]]),
    };
    const { onSelect, onOpenProjectGraph, projectControls } = renderSidebar({ projectNavigation: navigation });
    const directory = within(screen.getByRole('region', { name: '项目：金融数学' }));
    const graph = directory.getByRole('button', { name: '知识结构图谱' });
    const general = directory.getByRole('button', { name: '项目通用对话' });
    expect(directory.getAllByRole('listitem')).toEqual([graph.closest('li'), general.closest('li')]);
    expect(graph.getAttribute('aria-current')).toBe('page');
    expect(general.hasAttribute('aria-current')).toBe(false);
    expect(directory.queryByText('已有知识块对话')).toBeNull();

    fireEvent.click(graph);
    fireEvent.click(directory.getByRole('button', { name: '进入项目：金融数学' }));
    fireEvent.click(general);
    expect(navigation.onOpenGraph).toHaveBeenCalledTimes(2);
    expect(onSelect).toHaveBeenCalledExactlyOnceWith(generalSession);

    const secondDirectory = within(screen.getByRole('region', { name: '项目：计量经济学' }));
    fireEvent.click(secondDirectory.getByRole('button', { name: '知识结构图谱' }));
    fireEvent.click(secondDirectory.getByRole('button', { name: '进入项目：计量经济学' }));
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
    const graph = directory.getByRole('button', { name: '知识结构图谱' });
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
