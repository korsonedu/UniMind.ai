import { useNoteFiles } from './useNoteFiles';
import { slideOut } from '@/lib/mobileDismiss';
import { MobileDismissHandle } from '@/components/MobileDismissHandle';
import { NoteSaveStatus } from './NoteSaveStatus';
import { SearchClear } from '@/components/ui/search-clear';
import { clearSearchOnEscape } from '@/components/ui/search-clear-keyboard';
import { getLocale, t, useLocale } from '@/i18n';
import { useCallback, useEffect, useEffectEvent, useRef, useState } from 'react';
import { ArrowLeft, ArrowSquareOut, CaretDown, Check, FileText, MagnifyingGlass, Plus, Star, X } from '@phosphor-icons/react';
import { useBlocker, useNavigate } from 'react-router-dom';
import { noteDraft, notesApi, type Note, type NoteDraft } from '@/lib/notes';
import { registerNoteSave, queueNoteSave, offlineCacheSupported, cacheNote, cacheNotes, loadOfflineCache } from '@/lib/offlineData';
import { useAuthStore } from '@/store/useAuthStore';
import { isNativeOffline, subscribeOffline } from '@/lib/offlineSession';
import NoteEditor from './NoteEditor';
import { useNoteSave } from './useNoteSave';
import '@/styles/notes.css';

const blankNote = (): Note => ({ id: 0, title: '', content: '', notebook: null, tags: [], is_favorite: false, version: 1, deleted_at: null, updated_at: '', backlinks: [] });

