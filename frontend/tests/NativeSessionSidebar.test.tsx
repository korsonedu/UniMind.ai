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
  it('将图谱固定在已有知识块会话上方，并打开对应会话', () => {
    const navigation: ProjectSidebarNavigation = {
      projectId: project.id, graphActive: true, onOpenGraph: vi.fn(), onOpenBlock: vi.fn(),
      blocks: [{ id: 11, title: 'B01 · 认识利率', status: 'completed', session: blockSession }],
    };
    const { onSelect, onOpenProjectGraph, projectControls } = renderSidebar({ projectNavigation: navigation });
    const directory = within(screen.getByRole('region', { name: '项目：金融数学' }));
    const graph = directory.getByRole('button', { name: '知识结构图谱' });
    const existing = directory.getByRole('button', { name: /B01 · 认识利率/ });
    const general = directory.getByRole('button', { name: '项目通用对话' });
    expect(directory.getAllByRole('listitem')[0]).toBe(graph.closest('li'));
    expect(graph.getAttribute('aria-current')).toBe('page');
    expect(general.hasAttribute('aria-current')).toBe(false);
    expect(within(existing).getByRole('img', { name: '已掌握' }).getAttribute('data-mastery')).toBe('completed');
    expect(directory.queryByText('已有知识块对话')).toBeNull();

    fireEvent.click(graph);
    fireEvent.click(directory.getByRole('button', { name: '进入项目：金融数学' }));
    fireEvent.click(existing);
    fireEvent.click(general);
    expect(navigation.onOpenGraph).toHaveBeenCalledTimes(2);
    expect(navigation.onOpenBlock).toHaveBeenCalledExactlyOnceWith(11);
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
      projectId: project.id, graphActive: false, activeBlockId: 11, onOpenGraph: vi.fn(), onOpenBlock: vi.fn(), blocks: [],
    };
    renderSidebar({ sessions: [], projectNavigation: navigation });
    const directory = within(screen.getByRole('region', { name: '项目：金融数学' }));
    const graph = directory.getByRole('button', { name: '知识结构图谱' });
    expect(directory.getAllByRole('listitem')).toEqual([graph.closest('li')]);
    fireEvent.click(graph);
    expect(navigation.onOpenGraph).toHaveBeenCalledTimes(1);
  });

  it('显示当前知识块和未加载图谱的项目已有的知识块对话', () => {
    const savedBlock: ConversationSession = {
      id: 21, conversationId: 'block-21', projectId: secondProject.id, label: 'B03 · 最小二乘法', lastTime: '',
      messages: [{ role: 'user', content: '估计量的方差怎么推导？' }], learningActivity: { block_id: 22 },
    };
    const navigation: ProjectSidebarNavigation = {
      projectId: project.id, graphActive: false, activeBlockId: 11, onOpenGraph: vi.fn(), onOpenBlock: vi.fn(),
      blocks: [{ id: 11, title: 'B01 · 认识利率', status: 'active', session: blockSession }],
    };
    const { onSelect } = renderSidebar({ sessions: [blockSession, generalSession, savedBlock], projectNavigation: navigation });
    const current = screen.getByRole('button', { name: /B01 · 认识利率/ });
    expect(current.getAttribute('aria-current')).toBe('page');
    expect(within(current).getByRole('img', { name: '进行中' }).getAttribute('data-mastery')).toBe('active');

    const saved = screen.getByRole('button', { name: '进行中 B03 · 最小二乘法' });
    expect(within(saved).getByRole('img', { name: '进行中' })).toBeTruthy();
    fireEvent.click(saved);
    expect(onSelect).toHaveBeenCalledExactlyOnceWith(savedBlock);
  });

  it.each([
    ['已匹配知识块的会话', blockSession, true, true],
    ['已有知识块绑定的会话', { ...blockSession, learningActivity: { block_id: 11 } }, false, true],
    ['普通会话', generalSession, false, false],
  ] as const)('%s的移动菜单状态正确', (_label, session, matched, disabled) => {
    const navigation: ProjectSidebarNavigation | undefined = matched ? {
      projectId: project.id, graphActive: false, onOpenGraph: vi.fn(), onOpenBlock: vi.fn(),
      blocks: [{ id: 11, title: 'B01 · 认识利率', status: 'active', session }],
    } : undefined;
    renderSidebar({ sessions: [session], onDelete: vi.fn(), projectNavigation: navigation });
    fireEvent.keyDown(screen.getByRole('button', { name: `对话菜单：${session.label}` }), { key: 'Enter' });
    const menu = within(screen.getByRole('menu'));
    expect(menu.getByRole('menuitem', { name: '移动到项目' }).hasAttribute('data-disabled')).toBe(disabled);
    expect(menu.getByRole('menuitem', { name: '重命名' }).hasAttribute('data-disabled')).toBe(false);
    expect(menu.getByRole('menuitem', { name: '置顶' }).hasAttribute('data-disabled')).toBe(false);
    expect(menu.getByRole('menuitem', { name: '删除对话' }).hasAttribute('data-disabled')).toBe(false);
  });
});
