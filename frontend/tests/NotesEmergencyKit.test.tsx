import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { useState } from 'react';
import { createMemoryRouter, Outlet, RouterProvider } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { setLocale } from '@/i18n';
import type { EmergencyKit, Note, Notebook } from '@/lib/notes';
import NotesPage from '@/pages/notes/NotesPage';

const api = vi.hoisted(() => ({
  create: vi.fn(),
  generateEmergencyKit: vi.fn(),
  get: vi.fn(),
  list: vi.fn(),
  notebooks: vi.fn(),
  tags: vi.fn(),
}));

vi.mock('@/lib/notes', async importOriginal => {
  const actual = await importOriginal<typeof import('@/lib/notes')>();
  return { ...actual, notesApi: { ...actual.notesApi, ...api } };
});

vi.mock('@/pages/notes/NoteEditor', () => ({
  default: ({ note }: { note: Note }) => <textarea aria-label="笔记编辑器" readOnly value={note.content} />,
}));

vi.mock('@/pages/notes/NoteAISettings', () => ({ default: () => null }));

const notebook: Notebook = { id: 12, name: '金融学复习', parent: null, position: 0 };

function note(id: number, title: string, content: string, tags: string[] = []): Note {
  return {
    id,
    title,
    content,
    tags,
    notebook: notebook.id,
    version: 1,
    is_favorite: false,
    deleted_at: null,
    updated_at: '2026-12-10T00:00:00Z',
    backlinks: [],
  };
}

const pitfall = note(101, '贴现率单位', '务必把年利率和计息周期换算到同一频率。', ['auto-captured', '防坑口诀']);
const analogy = note(102, '贴现像给时间定价', '未来收款像延期交货，要考虑等待时间。', ['auto-captured', '顿悟比喻']);
const rescue = note(103, '现值公式视频', '从 2:15 回看付息频率。', ['auto-captured', '视频救场']);
const takeaway = note(104, '期限与现值的关系', '比较期限前先固定折现率。', ['auto-captured', '认知卡片']);
const manual = note(105, '手写复习笔记', '周五复习年金。', ['防坑口诀']);
const notes = [pitfall, analogy, rescue, takeaway, manual];

const kit: EmergencyKit = {
  title: '金融学 10 分钟个人防坑急救包',
  estimated_minutes: 8,
  stats: { pitfall_count: 2, analogy_count: 1, rescue_count: 0 },
  sections: [
    { id: 'pitfalls', heading: '我的防坑口诀', items: [
      { id: 'p1', title: pitfall.title, body: pitfall.content, source_note_id: pitfall.id },
      { id: 'p2', title: takeaway.title, body: takeaway.content, source_note_id: takeaway.id },
    ] },
    { id: 'analogies', heading: '我的顿悟比喻', items: [
      { id: 'a1', title: analogy.title, body: analogy.content, source_note_id: analogy.id },
    ] },
    { id: 'self_checks', heading: '自检快问', items: [
      { id: 'q1', question: '按半年付息时用什么利率？', answer: '使用半年期利率。' },
    ] },
  ],
  markdown: '# 金融学 10 分钟个人防坑急救包\n\n务必统一利率和计息周期。\n',
};

function NotesLayout() {
  const [toolbarHost, setToolbarHost] = useState<HTMLDivElement | null>(null);
  return <><div ref={setToolbarHost} /><Outlet context={{ toolbarHost }} /></>;
}

function renderNotes() {
  const router = createMemoryRouter([{
    element: <NotesLayout />,
    children: [{ path: '/notes/:id?', element: <NotesPage /> }],
  }], { initialEntries: ['/notes'] });
  render(<RouterProvider router={router} />);
  return router;
}

beforeEach(() => {
  vi.resetAllMocks();
  setLocale('zh-CN');
  api.notebooks.mockResolvedValue([notebook]);
  api.tags.mockResolvedValue([]);
  api.list.mockImplementation(async (params: Record<string, string>) => notes.filter(item => (
    (!params.notebook || String(item.notebook) === params.notebook)
    && (!params.tag || item.tags.includes(params.tag))
  )));
  api.get.mockImplementation(async (id: number) => notes.find(item => item.id === id));
});

afterEach(cleanup);