export default function NotesSidebar({ userId, initialNoteId, openRequest, visible, fullScreen, onSelect, onBack, onClose }: {
  userId: number; initialNoteId: number | null; openRequest?: { id: number; sequence: number } | null; visible: boolean; fullScreen: boolean; onSelect: (id: number | null, title?: string) => void; onBack?: () => void; onClose: () => void;
}) {
  useLocale();
  const navigate = useNavigate();
  const [items, setItems] = useState<Note[]>([]);
  const [pickerOpen, setPickerOpen] = useState(false);
  const [query, setQuery] = useState('');
  const [pickerView, setPickerView] = useState<'all' | 'favorite'>('all');
  const [loading, setLoading] = useState(true);
  const [readingNote, setReadingNote] = useState(false);
  const [switching, setSwitching] = useState(false);
  const [creating, setCreating] = useState(false);
  const [message, setMessage] = useState('');
  const [listError, setListError] = useState('');
  const [refresh, setRefresh] = useState(0);
  const [draft, setDraft] = useState(blankNote);
  const [editorKey, setEditorKey] = useState(0);
  const draftRef = useRef(draft);
  const creation = useRef<Promise<void> | null>(null);
  const operation = useRef(false);
  const initialized = useRef(false);
  const firstNoteId = useRef(initialNoteId);
  const active = useRef(true);
  const content = useRef<HTMLDivElement>(null);
  const backButton = useRef<HTMLButtonElement>(null);
  const searchInput = useRef<HTMLInputElement>(null);
  const onSaved = useCallback((value: Note) => {
    setMessage('');
    setItems(current => [value, ...current.filter(item => item.id !== value.id)]);
    void cacheNote(userId, value);
    onSelect(value.id, value.title);
  }, [userId, onSelect]);
  const { note, dirty, status, error, load, change, flush } = useNoteSave(onSaved);
  const onFileChanged = useCallback((saved: Note) => {
    setItems(current => current.map(item => item.id === saved.id ? saved : item));
    if (saved.id === note?.id) {
      load(saved); setEditorKey(value => value + 1); onSelect(saved.id, saved.title);
    }
  }, [note?.id, load, onSelect]);
  useNoteFiles(visible ? userId : undefined, items, note, dirty || loading || readingNote || switching, onFileChanged);
  const currentId = useRef<number | null>(null);
  const ownsSession = () => active.current && useAuthStore.getState().user?.id === userId;
  useEffect(() => { active.current = true; return () => { active.current = false; }; }, []);
  useEffect(() => {
    if (visible && fullScreen) backButton.current?.focus({ preventScroll: true });
  }, [visible, fullScreen]);
  useEffect(() => {
    if (visible && !fullScreen && !pickerOpen) content.current?.querySelector<HTMLElement>('[contenteditable=true]')?.focus({ preventScroll: true });
  }, [visible, fullScreen, pickerOpen]);
  useEffect(() => {
    const protect = (event: BeforeUnloadEvent) => {
      if (creation.current || (!currentId.current && (draftRef.current.content.trim() || draftRef.current.title.trim()))) { event.preventDefault(); event.returnValue = ''; }
    };
    const sync = () => { void flush().catch(() => {}); };
    const unsubscribe = subscribeOffline(() => { if (visible && !isNativeOffline()) sync(); });
    window.addEventListener('beforeunload', protect);
    window.addEventListener('online', sync);
    return () => { window.removeEventListener('beforeunload', protect); window.removeEventListener('online', sync); unsubscribe(); };
  }, [flush, visible]);

  const readNote = useCallback(async (id: number) => {
    const cached = await loadOfflineCache(userId);
    const local = cached?.notes.find(item => item.id === id);
    const pending = cached?.outbox.find(entry => entry.noteId === id);
    if (pending && local) return { ...local, ...pending.draft, version: pending.baseVersion };
    try {
      const result = await notesApi.get(id);
      return local && local.version > result.version ? local : result;
    } catch (cause) {
      if (local && !local.deleted_at) return local;
      throw cause;
    }
  }, [userId]);

  useEffect(() => {
    let cancelled = false;
    const refreshNotes = async () => {
      setListError('');
      try {
        let result: Note[];
        try { result = await notesApi.list(); void cacheNotes(userId, result); }
        catch {
          const cached = await loadOfflineCache(userId);
          if (!cached) throw new Error('no-cache');
          result = cached.notes.filter(item => !item.deleted_at);
          if (!cancelled) setListError(t('当前显示本地笔记，联网后可刷新。'));
        }
        if (cancelled) return;
        setItems(result);
        if (!initialized.current) {
          const id = result.find(item => item.id === firstNoteId.current)?.id ?? result[0]?.id;
          const next = id ? await readNote(id) : null;
          if (cancelled) return;
          load(next); currentId.current = next?.id ?? null; onSelect(next?.id ?? null, next?.title);
          initialized.current = true;
        }
      } catch { if (!cancelled) setListError(t('笔记加载失败，请重试。你仍可以先写下内容。')); }
      finally { if (!cancelled) setLoading(false); }
    };
    void refreshNotes();
    return () => { cancelled = true; };
  }, [load, onSelect, readNote, refresh, userId]);

  const createDraft = () => {
    if (creation.current) return creation.current;
    setCreating(true); setMessage('');
    creation.current = (async () => {
      try {
        const result = await notesApi.create(null, noteDraft(draftRef.current));
        if (!ownsSession()) return;
        load(result); currentId.current = result.id; onSelect(result.id, result.title);
        change(noteDraft(draftRef.current));
        onSaved(result);
      } catch (cause) {
        if (ownsSession()) setMessage(t('新笔记未能保存，文字仍在这里。请重试保存。'));
        throw cause;
      } finally {
        creation.current = null;
        if (ownsSession()) setCreating(false);
      }
    })();
    return creation.current;
  };
  const edit = (patch: Partial<NoteDraft>) => {
    initialized.current = true;
    if (currentId.current) { change(patch); return; }
    const next = { ...draftRef.current, ...patch };
    draftRef.current = next; setDraft(next);
    if (!message && (next.content.trim() || next.title.trim())) void createDraft().catch(() => {});
  };
  const save = async () => {
    if (creation.current) await creation.current;
    if (!currentId.current && (draftRef.current.content.trim() || draftRef.current.title.trim())) await createDraft();
    await flush();
  };
  useEffect(() => {
    if (note || (!draft.content.trim() && !draft.title.trim())) return;
    return registerNoteSave(async () => {
      try { await save(); }
      catch (cause) {
        if (currentId.current || !ownsSession() || !offlineCacheSupported()
          || !await queueNoteSave(userId, -Date.now(), 0, noteDraft(draftRef.current))) throw cause;
      }
    });
  });
  const run = async (work: () => Promise<void> | void) => {
    if (operation.current || loading || blocker.state !== 'unblocked') return;
    operation.current = true; setSwitching(true); setMessage('');
    try { await save(); if (ownsSession()) await work(); }
    catch { if (ownsSession()) setMessage(t('操作未完成，当前内容已保留。请检查网络或保存状态后重试。')); }
    finally { operation.current = false; if (ownsSession()) setSwitching(false); }
  };
  const open = (id: number) => run(async () => {
    if (id !== currentId.current) {
      setReadingNote(true);
      try {
        const next = await readNote(id);
        if (!ownsSession()) return;
        load(next); currentId.current = next.id; onSelect(next.id, next.title); setEditorKey(value => value + 1);
        if (content.current) content.current.scrollTop = 0;
      } finally {
        if (ownsSession()) setReadingNote(false);
      }
    }
    setPickerOpen(false);
  });
  const newNote = () => run(() => {
    load(null); currentId.current = null; onSelect(null);
    const next = blankNote(); draftRef.current = next; setDraft(next);
    setEditorKey(value => value + 1); setPickerOpen(false);
    if (content.current) content.current.scrollTop = 0;
  });
  // Only the full note workspace replaces this editing session. Other pages keep it mounted.
  const blocker = useBlocker(({ nextLocation }) => nextLocation.pathname.startsWith('/notes') && (dirty || creating || switching || (!note && (!!draft.content.trim() || !!draft.title.trim()))));
  const handledOpenRequest = useRef<number | null>(null);
  const openRequestedNote = useEffectEvent((id: number) => { void open(id); });
  useEffect(() => {
    if (!visible || loading || switching || creating || blocker.state !== 'unblocked' || !openRequest || handledOpenRequest.current === openRequest.sequence) return;
    handledOpenRequest.current = openRequest.sequence;
    openRequestedNote(openRequest.id);
  }, [openRequest, visible, loading, switching, creating, blocker.state]);
  const leaving = useRef(false);
  const saveForNavigation = useEffectEvent(save);
  useEffect(() => {
    if (blocker.state !== 'blocked' || switching || leaving.current) return;
    leaving.current = true;
    void saveForNavigation().then(() => blocker.proceed()).catch(() => {
      setMessage(t('保存未完成，请重试后再打开完整笔记。')); blocker.reset();
    }).finally(() => { leaving.current = false; });
  }, [blocker, switching]);
  const disabled = loading || switching || creating || blocker.state !== 'unblocked';
  const displayed = note ?? draft;
  useEffect(() => {
    if (!visible || disabled || pickerOpen || readingNote) return;
    const append = (event: Event) => {
      const { content, accept } = (event as CustomEvent).detail;
      edit({ content: [displayed.content, content].filter(Boolean).join('\n\n') });
      setEditorKey(key => key + 1);
      accept(save());
    };
    window.addEventListener('unimind:append-excerpt', append);
    return () => window.removeEventListener('unimind:append-excerpt', append);
  });
  const togglePicker = () => {
    setPickerOpen(!pickerOpen);
    if (!pickerOpen) setRefresh(value => value + 1);
  };
  const search = query.trim().toLowerCase();
  const matches = [ ...(note ? [note] : []), ...items.filter(item => item.id !== note?.id) ]
    .filter(item => (pickerView !== 'favorite' || item.is_favorite) && `${item.title}\n${item.content}`.toLowerCase().includes(search));

  return <aside className="um-notes-sidebar notes-workspace" aria-label={fullScreen ? undefined : t('笔记侧栏')} onKeyDown={event => { if (event.key === 'Escape' && pickerOpen && !event.defaultPrevented) { event.preventDefault(); event.stopPropagation(); setPickerOpen(false); } }}>
    {fullScreen && visible && !pickerOpen && <MobileDismissHandle edge onDismiss={onClose} />}
    {fullScreen ? <header className="um-notes-screen-header">
      <button type="button" ref={backButton} data-native-back-close={visible || undefined} aria-label={t('返回')} onClick={event => pickerOpen ? setPickerOpen(false) : onBack ? onBack() : slideOut(event.currentTarget, onClose)}><ArrowLeft size={21} /></button>
      <button type="button" className="um-notes-screen-title" aria-label={pickerOpen ? t('返回当前笔记') : t('切换笔记')} aria-expanded={pickerOpen} aria-controls="um-notes-picker" disabled={disabled} onClick={togglePicker}>
        <span>{pickerOpen ? t('选择笔记') : t('笔记')}</span><CaretDown size={13} weight="bold" />
      </button>
      {!pickerOpen && <button type="button" className="notes-phone-done" disabled={disabled || !!note?.deleted_at} onMouseDown={event => event.preventDefault()} onClick={() => {
        if (document.activeElement instanceof HTMLElement) document.activeElement.blur();
        void run(() => {});
      }}>{t('完成')}</button>}
    </header> : <>
    <header className="um-notes-sidebar-header">
      <strong>{t('笔记')}</strong>
      <button type="button" aria-label={t('新建笔记')} title={t('新建笔记')} disabled={disabled} onClick={() => void newNote()}><Plus size={18} /></button>
      <button type="button" aria-label={t('打开完整笔记')} title={t('在完整页面中整理')} disabled={disabled} onClick={() => void run(() => navigate(currentId.current ? `/notes/${currentId.current}` : '/notes'))}><ArrowSquareOut size={17} /></button>
      <button type="button" onClick={onClose} aria-label={t('收起笔记')} title={t('收起笔记，保留当前内容')}><X size={18} /></button>
    </header>
    <div className="um-notes-document-bar">
      <button type="button" className="um-notes-switch" data-graph-note={!pickerOpen && note?.id || undefined} aria-label={pickerOpen ? t('返回当前笔记') : t('切换笔记')} aria-expanded={pickerOpen} aria-controls="um-notes-picker" disabled={disabled} onClick={togglePicker}>
        <span>{pickerOpen ? t('返回当前笔记') : displayed.title || t('随手记')}</span>{pickerOpen ? <ArrowLeft size={14} /> : <CaretDown size={14} />}
      </button>
      <span>{pickerOpen ? t('切换笔记') : note ? t('继续记录') : t('输入后自动保存')}</span>
    </div></>}
    {(message || error) && <div role="alert" className="notes-save-error">{error || message}<button type="button" disabled={disabled} onClick={() => void run(() => {})}>{t('重试保存')}</button></div>}
    <div ref={content} className="um-notes-sidebar-content" hidden={pickerOpen && !readingNote}
      inert={((switching && !readingNote) || blocker.state !== 'unblocked')} aria-busy={switching || loading}>
      {(loading || readingNote) && <div className="um-notes-skeleton" role="status" aria-label={t('正在加载笔记')}><i /><i /><i /></div>}
      {!loading && <div hidden={readingNote} key={editorKey} className="um-notes-editor-reveal" data-motion-reveal="fade">
        <NoteEditor compact autoFocus={visible && !fullScreen} note={displayed} notebooks={[]} onChange={edit} onOpen={id => void open(id)}
          onDiscussion={href => void run(() => { if (fullScreen) onClose(); navigate(href); })} />
      </div>}
    </div>
    {pickerOpen && <section id="um-notes-picker" className="um-notes-picker" hidden={readingNote} aria-label={t('选择笔记')}>
      <label className="um-notes-search"><MagnifyingGlass size={16} /><input ref={searchInput} autoFocus={!fullScreen} aria-label={t('搜索笔记')} placeholder={t('搜索标题或正文')} value={query}
        onChange={event => setQuery(event.target.value)} onKeyDown={event => { clearSearchOnEscape(event, query, () => setQuery('')); }} />
        <SearchClear value={query} onClear={() => setQuery('')} input={searchInput} /></label>
      <div className="um-notes-picker-views" role="group" aria-label={t('笔记视图')}>
        <button type="button" aria-pressed={pickerView === 'all'} onClick={() => setPickerView('all')}>{t('全部笔记')}</button>
        <button type="button" aria-pressed={pickerView === 'favorite'} onClick={() => setPickerView('favorite')}><Star size={14} weight={pickerView === 'favorite' ? 'fill' : 'regular'} aria-hidden="true" />{t('收藏')}</button>
      </div>
      <div className="um-notes-picker-heading"><span>{search ? t('{0} 篇匹配', { 0: matches.length }) : pickerView === 'favorite' ? t('收藏的笔记') : t('最近编辑')}</span></div>
      {listError && <p className="um-notes-list-error" role="status">{listError}<button type="button" onClick={() => setRefresh(value => value + 1)}>{t('刷新')}</button></p>}
      <div className="um-notes-results">{matches.map(item => <button type="button" className="um-notes-result" data-graph-note={item.id} key={item.id} aria-current={note?.id === item.id ? 'true' : undefined} disabled={disabled} onClick={() => void open(item.id)}>
        <div><strong>{item.title || t('未命名笔记')}</strong>{note?.id === item.id ? <Check size={15} /> : item.is_favorite && <Star size={13} />}</div>
        <span>{item.content.replace(/[#*`>]/g, '').slice(0, 100) || t('还没有正文')}</span><small>{new Date(item.updated_at).toLocaleDateString(getLocale(), { month: 'short', day: 'numeric' })}</small>
      </button>)}{!matches.length && <div className="um-notes-picker-empty"><FileText size={28} /><p>{search ? t('没有找到相关笔记') : pickerView === 'favorite' ? t('还没有收藏的笔记') : t('还没有笔记')}</p><span>{search ? t('换个关键词，或新建一篇记录。') : t('点击右上角的 +，开始记录。')}</span></div>}</div>
    </section>}
    {!pickerOpen && listError && <p className="um-notes-list-error">{listError}<button type="button" onClick={() => setRefresh(value => value + 1)}>{t('刷新')}</button></p>}
    <footer className="um-notes-sidebar-footer" data-saved={fullScreen && !!note && !loading && !message && !error && !dirty && status === '已保存' || undefined}><NoteSaveStatus failed={!!(message || error)}
      label={loading ? t('正在加载…') : creating ? t('正在创建…') : message || error ? t('内容已保留，尚未保存') : note ? t(status) : t('尚未创建笔记')} />{fullScreen
      ? <button type="button" aria-label={t('新建笔记')} disabled={disabled} onClick={() => void newNote()}><Plus size={21} /></button>
      : <span>{t('关闭侧栏可继续学习')}</span>}</footer>
  </aside>;
}
