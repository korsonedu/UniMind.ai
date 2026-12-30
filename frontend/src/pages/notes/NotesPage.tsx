import { useNoteFiles } from './useNoteFiles';
import { NoteSaveStatus } from './NoteSaveStatus';
import { SearchClear } from '@/components/ui/search-clear';
import { clearSearchOnEscape } from '@/components/ui/search-clear-keyboard';
import { isNativeOffline, subscribeOffline } from '@/lib/offlineSession';
import { getLocale, t, useLocale } from '@/i18n';
import { SelectField, SelectOption } from '@/components/ui/select';
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuSub, DropdownMenuSubContent, DropdownMenuSubTrigger, DropdownMenuTrigger } from '@/components/ui/dropdown-menu';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';
import { useIsMobile } from '@/lib/useIsMobile';
import { CitationLines } from '@/components/CitationLines';
import { citationLine } from '@/lib/utils';
import { WorkspaceSidebar, useWorkspaceSidebarHost } from '@/components/WorkspaceSidebar';
import { WorkspaceToolbar } from '@/components/WorkspaceToolbar';
import { RightSidebarLayoutContext } from '@/components/WorkspaceContext';
import { useCallback, useContext, useEffect, useId, useLayoutEffect, useRef, useState } from 'react';
import { useBlocker, useLocation, useNavigate, useParams } from 'react-router-dom';
import { toast } from 'sonner';
import { Sparkle, Eye, EyeSlash, FilePlus, FolderPlus, Notebook as NotebookIcon, MagnifyingGlass, ArrowClockwise, ArrowCounterClockwise, ClockCounterClockwise, DownloadSimple, Export, Folders, FunnelX, NotePencil, PencilSimple, Stack, Star, Trash, SidebarSimple, DotsThree, Plus, CaretDown, X } from '@phosphor-icons/react';
import { notesApi, notebookPath, type Note, type Notebook } from '@/lib/notes';
import { cacheNote, cacheNotebooks, cacheNotes, cacheTags, flushOfflineOutbox, getCachedNote, loadOfflineCache, offlineCacheSupported } from '@/lib/offlineData';
import { useAuthStore } from '@/store/useAuthStore';
import { NoteHistory } from './NoteHistory';
import NoteEditor from './NoteEditor';
import NoteAISettings from './NoteAISettings';
import { ContextMenu, ContextMenuTrigger, ContextMenuContent, ContextMenuItem, ContextMenuSeparator, ContextMenuSub, ContextMenuSubTrigger, ContextMenuSubContent } from '@/components/ui/context-menu';
import { Collapse } from '@/components/ui/collapse';
import { InlineUndoBar } from '@/components/ui/inline-undo-bar';
import { WorkspaceTrail, type TrailCrumb } from '@/components/WorkspaceTrail';
import { captureRectsByKey, playFlipFromSnapshot } from '@/lib/motion';
import NoteDialog, { type NoteDialogOptions } from './NoteDialog';
import { useNoteSave } from './useNoteSave';
import '@/styles/notes.css';

const quickViews = [
  ['all', '全部', Stack],
  ['recent', '最近', ClockCounterClockwise],
  ['favorite', '收藏', Star],
  ['trash', '回收站', Trash],
] as const;
type NotesView = typeof quickViews[number][0];

function filterCachedNotes(notes: Note[], filters: { query: string; folder: string; tag: string; view: string }) {
  return notes.filter(note => {
    if (filters.view === 'trash' ? !note.deleted_at : note.deleted_at) return false;
    if (filters.view === 'favorite' && !note.is_favorite) return false;
    if (filters.folder && filters.folder !== 'unfiled' && String(note.notebook) !== filters.folder) return false;
    if (filters.folder === 'unfiled' && note.notebook !== null) return false;
    if (filters.tag && !note.tags.includes(filters.tag)) return false;
    if (filters.query) {
      const haystack = `${note.title}\n${note.content}`.toLowerCase();
      if (!haystack.includes(filters.query.toLowerCase())) return false;
    }
    return true;
  });
}