describe('自动防坑档案', () => {
  it('筛选自动记录和记录类型，并能打开匹配的笔记编辑', async () => {
    const router = renderNotes();
    expect(await screen.findByText(manual.title)).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: /自动防坑档案/ }));
    await waitFor(() => expect(api.list).toHaveBeenCalledWith(
      expect.objectContaining({ tag: 'auto-captured' }), expect.any(AbortSignal),
    ));
    const main = within(screen.getByRole('main'));
    const captured = [pitfall, analogy, rescue, takeaway];
    for (const item of captured) {
      expect(await main.findByRole('button', { name: item.title })).toBeTruthy();
    }
    expect(main.queryByText(manual.title)).toBeNull();
    expect(main.queryByRole('textbox', { name: '笔记编辑器' })).toBeNull();

    for (const [filter, selected] of [
      ['防坑口诀', pitfall],
      ['顿悟比喻', analogy],
      ['视频救场', rescue],
    ] as const) {
      fireEvent.click(main.getByRole('button', { name: filter }));
      expect(await main.findByRole('button', { name: selected.title })).toBeTruthy();
      for (const other of notes.filter(item => item !== selected)) {
        expect(main.queryByText(other.title)).toBeNull();
      }
    }

    fireEvent.click(main.getByRole('button', { name: '全部' }));
    expect(await main.findByRole('button', { name: takeaway.title })).toBeTruthy();
    fireEvent.click(main.getByRole('button', { name: rescue.title }));
    const editor = await screen.findByRole<HTMLTextAreaElement>('textbox', { name: '笔记编辑器' });
    expect(editor.value).toBe(rescue.content);
    expect(router.state.location.pathname).toBe(`/notes/${rescue.id}`);
  });
});

describe('10 分钟专属防坑急救包', () => {
  it('从工具栏按当前笔记本和场景生成，完成自测并保存原始 Markdown', async () => {
    api.generateEmergencyKit.mockResolvedValue(kit);
    api.create.mockResolvedValue(note(201, kit.title, kit.markdown));
    renderNotes();

    fireEvent.click(await screen.findByRole('button', { name: notebook.name }));
    fireEvent.click(screen.getByRole('button', { name: /生成我的 10 分钟急救包/ }));
    const dialog = within(await screen.findByRole('dialog', { name: /10 分钟专属防坑急救包/ }));
    expect(dialog.getByRole<HTMLSelectElement>('combobox', { name: '生成范围' }).value).toBe('notebook');
    fireEvent.change(dialog.getByRole('combobox', { name: '使用场景' }), { target: { value: 'interview' } });
    fireEvent.click(dialog.getByRole('button', { name: '生成急救包' }));

    expect(await dialog.findByText(kit.title)).toBeTruthy();
    expect(api.generateEmergencyKit).toHaveBeenCalledExactlyOnceWith(
      { notebook_id: notebook.id, focus: 'interview' }, expect.any(AbortSignal),
    );
    expect(dialog.getByText(/已掌握\s*0\s*\/\s*2/)).toBeTruthy();
    const progress = dialog.getByRole<HTMLProgressElement>('progressbar');
    expect(progress.value).toBe(0);
    const [first] = dialog.getAllByRole<HTMLInputElement>('checkbox', { name: /这条我稳了/ });
    fireEvent.click(first);
    expect(first.checked).toBe(true);
    expect(progress.value).toBe(1);
    expect(dialog.getByText(/已掌握\s*1\s*\/\s*2/)).toBeTruthy();

    const question = dialog.getByText('按半年付息时用什么利率？');
    const disclosure = question.closest('details');
    expect(disclosure?.open).toBe(false);
    fireEvent.click(question);
    expect(disclosure?.open).toBe(true);
    expect(dialog.getByText('使用半年期利率。')).toBeTruthy();

    fireEvent.click(dialog.getByRole('button', { name: /存为永久笔记/ }));
    await waitFor(() => expect(api.create).toHaveBeenCalledExactlyOnceWith(
      notebook.id, expect.objectContaining({ title: kit.title, content: kit.markdown }),
    ));
    expect(await dialog.findByRole('button', { name: /已保存为永久笔记/ })).toBeTruthy();
  });

  it('在全库没有个人记录时展示空态，且不提供保存和导出', async () => {
    const message = '还没有可生成急救包的个人记录。';
    api.generateEmergencyKit.mockResolvedValue({ empty: true, message });
    renderNotes();

    fireEvent.click(screen.getByRole('button', { name: /生成我的 10 分钟急救包/ }));
    const dialog = within(await screen.findByRole('dialog', { name: /10 分钟专属防坑急救包/ }));
    fireEvent.click(dialog.getByRole('button', { name: '生成急救包' }));

    expect(await dialog.findByText(message)).toBeTruthy();
    expect(api.generateEmergencyKit).toHaveBeenCalledExactlyOnceWith({ focus: 'exam' }, expect.any(AbortSignal));
    expect(dialog.queryByRole('button', { name: /存为永久笔记|导出 Markdown/ })).toBeNull();
  });
});