function formatNoteTimestamp(iso: string) {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '';
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

function notebookAncestors(id: number | null, notebooks: Notebook[]): Notebook[] {
  const chain: Notebook[] = [];
  const seen = new Set<number>();
  let current = id;
  while (current !== null && !seen.has(current)) {
    seen.add(current);
    const item = notebooks.find(book => book.id === current);
    if (!item) break;
    chain.unshift(item);
    current = item.parent;
  }
  return chain;
}

export default function NotesPage() {
  useLocale();
  const { id } = useParams();
  const location = useLocation();
  const params = new URLSearchParams(location.search);
  const createOnOpen = params.get('new') === '1';
  const citedLine = citationLine(params.get('line'));
  const citedVersion = citationLine(params.get('version'));
  const navigate = useNavigate();
  const isPhone = useIsMobile();
  const desktopSidebar = useWorkspaceSidebarHost();
  const useUnifiedSidebar = Boolean(desktopSidebar?.enabled && !isPhone);
  const filtersId = useId();
  const [filtersOpen, setFiltersOpen] = useState(false);
  const [phoneSearchOpen, setPhoneSearchOpen] = useState(false);
  const phoneSearchInputRef = useRef<HTMLInputElement>(null);
  const userId = useAuthStore(state => state.user?.id);
  const [offlineMode, setOfflineMode] = useState(false);
  const [dialog, setDialog] = useState<NoteDialogOptions | null>(null);
  const [notebooks, setNotebooks] = useState<Notebook[]>([]);
  const [items, setItems] = useState<Note[]>([]);
  const [tags, setTags] = useState<{ id: number; name: string }[]>([]);
  const [query, setQuery] = useState('');
  const [folder, setFolder] = useState('');
  const [tag, setTag] = useState('');
  const [view, setView] = useState<NotesView>('all');
  const [mobileView, setMobileView] = useState<'directory' | 'editor'>(id ? 'editor' : 'directory');
  const [refresh, setRefresh] = useState(0);
  const [loading, setLoading] = useState(!!id);
  const [listLoading, setListLoading] = useState(true);
  const [pageError, setPageError] = useState('');
  const [listError, setListError] = useState('');
  const [busy, setBusy] = useState(false);
  const [directoryHidden, setDirectoryHidden] = useState(false);
  const { fullscreen: rightSidebarFullscreen, exitFullscreen } = useContext(RightSidebarLayoutContext);
  const [collapsed, setCollapsed] = useState<Set<number>>(new Set());
  const mounted = useRef(true);
  const notesListRef = useRef<HTMLDivElement>(null);
  const [highlightedNote, setHighlightedNote] = useState<number>();
  const listFlipSnapshotRef = useRef<Map<string, DOMRect> | null>(null);
  const [undoNote, setUndoNote] = useState<{ note: Note; index: number; wasActive: boolean } | null>(null);
  const undoTimerRef = useRef<number | null>(null);
  const clearUndoTimer = useCallback(() => {
    if (undoTimerRef.current !== null) {
      window.clearTimeout(undoTimerRef.current);
      undoTimerRef.current = null;
    }
  }, []);
  const captureListFlipSnapshot = useCallback(() => {
    listFlipSnapshotRef.current = captureRectsByKey(notesListRef.current, '[data-note-row-id]', 'data-note-row-id');
  }, []);
  const onSaved = useCallback((saved: Note) => {
    setItems(previous => previous.map(item => item.id === saved.id ? saved : item));
    setTags(previous => [...previous, ...saved.tags.filter(name => !previous.some(tag => tag.name === name)).map((name, index) => ({ id: -Date.now() - index, name }))]);
  }, []);
  const { note: savedNote, documentKey, dirty, status, error, load, change, flush, syncSaved } = useNoteSave(onSaved);
  const note = id ? savedNote : null;
  const onFileChanged = useCallback((saved: Note) => {
    onSaved(saved);
    if (saved.id === note?.id) load(saved);
  }, [onSaved, note?.id, load]);
  const files = useNoteFiles(userId, items, note, dirty || busy || loading, onFileChanged);
  const blocker = useBlocker(dirty || busy);
  const blocking = useRef(false);
  useEffect(() => {
    if (busy || blocker.state !== 'blocked' || blocking.current) return;
    blocking.current = true;
    void flush().then(() => blocker.proceed()).catch(() => blocker.reset()).finally(() => { blocking.current = false; });
  }, [blocker, busy, flush]);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
  const reload = useCallback(() => setRefresh(value => value + 1), []);
  useEffect(() => {
    let active = true;
    if ((!navigator.onLine || isNativeOffline()) && userId && offlineCacheSupported()) {
      void loadOfflineCache(userId).then(cached => {
        if (!active) return;
        // The cache is already on disk; applying it after the async read is the offline path.
        if (cached) { setNotebooks(cached.notebooks); setTags(cached.tags); setOfflineMode(true); setListError(''); }
        else setListError(t('离线，且没有本地缓存。'));
      });
      return () => { active = false; };
    }
    void Promise.all([notesApi.notebooks(), notesApi.tags()]).then(([books, labels]) => {
      if (!active) return;
      setNotebooks(books); setTags(labels); setOfflineMode(false);
      if (userId) { void cacheNotebooks(userId, books); void cacheTags(userId, labels); }
    }).catch(async () => {
      if (!active) return;
      const cached = userId ? await loadOfflineCache(userId) : null;
      if (!active) return;
      if (cached) { setNotebooks(cached.notebooks); setTags(cached.tags); setOfflineMode(true); setListError(''); }
      else setListError(t('笔记目录加载失败，请刷新重试。'));
    });
    return () => { active = false; };
  }, [refresh, userId]);
  useEffect(() => {
    if (!userId || !offlineCacheSupported()) return;
    let active = true;
    const sync = async () => {
      if (!navigator.onLine || isNativeOffline()) return;
      try {
        await window.unimindDesktop?.syncIdentity();
        if (!active) return;
        const result = await flushOfflineOutbox(userId);
        if (!active) return;
        if (result.cacheError) toast.error(t('本地缓存更新失败，请保持页面打开后重试。'));
        if (result.synced || result.conflicts) {
          result.notes.forEach(syncSaved);
          if (result.conflicts) toast.info(t('{0} 条离线修改已保存为副本。', { 0: result.conflicts }));
          reload();
        }
      } catch { /* keep queued for the next online event */ }
    };
    void sync();
    const reconnect = () => {
      if (!navigator.onLine || isNativeOffline()) return;
      reload();
      void sync();
    };
    window.addEventListener('online', reconnect);
    const unsubscribe = subscribeOffline(reconnect);
    return () => { active = false; window.removeEventListener('online', reconnect); unsubscribe(); };
  }, [userId, reload, syncSaved]);
  const listTag = tag;
  const listFilterKey = JSON.stringify([query, folder, listTag, view]);
  const [previousFilterKey, setPreviousFilterKey] = useState(listFilterKey);
  if (previousFilterKey !== listFilterKey) {
    setPreviousFilterKey(listFilterKey);
    if (undoNote) setUndoNote(null);
  }
  const listKey = JSON.stringify([query, folder, listTag, view, refresh]);
  const [previousListKey, setPreviousListKey] = useState(listKey);
  if (previousListKey !== listKey) {
    setPreviousListKey(listKey); setListLoading(true); setListError('');
  }
  useEffect(() => {
    const controller = new AbortController();
    if ((!navigator.onLine || isNativeOffline()) && userId && offlineCacheSupported()) {
      void loadOfflineCache(userId).then(cached => {
        if (controller.signal.aborted) return;
        // The cache is already on disk; applying it after the async read is the offline path.
        if (cached) { setItems(filterCachedNotes(cached.notes, { query, folder, tag: listTag, view })); setOfflineMode(true); setListError(''); }
        else setListError(t('离线，且没有本地缓存。'));
      }).finally(() => { if (!controller.signal.aborted) setListLoading(false); });
      return () => controller.abort();
    }
    const timer = setTimeout(() => {
      const params: Record<string, string> = {};
      if (query) params.q = query;
      if (folder) params.notebook = folder;
      if (listTag) params.tag = listTag;
      if (view === 'favorite') params.favorite = '1';
      if (view === 'trash') params.trash = '1';
      void notesApi.list(params, controller.signal).then(result => {
        if (controller.signal.aborted) return;
        setItems(result); setOfflineMode(false); setListError('');
        if (userId) void cacheNotes(userId, result, !query && !folder && !listTag && view === 'all');
      }).catch(async () => {
        if (controller.signal.aborted) return;
        const cached = userId ? await loadOfflineCache(userId) : null;
        if (controller.signal.aborted) return;
        if (cached) { setItems(filterCachedNotes(cached.notes, { query, folder, tag: listTag, view })); setOfflineMode(true); setListError(''); }
        else setListError(t('搜索失败，请重试。'));
      }).finally(() => { if (!controller.signal.aborted) setListLoading(false); });
    }, query ? 220 : 0);
    return () => { clearTimeout(timer); controller.abort(); };
  }, [query, folder, listTag, view, refresh, userId]);
  const [previousId, setPreviousId] = useState(id);
  if (previousId !== id) {
    setPreviousId(id); setDialog(null); setPageError(''); setLoading(!!id);
    setMobileView(id ? 'editor' : 'directory');
  }
  useEffect(() => {
    if (!id) return;
    const controller = new AbortController();
    if ((!navigator.onLine || isNativeOffline()) && userId && offlineCacheSupported()) {
      void getCachedNote(userId, Number(id)).then(cached => {
        if (controller.signal.aborted) return;
        // The cache is already on disk; applying it after the async read is the offline path.
        if (cached) { load(cached); setOfflineMode(true); }
        else { load(null); setPageError(t('离线，且没有本地缓存。')); }
      }).finally(() => { if (!controller.signal.aborted) setLoading(false); });
      return () => controller.abort();
    }
    void notesApi.get(Number(id), controller.signal).then(async result => {
      if (controller.signal.aborted) return;
      const cached = userId ? await loadOfflineCache(userId) : null;
      if (controller.signal.aborted) return;
      const pending = cached?.outbox.find(entry => entry.noteId === result.id);
      const local = cached?.notes.find(note => note.id === result.id);
      if (pending) result = { ...result, ...pending.draft, version: pending.baseVersion };
      else if (local && local.version > result.version) result = local;
      load(result);
      if (userId) void cacheNote(userId, result);
    }).catch(async () => {
      if (controller.signal.aborted) return;
      const cached = userId ? await getCachedNote(userId, Number(id)) : null;
      if (controller.signal.aborted) return;
      if (cached) { load(cached); setOfflineMode(true); }
      else { load(null); setPageError(t('笔记不存在、不可访问或加载失败。')); }
    }).finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [id, load, userId]);
  const run = async (work: () => Promise<void>) => {
    if (busy || blocker.state !== 'unblocked') return;
    if (offlineMode) { toast.error(t('离线时暂不支持新建、删除或移动笔记，请联网后重试。')); return; }
    setBusy(true);
    try { await flush(); await work(); } catch (cause) { toast.error(cause instanceof Error ? cause.message : t('操作失败，请重试。')); } finally { if (mounted.current) setBusy(false); }
  };
  const open = (target: number) => { navigate(`/notes/${target}`); setMobileView('editor'); };
  const createNote = () => void run(async () => {
    const noteText = createOnOpen ? location.state?.noteText : undefined;
    const created = await notesApi.create(folder && folder !== 'unfiled' ? Number(folder) : null,
      typeof noteText === 'string' ? { content: noteText } : undefined);
    setView('all'); reload(); navigate(`/notes/${created.id}`, { replace: createOnOpen }); setMobileView('editor');
  });
  const createNoteRef = useRef(createNote);
  useLayoutEffect(() => { createNoteRef.current = createNote; });
  const newNoteRequested = useRef<string>(null);
  useEffect(() => {
    if (!createOnOpen || newNoteRequested.current === location.key || id) return;
    const timer = window.setTimeout(() => {
      newNoteRequested.current = location.key;
      if (!navigator.onLine) { toast.error(t('离线时暂不能新建笔记，请联网后重试。')); return; }
      createNoteRef.current();
    }, 0);
    return () => window.clearTimeout(timer);
  }, [id, createOnOpen, location.key]);
  const createNotebook = () => setDialog({ title: t('新建笔记本'), initialValue: '', confirmText: t('创建'), onConfirm: name => void run(async () => {
    const book = await notesApi.createNotebook(name, folder && folder !== 'unfiled' ? Number(folder) : null);
    setFolder(String(book.id)); setView('all'); reload();
  }) });
  const selectedNotebook = notebooks.find(book => String(book.id) === folder);
  const changeNotebook = async (patch: Partial<Notebook>) => {
    if (selectedNotebook) await notesApi.updateNotebook(selectedNotebook.id, patch);
    reload();
  };
  const updateNote = (target: Note, patch: Partial<Note>) => void run(async () => {
    const current = await notesApi.get(target.id);
    const updated = await notesApi.save({ ...current, ...patch });
    captureListFlipSnapshot();
    onSaved(updated);
    if (patch.notebook !== undefined && updated.notebook !== current.notebook) {
      if (folder) setFolder(updated.notebook === null ? 'unfiled' : String(updated.notebook));
      setHighlightedNote(updated.id);
    }
    if (note?.id === updated.id) load(updated);
    if (userId) void cacheNote(userId, updated);
    reload();
  });
  useEffect(() => {
    clearUndoTimer();
    if (!undoNote) return;
    undoTimerRef.current = window.setTimeout(() => {
      undoTimerRef.current = null;
      captureListFlipSnapshot();
      setUndoNote(null);
    }, 5000);
    return clearUndoTimer;
  }, [undoNote, clearUndoTimer, captureListFlipSnapshot]);
  useLayoutEffect(() => {
    const snapshot = listFlipSnapshotRef.current;
    if (!snapshot) return;
    listFlipSnapshotRef.current = null;
    playFlipFromSnapshot(notesListRef.current, '[data-note-row-id]', 'data-note-row-id', snapshot);
  }, [items, undoNote]);
  useEffect(() => {
    if (highlightedNote === undefined || listLoading) return;
    const row = notesListRef.current?.querySelector<HTMLElement>(`[data-note-row-id="${highlightedNote}"]`);
    row?.scrollIntoView?.({ block: 'nearest' });
    const timer = window.setTimeout(() => setHighlightedNote(undefined), 850);
    return () => window.clearTimeout(timer);
  }, [highlightedNote, listLoading]);
  const restoreNote = (target: Note) => void run(async () => {
    const restored = await notesApi.restore(target.id);
    captureListFlipSnapshot();
    if (note?.id === target.id) load(restored);
    setView('all');
    setHighlightedNote(restored.id);
    reload();
  });
  const handleDismissUndoNote = () => {
    clearUndoTimer();
    captureListFlipSnapshot();
    setUndoNote(null);
  };
  const handleUndoNote = () => {
    if (!undoNote) return;
    const pending = undoNote;
    clearUndoTimer();
    void run(async () => {
      const restored = await notesApi.restore(pending.note.id);
      if (!mounted.current) return;
      captureListFlipSnapshot();
      setUndoNote(null);
      setItems(prev => (prev.some(item => item.id === restored.id)
        ? prev.map(item => (item.id === restored.id ? restored : item))
        : [restored, ...prev]));
      if (pending.wasActive && !id) {
        load(restored);
        navigate(`/notes/${restored.id}`);
      }
    });
  };
  const removeNote = (target = note) => {
    if (!target) return;
    const permanent = !!target.deleted_at;
    if (permanent) {
      setDialog({ title: t('永久删除笔记？'), description: t('删除后无法恢复。'), confirmText: t('永久删除'), destructive: true, onConfirm: () => void run(async () => {
        await notesApi.remove(target.id, true);
        if (target.id === note?.id) { load(null); navigate('/notes'); setMobileView('directory'); }
        reload();
      }) });
      return;
    }
    const slotIndex = orderedItems.findIndex(item => item.id === target.id);
    const wasActive = target.id === note?.id;
    void run(async () => {
      clearUndoTimer();
      await notesApi.remove(target.id, false);
      if (!mounted.current) return;
      captureListFlipSnapshot();
      setItems(prev => prev.filter(item => item.id !== target.id));
      setUndoNote({ note: target, index: slotIndex >= 0 ? slotIndex : 0, wasActive });
      if (wasActive) { load(null); navigate('/notes'); setMobileView('directory'); }
    });
  };
  const downloadLocal = () => {
    if (!note) return;
    const url = URL.createObjectURL(new Blob([`# ${note.title}\n\n${note.content}`], { type: 'text/markdown;charset=utf-8' }));
    const anchor = document.createElement('a'); anchor.href = url; anchor.download = `note-${note.id}-local.md`; anchor.click(); setTimeout(() => URL.revokeObjectURL(url), 1000);
  };
  const descendants = (target: number, candidate: Notebook): boolean => {
    let parent: Notebook | undefined = candidate;
    while (parent) { if (parent.id === target) return true; parent = notebooks.find(book => book.id === parent?.parent); }
    return false;
  };
  const tree = (parent: number | null, depth = 0): React.ReactNode => notebooks.filter(book => book.parent === parent).map(book => <div key={book.id}>
    <div className={`notes-tree-row ${folder === String(book.id) ? 'is-active' : ''}`} style={{ paddingLeft: `${depth * 14}px` }}>
      <button aria-label={`${collapsed.has(book.id) ? t('展开') : t('折叠')} ${book.name}`} className="notes-tree-toggle" onClick={() => setCollapsed(old => { const next = new Set(old); if (next.has(book.id)) next.delete(book.id); else next.add(book.id); return next; })}>{notebooks.some(child => child.parent === book.id) ? collapsed.has(book.id) ? '›' : '⌄' : '·'}</button>
      <button onClick={() => { setFolder(String(book.id)); if (view === 'trash') setView('all'); }}><NotebookIcon size={15} /><span>{book.name}</span></button>
    </div>{notebooks.some(child => child.parent === book.id) && <Collapse open={!collapsed.has(book.id)}><div>{tree(book.id, depth + 1)}</div></Collapse>}
  </div>);
  const orderedItems = [...items].sort((a, b) => b.updated_at.localeCompare(a.updated_at));
  const hasFilters = Boolean(folder || tag || view !== 'all');
  const phoneDirectoryLabel = view === 'trash'
    ? t('回收站')
    : view === 'favorite'
      ? t('收藏')
      : view === 'recent'
        ? t('最近')
          : folder === 'unfiled'
            ? t('未分类')
            : selectedNotebook?.name || t('笔记');
  const [history, setHistory] = useState<{ id: number; versions: Awaited<ReturnType<typeof notesApi.history>> }>();
  type NoteActionKind = 'revise' | 'privacy' | 'history' | 'export' | 'restore' | 'remove';
  const handleNoteAction = (kind: NoteActionKind) => {
    if (!note) return;
    if (kind === 'history') void run(async () => setHistory({ id: note.id, versions: await notesApi.history(note.id) }));
    else if (kind === 'revise') setDialog({
      title: t('让小宇修改正文'), initialValue: '', confirmText: t('修改并保存'),
      description: t('输入修改要求。小宇将读取这篇笔记并直接保存，原文可从版本历史恢复。'),
      onConfirm: instruction => void run(async () => {
        const current = await notesApi.get(note.id);
        if (current.content !== note.content) throw new Error(t('笔记已更新，请重新打开。'));
        const saved = await notesApi.revise(note.id, instruction, current.version);
        onSaved(saved);
        load(saved);
        if (userId) void cacheNote(userId, saved);
        setHistory({ id: saved.id, versions: await notesApi.history(saved.id) });
      }),
    });
    else if (kind === 'privacy') void run(async () => {
      const current = await notesApi.get(note.id);
      const saved = await notesApi.excludeFromAI(note.id, !note.exclude_from_ai, current.version);
      onSaved(saved);
      load(saved);
      toast.success(saved.exclude_from_ai ? t('已停止引用这篇笔记，保留原有对话。') : t('已允许引用这篇笔记。'));
    });
    else if (kind === 'export') void run(() => notesApi.export('items', note.id));
    else if (kind === 'restore') restoreNote(note);
    else removeNote();
  };
  const noteActions: { kind: NoteActionKind; label: string; icon: typeof Export; danger: boolean }[] = note && !pageError ? [
    ...(!note.deleted_at ? [{ kind: 'history' as const, label: t('版本历史'), icon: ClockCounterClockwise, danger: false }] : []),
    ...(!note.deleted_at && !note.exclude_from_ai && note.content.trim() ? [{ kind: 'revise' as const, label: t('让小宇修改正文'), icon: Sparkle, danger: false }] : []),
    ...(!note.deleted_at ? [{ kind: 'privacy' as const, label: note.exclude_from_ai ? t('允许小宇引用这篇笔记') : t('让小宇不再引用这篇笔记'), icon: note.exclude_from_ai ? Eye : EyeSlash, danger: false }] : []),
    { kind: 'export', label: t('导出笔记'), icon: Export, danger: false },
    ...(note.deleted_at ? [{ kind: 'restore' as const, label: t('恢复笔记'), icon: ArrowCounterClockwise, danger: false }] : []),
    { kind: 'remove', label: note.deleted_at ? t('永久删除') : t('移入回收站'), icon: Trash, danger: true },
  ] : [];
  const renderCardMenuItems = (item: Note) => (
    <>
      <DropdownMenuItem disabled={busy} onSelect={() => open(item.id)}><NotePencil size={15} />{t('打开笔记')}</DropdownMenuItem>
      {!item.deleted_at && <>
        <DropdownMenuItem disabled={busy || offlineMode} onSelect={() => setDialog({ title: t('笔记名称'), initialValue: item.title, onConfirm: title => updateNote(item, { title }) })}><PencilSimple size={15} />{t('重命名')}</DropdownMenuItem>
        <DropdownMenuItem disabled={busy || offlineMode} onSelect={() => updateNote(item, { is_favorite: !item.is_favorite })}><Star size={15} weight={item.is_favorite ? 'fill' : 'regular'} />{item.is_favorite ? t('取消收藏') : t('收藏')}</DropdownMenuItem>
        {notebooks.length > 0 && (
          <DropdownMenuSub>
            <DropdownMenuSubTrigger disabled={busy || offlineMode}><Folders size={15} className="mr-2" />{t('移动到笔记本')}</DropdownMenuSubTrigger>
            <DropdownMenuSubContent className="um-native-menu">
              <DropdownMenuItem disabled={item.notebook === null} onSelect={() => updateNote(item, { notebook: null })}>{t('未分类')}</DropdownMenuItem>
              {notebooks.map(book => <DropdownMenuItem key={book.id} disabled={item.notebook === book.id} onSelect={() => updateNote(item, { notebook: book.id })}>{notebookPath(book.id, notebooks)}</DropdownMenuItem>)}
            </DropdownMenuSubContent>
          </DropdownMenuSub>
        )}
      </>}
      <DropdownMenuItem disabled={busy || offlineMode} onSelect={() => void run(() => notesApi.export('items', item.id))}><Export size={15} />{t('导出笔记')}</DropdownMenuItem>
      {item.deleted_at && <DropdownMenuItem disabled={busy || offlineMode} onSelect={() => restoreNote(item)}><ArrowCounterClockwise size={15} />{t('恢复笔记')}</DropdownMenuItem>}
      <DropdownMenuSeparator />
      <DropdownMenuItem disabled={busy || offlineMode} className="notes-danger" onSelect={() => removeNote(item)}><Trash size={15} />{item.deleted_at ? t('永久删除') : t('移入回收站')}</DropdownMenuItem>
    </>
  );
  const trailCrumbs: TrailCrumb[] = [{ label: t('笔记'), to: '/notes' }];
  if (note) {
    const ancestors = notebookAncestors(note.notebook, notebooks);
    if (ancestors.length > 0) {
      ancestors.forEach(book => {
        trailCrumbs.push({
          label: book.name,
          onClick: () => {
            setFolder(String(book.id));
            if (view === 'trash') setView('all');
          },
        });
      });
    } else {
      trailCrumbs.push({
        label: t('未分类'),
        onClick: () => {
          setFolder('unfiled');
          if (view === 'trash') setView('all');
        },
      });
    }
  }
  const undoBarElement = undoNote ? (
    <InlineUndoBar
      key={`undo-${undoNote.note.id}`}
      message={t('已移入回收站：{0}', { 0: undoNote.note.title || t('未命名笔记') })}
      durationMs={5000}
      onUndo={handleUndoNote}
      onDismiss={handleDismissUndoNote}
      className="my-1.5"
    />
  ) : null;
  const renderNoteRow = (item: Note) => (isPhone ? (
    <article key={item.id} data-note-row-id={String(item.id)} data-motion-highlight={highlightedNote === item.id && !listLoading || undefined} className={`notes-phone-card um-m-card${item.id === note?.id ? ' is-active' : ''}`}>
      <div className="notes-phone-card-head">
        <time className="notes-phone-card-time" dateTime={item.updated_at}>
          {formatNoteTimestamp(item.updated_at)}
          {item.notebook !== null && <span className="notes-phone-card-book"> · {notebookPath(item.notebook, notebooks)}</span>}
          {item.is_favorite && <Star size={12} weight="fill" className="notes-phone-card-star" aria-label={t('收藏')} />}
        </time>
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <button type="button" className="notes-phone-card-more" aria-label={t('笔记操作')} disabled={busy}><DotsThree size={18} weight="bold" /></button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end" className="notes-phone-action-menu um-native-menu">{renderCardMenuItems(item)}</DropdownMenuContent>
        </DropdownMenu>
      </div>
      <button type="button" className="notes-phone-card-body" onClick={() => open(item.id)}>
        {item.title && <strong>{item.title}</strong>}
        <p>{item.content.replace(/[#*`>[\]]/g, '').trim() || t('还没有正文')}</p>
        {item.tags.length > 0 && (
          <div className="notes-phone-card-tags">
            {item.tags.slice(0, 4).map(label => <span key={label}>#{label}</span>)}
          </div>
        )}
      </button>
    </article>
  ) : (
    <ContextMenu key={item.id}>
      <ContextMenuTrigger asChild><button data-note-row-id={String(item.id)} data-motion-highlight={highlightedNote === item.id && !listLoading || undefined} className={item.id === note?.id ? 'is-active' : ''} onClick={() => open(item.id)}><strong>{item.is_favorite && '☆ '}{item.title || t('未命名笔记')}</strong><span>{item.content.replace(/[#*`>[\]]/g, '').slice(0, 60) || t('还没有正文')}</span><small>{new Date(item.updated_at).toLocaleDateString(getLocale())} · {notebookPath(item.notebook, notebooks)}</small></button></ContextMenuTrigger>
      <ContextMenuContent>
        <ContextMenuItem disabled={busy} onSelect={() => open(item.id)}><NotePencil size={16} />{t('打开笔记')}</ContextMenuItem>
        {!item.deleted_at && <>
          <ContextMenuItem disabled={busy || offlineMode} onSelect={() => setDialog({ title: t('笔记名称'), initialValue: item.title, onConfirm: title => updateNote(item, { title }) })}><PencilSimple size={16} />{t('重命名')}</ContextMenuItem>
          <ContextMenuItem disabled={busy || offlineMode} onSelect={() => updateNote(item, { is_favorite: !item.is_favorite })}><Star size={16} />{item.is_favorite ? t('取消收藏') : t('收藏')}</ContextMenuItem>
          <ContextMenuSub><ContextMenuSubTrigger disabled={busy || offlineMode}><Folders size={16} />{t('移动到笔记本')}</ContextMenuSubTrigger><ContextMenuSubContent>
            <ContextMenuItem disabled={item.notebook === null} onSelect={() => updateNote(item, { notebook: null })}>{t('未分类')}</ContextMenuItem>
            {notebooks.map(book => <ContextMenuItem key={book.id} disabled={item.notebook === book.id} onSelect={() => updateNote(item, { notebook: book.id })}>{notebookPath(book.id, notebooks)}</ContextMenuItem>)}
          </ContextMenuSubContent></ContextMenuSub>
        </>}
        <ContextMenuItem disabled={busy || offlineMode} onSelect={() => void run(() => notesApi.export('items', item.id))}><Export size={16} />{t('导出笔记')}</ContextMenuItem>
        {item.deleted_at && <ContextMenuItem disabled={busy || offlineMode} onSelect={() => restoreNote(item)}><ArrowCounterClockwise size={16} />{t('恢复笔记')}</ContextMenuItem>}
        <ContextMenuSeparator />
        <ContextMenuItem disabled={busy || offlineMode} className="text-destructive focus:text-destructive" onSelect={() => removeNote(item)}><Trash size={16} />{item.deleted_at ? t('永久删除') : t('移入回收站')}</ContextMenuItem>
      </ContextMenuContent>
    </ContextMenu>
  ));
  const noteListNodes: React.ReactNode[] = [];
  const undoInsertAt = undoNote ? Math.min(Math.max(undoNote.index, 0), orderedItems.length) : -1;
  orderedItems.forEach((item, idx) => {
    if (undoBarElement && idx === undoInsertAt) noteListNodes.push(undoBarElement);
    noteListNodes.push(renderNoteRow(item));
  });
  if (undoBarElement && undoInsertAt === orderedItems.length) {
    noteListNodes.push(undoBarElement);
  }
  const directory = (
    <aside className="notes-directory" aria-label={t('笔记目录')} inert={(!useUnifiedSidebar && directoryHidden) || undefined}>
      <header className="notes-directory-header"><h1>{t('我的笔记')}</h1><div><button aria-label={t('新建笔记本')} title={t('新建笔记本')} disabled={busy} onClick={createNotebook}><FolderPlus size={20} /></button><button aria-label={t('新建笔记')} title={t('新建笔记')} disabled={busy} onClick={createNote}><FilePlus size={20} /></button></div></header>
      <div className="notes-directory-search-row" data-phone-open={phoneSearchOpen || !!query || undefined}>
        <label className="notes-search"><MagnifyingGlass size={16} /><input ref={phoneSearchInputRef} aria-label={t('搜索全部笔记标题和正文')} placeholder={t('搜索标题、正文')} value={query} onChange={e => setQuery(e.target.value)}
          onKeyDown={event => { clearSearchOnEscape(event, query, () => setQuery('')); }} />
          {!isPhone && <SearchClear value={query} onClear={() => setQuery('')} input={phoneSearchInputRef} />}
          {isPhone && (phoneSearchOpen || query) && <button type="button" className="notes-phone-search-clear" aria-label={t('关闭搜索')} onClick={() => { setQuery(''); setPhoneSearchOpen(false); }}><X size={15} /></button>}</label>
      </div>
      <div id={filtersId} className="notes-directory-filters" hidden={isPhone}>
      <div className="notes-quickviews">
        {quickViews.map(([value, label, Icon]) => (
          <button key={value} type="button" aria-label={t(label)} title={t(label)} aria-pressed={view === value} onClick={() => setView(value)}>
            <Icon size={19} aria-hidden="true" />
          </button>
        ))}
      </div>
      <div className="notes-tree"><button className={`notes-tree-root ${folder === '' ? 'is-active' : ''}`} onClick={() => setFolder('')}>{t('所有笔记本')}</button><button className={`notes-tree-root ${folder === 'unfiled' ? 'is-active' : ''}`} onClick={() => setFolder('unfiled')}>{t('未分类')}</button>{tree(null)}</div>
      {selectedNotebook && <details className="notes-book-actions"><summary>{selectedNotebook.name}</summary><div className="notes-book-toolbar">
        <button aria-label={t('重命名笔记本')} title={t('重命名')} disabled={busy} onClick={() => setDialog({ title: t('笔记本名称'), initialValue: selectedNotebook.name, onConfirm: name => void run(() => changeNotebook({ name })) })}><PencilSimple size={18} /></button>
        <SelectField aria-label={t('移动笔记本到')} value={selectedNotebook.parent ?? ''} disabled={busy} onValueChange={value => void run(() => changeNotebook({ parent: value ? Number(value) : null }))}><SelectOption value="">{t('根目录')}</SelectOption>{notebooks.filter(book => !descendants(selectedNotebook.id, book)).map(book => <SelectOption key={book.id} value={book.id}>{notebookPath(book.id, notebooks)}</SelectOption>)}</SelectField>
        <button aria-label={t('导出笔记本')} title={t('导出 ZIP')} disabled={busy} onClick={() => void run(() => notesApi.export('notebooks', selectedNotebook.id))}><Export size={18} /></button>
        <button aria-label={t('删除笔记本')} title={t('删除笔记本')} className="notes-danger" disabled={busy} onClick={() => setDialog({ title: t('删除笔记本？'), description: t('笔记和子目录移到上一级。'), confirmText: t('删除'), destructive: true, onConfirm: () => void run(async () => { await notesApi.removeNotebook(selectedNotebook.id); setFolder(selectedNotebook.parent ? String(selectedNotebook.parent) : ''); if (note?.notebook === selectedNotebook.id) load(await notesApi.get(note.id)); reload(); }) })}><Trash size={18} /></button>
      </div></details>}
      <div className="notes-filters"><SelectField aria-label={t('按标签筛选')} value={tag} onValueChange={value => setTag(value)}><SelectOption value="">{t('所有标签')}</SelectOption>{tags.map(label => <SelectOption key={label.id} value={label.name}>{label.name}</SelectOption>)}</SelectField></div>
      </div>
      {(query || hasFilters) && (
        <div className="notes-phone-active-bar">
          <span>{tag ? `#${tag}` : phoneDirectoryLabel} · {listLoading ? t('加载中…') : t('{0} 篇', { 0: orderedItems.length })}</span>
          <button type="button" aria-label={t('清除筛选')} title={t('清除筛选')} className="notes-clear-filters" onClick={() => { setQuery(''); setFolder(''); setTag(''); setView('all'); setPhoneSearchOpen(false); }}><FunnelX size={14} />{isPhone && <span>{t('清除筛选')}</span>}</button>
        </div>
      )}
      <div className="notes-list-heading" data-default={!query && !hasFilters && !listLoading || undefined}><span>{view === 'trash' ? t('回收站') : selectedNotebook?.name || t('笔记')}</span><small>{listLoading ? t('加载中…') : t('{0} 篇', { 0: orderedItems.length })}</small></div>
      {files.enabled && <div className="mx-4 mt-1 text-xs text-muted-foreground">
        <button type="button" className="inline-flex items-center gap-1 py-1 hover:text-foreground" onClick={files.open}>
          <Folders size={15} />{t('打开本地笔记目录')}
        </button>
        {files.problem && <p role="status">{t(files.problem)}</p>}
      </div>}
      {offlineMode && <p className="mx-4 mt-2 rounded-lg bg-muted px-3 py-2 text-xs leading-5 text-muted-foreground" role="status">{t('离线模式：显示本地缓存，笔记修改会在联网后同步。')}</p>}
      {listError && <p className="notes-error" role="alert">{listError}<button onClick={reload}>{t('重试')}</button></p>}
      <div ref={notesListRef} className="notes-list" aria-busy={listLoading}>{noteListNodes}{!listLoading && !orderedItems.length && !undoNote && !listError && <p className="notes-empty">{view === 'trash' ? t('回收站是空的。') : t('没有匹配的笔记。')}{view !== 'trash' && <button onClick={createNote}>{t('写一篇新笔记')}</button>}</p>}</div>
      {isPhone && (
        <div className="notes-phone-dock">
          <button type="button" className="notes-phone-fab" disabled={busy} onClick={createNote} aria-label={t('新建笔记')}>
            <Plus size={18} weight="regular" />
            <span>{t('新建一条笔记…')}</span>
          </button>
        </div>
      )}
    </aside>
  );
  return <div className={`notes-workspace notes-page notes-mobile-${mobileView}`} data-directory-hidden={!useUnifiedSidebar && directoryHidden} data-unified-sidebar={useUnifiedSidebar || undefined}>
    <nav className="notes-mobile-tabs" aria-label={t('笔记视图')}><button aria-label={t('目录')} title={t('目录')} aria-pressed={mobileView === 'directory'} onClick={() => { setMobileView('directory'); setDirectoryHidden(false); }}><Folders size={20} /></button><button aria-label={t('笔记')} title={t('笔记')} aria-pressed={mobileView === 'editor'} disabled={!note} onClick={() => { setMobileView('editor'); setDirectoryHidden(true); }}><NotePencil size={20} /></button></nav>
    {useUnifiedSidebar ? <WorkspaceSidebar>{directory}</WorkspaceSidebar> : directory}
    <main className="notes-main" aria-busy={loading}>
      <WorkspaceToolbar className={`notes-note-header${isPhone ? ' notes-phone-toolbar' : ''}`}>
        {isPhone && mobileView === 'directory' ? <>
          <Popover open={filtersOpen} onOpenChange={setFiltersOpen}>
            <PopoverTrigger asChild>
              <button type="button" className="um-mobile-header-title um-m-header-switcher notes-phone-switcher" aria-label={t('筛选笔记')} aria-expanded={filtersOpen}>
                <span>{phoneDirectoryLabel}</span>
                <CaretDown size={13} weight="regular" className="um-m-header-caret" />
              </button>
            </PopoverTrigger>
            <PopoverContent align="start" side="bottom" sideOffset={8} className="um-native-menu notes-phone-filter-popover">
              <div className="notes-phone-filter-views" role="group" aria-label={t('笔记视图')}>
                {quickViews.map(([value, label, Icon]) => (
                  <button key={value} type="button" aria-pressed={view === value} onClick={() => { setView(value); setFiltersOpen(false); }}>
                    <Icon size={15} aria-hidden="true" /><span>{t(label)}</span>
                  </button>
                ))}
              </div>
              <div className="notes-phone-filter-section">
                <div className="notes-phone-filter-section-head">
                  <span>{t('所有笔记本')}</span>
                  <button type="button" disabled={busy} onClick={() => { setFiltersOpen(false); createNotebook(); }}><FolderPlus size={14} />{t('新建笔记本')}</button>
                </div>
                <div className="notes-phone-filter-books">
                  <button type="button" className={folder === '' ? 'is-active' : ''} onClick={() => { setFolder(''); setFiltersOpen(false); }}>{t('所有笔记本')}</button>
                  <button type="button" className={folder === 'unfiled' ? 'is-active' : ''} onClick={() => { setFolder('unfiled'); setFiltersOpen(false); }}>{t('未分类')}</button>
                  {notebooks.map(book => (
                    <button key={book.id} type="button" className={folder === String(book.id) ? 'is-active' : ''} onClick={() => { setFolder(String(book.id)); if (view === 'trash') setView('all'); setFiltersOpen(false); }}>
                      <NotebookIcon size={14} /><span>{notebookPath(book.id, notebooks)}</span>
                    </button>
                  ))}
                </div>
              </div>
              {tags.length > 0 && (
                <div className="notes-phone-filter-section">
                  <div className="notes-phone-filter-section-head"><span>{t('所有标签')}</span></div>
                  <div className="notes-phone-filter-tags">
                    <button type="button" className={!tag ? 'is-active' : ''} onClick={() => { setTag(''); setFiltersOpen(false); }}>{t('全部')}</button>
                    {tags.map(label => (
                      <button key={label.id} type="button" className={tag === label.name ? 'is-active' : ''} onClick={() => { setTag(label.name); setFiltersOpen(false); }}>#{label.name}</button>
                    ))}
                  </div>
                </div>
              )}
            </PopoverContent>
          </Popover>
          <div className="notes-phone-toolbar-actions">
            <button type="button" className="um-agent-icon-button" aria-label={t('搜索笔记')} aria-pressed={phoneSearchOpen} onClick={() => {
              setPhoneSearchOpen(open => {
                const next = !open;
                if (next) window.setTimeout(() => phoneSearchInputRef.current?.focus(), 40);
                else setQuery('');
                return next;
              });
            }}><MagnifyingGlass size={18} /></button>
          </div>
        </> : isPhone ? <>
          <NoteSaveStatus className="notes-phone-editor-status" failed={status === '保存失败'}
            label={note ? t(dirty && status === '已保存' ? '未保存' : status) : ''} />
          <div className="notes-phone-toolbar-actions">
            {note && !pageError && !note.deleted_at && !citedLine && <button type="button" className="notes-phone-done"
              onMouseDown={event => event.preventDefault()} disabled={busy} onClick={() => {
                if (document.activeElement instanceof HTMLElement) document.activeElement.blur();
                void flush().catch(() => {});
              }}>{t('完成')}</button>}
            {note && !pageError && !note.deleted_at && (
              <button type="button" className="um-agent-icon-button" aria-label={note.is_favorite ? t('取消收藏') : t('收藏')} aria-pressed={note.is_favorite} disabled={busy} onClick={() => change({ is_favorite: !note.is_favorite })}>
                <Star size={18} weight={note.is_favorite ? 'fill' : 'regular'} className={note.is_favorite ? 'notes-phone-star-active' : undefined} />
              </button>
            )}
            {noteActions.length > 0 && <DropdownMenu>
              <DropdownMenuTrigger asChild><button type="button" className="um-agent-icon-button" aria-label={t('笔记操作')} disabled={busy}><DotsThree size={19} weight="bold" /></button></DropdownMenuTrigger>
              <DropdownMenuContent align="end" className="notes-phone-action-menu um-native-menu">{noteActions.map(action => <DropdownMenuItem key={action.label} className={action.danger ? 'notes-danger' : undefined} onSelect={() => handleNoteAction(action.kind)}><action.icon size={15} />{action.label}</DropdownMenuItem>)}</DropdownMenuContent>
            </DropdownMenu>}
          </div>
        </> : <>
          {!useUnifiedSidebar && <button className="um-agent-icon-button" aria-label={t('切换笔记目录')} onClick={() => {
            if (rightSidebarFullscreen) {
              exitFullscreen();
              setDirectoryHidden(false);
              setMobileView('directory');
            } else {
              const hidden = window.matchMedia('(max-width:900px)').matches ? mobileView === 'directory' : !directoryHidden;
              setDirectoryHidden(hidden);
              setMobileView(hidden ? 'editor' : 'directory');
            }
          }}><SidebarSimple size={18} /></button>}
          <WorkspaceTrail title={note?.title || (note ? t('未命名笔记') : t('全部笔记'))} crumbs={trailCrumbs} />
          <div>
            <NoteSaveStatus className="notes-save-status" failed={status === '保存失败'}
              label={note ? t(dirty && status === '已保存' ? '未保存' : status) : ''} />
            {noteActions.map(action => <button key={action.label} type="button" aria-label={action.label} title={action.label} disabled={busy} className={action.danger ? 'notes-danger' : undefined} onClick={() => handleNoteAction(action.kind)}><action.icon size={19} /></button>)}
          </div>
        </>}
      </WorkspaceToolbar>
      {loading && <div className="notes-loading">{t('正在打开笔记…')}</div>}
      {pageError && <div className="notes-empty" role="alert">{pageError}<button onClick={() => navigate('/notes')}>{t('返回目录')}</button></div>}
      {note && !pageError ? <>
        {error && <div className="notes-save-error" role="alert"><p>{error}</p><button aria-label={t('重试保存')} title={t('重试保存')} onClick={() => void flush().catch(() => {})}><ArrowClockwise size={18} /></button><button aria-label={t('下载本地内容')} title={t('下载本地内容')} onClick={downloadLocal}><DownloadSimple size={18} /></button><button aria-label={t('重新加载远端')} title={t('重新加载远端')} onClick={() => setDialog({ title: t('重新加载笔记？'), description: t('本地尚未保存的修改将被丢弃。'), destructive: true, confirmText: t('重新加载'), onConfirm: () => { void notesApi.get(note.id).then(load).catch(() => toast.error(t('加载失败，本地内容已保留。'))); } })}><ArrowCounterClockwise size={18} /></button></div>}
        {note.deleted_at && <p className="notes-trash-banner">{t('已移入回收站')}</p>}
        {history?.id === note.id && <NoteHistory note={note} versions={history.versions} busy={busy} close={() => setHistory(undefined)}
          restore={(title, content) => void run(async () => {
            const saved = await notesApi.restoreText(note.id, title, content, note.version);
            onSaved(saved);
            load(saved);
            setHistory(undefined);
            if (userId) void cacheNote(userId, saved);
            toast.success(t('已恢复，原版本仍保留在版本历史中。'));
          })} />}
        <div className="notes-writing-surface" inert={loading || busy || undefined}>
          {citedLine ? <>
            <button className="inline-flex items-center gap-2 text-sm text-primary" onClick={() => navigate(`/notes/${note.id}`, { replace: true })}><PencilSimple size={16} />{t('编辑笔记')}</button>
            {citedVersion !== note.version && <p role="status">{t('原文已更新，引用行号可能已变化。')}</p>}
            <CitationLines content={note.content} line={citedVersion === note.version ? citedLine : null} />
          </> : <NoteEditor key={`${note.id}:${documentKey}`} note={note} notebooks={notebooks} onChange={change} onOpen={open} />}
        </div>
      </> : !loading && !pageError && (<div className="notes-welcome"><NotebookIcon size={34} weight="thin" /><button onClick={createNote}>{t('写一篇笔记')}</button></div>)}
    </main>
    <NoteAISettings onboarding />
    {dialog && <NoteDialog {...dialog} onClose={() => setDialog(null)} />}
  </div>;
}
