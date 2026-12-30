import { t, useLocale } from '@/i18n';
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore, type KeyboardEvent, type RefObject } from 'react';
import { Link } from 'react-router-dom';
import { tabDraft, saveTabDraft } from '@/lib/conversationRecovery';
import { readIsMobile } from '@/lib/useIsMobile';
import { MOTION_SPRING, prefersReducedMotion } from '@/lib/motion';
import { useChipExit } from '@/components/ui/use-chip-exit';
import { FileText, X, PushPin } from '@phosphor-icons/react';
import { isAxiosError } from 'axios';
import { notesApi, notebookPath, type Notebook, type NoteSummary } from '@/lib/notes';
import '@/styles/note-mentions.css';

interface SessionReferences {
  key: string; notes: NoteSummary[]; pinned: number[]; ready: boolean; error: string;
  pending?: Promise<void>;
}
function createReferenceSession(key: string) {
  let snapshot: SessionReferences = { key, notes: [], pinned: [], ready: false, error: '' };
  const listeners = new Set<() => void>();
  return {
    getSnapshot: () => snapshot,
    subscribe: (listener: () => void) => { listeners.add(listener); return () => { listeners.delete(listener); }; },
    update: (patch: Partial<SessionReferences>) => {
      snapshot = { ...snapshot, ...patch };
      listeners.forEach(listener => listener());
    },
  };
}
interface Options {
  draftKey: string; enabled: boolean; disabled: boolean; botId?: number; conversationId: string; input: string;
  setInput: (value: string) => void; textareaRef: RefObject<HTMLTextAreaElement | null>;
  onMissingConversation: (id: string) => boolean;
}
export function useNoteMentions({ draftKey, enabled, disabled, botId, conversationId, input, setInput, textareaRef, onMissingConversation }: Options) {
  useLocale();
  const key = enabled && botId && draftKey ? draftKey + ':notes' : '';
  const store = useMemo(() => createReferenceSession(key), [key]);
  const session = useSyncExternalStore(store.subscribe, store.getSnapshot);
  const chips = useChipExit(session.notes, key);
  const [addedChip, setAddedChip] = useState<{ id: number; key: string }>();
  const sessionRef = useRef(store);
  useLayoutEffect(() => { sessionRef.current = store; }, [store]);
  const [books, setBooks] = useState<Notebook[]>([]);
  const [retry, setRetry] = useState(0);
  const [query, setQuery] = useState<{ from: number; to: number; text: string } | null>(null);
  const [querySource, setQuerySource] = useState({ key, input });
  if (querySource.key !== key || querySource.input !== input) {
    setQuerySource({ key, input });
    if (querySource.key !== key || !input) setQuery(null);
  }
  const [matches, setMatches] = useState<NoteSummary[]>([]);
  const [searchState, setSearchState] = useState<'loading' | 'ready' | 'error'>('ready');
  const [active, setActive] = useState(0);
  const current = useCallback(() => sessionRef.current === store, [store]);
  useEffect(() => {
    if (!key || !botId) return;
    const controller = new AbortController();
    store.update({ ready: false, error: '' });
    const pending = (async () => {
      try {
        const [ids, folders] = await Promise.all([notesApi.references(botId, conversationId, controller.signal), notesApi.notebooks()]);
        const selected = [...new Set([...ids, ...tabDraft<number[]>(key, [])])];
        const notes = selected.length ? await notesApi.lookup({ for_ai: 1, ids: selected.join(',') }, controller.signal) : [];
        if (!controller.signal.aborted && current()) { store.update({ notes, pinned: ids, ready: true }); setBooks(folders); }
      } catch (error) {
        if (controller.signal.aborted || !current()) return;
        if (isAxiosError<{ detail?: string }>(error) && error.response?.status === 404
            && error.response.data?.detail === '会话不存在。' && onMissingConversation(conversationId)) return;
        store.update({ error: t('笔记引用加载失败') });
      } finally { if (!controller.signal.aborted && current()) { store.update({ pending: undefined }); } }
    })();
    store.update({ pending });
    return () => controller.abort();
  }, [key, retry, botId, conversationId, current, store, onMissingConversation]);
  const queryText = query?.text;
  const menu = useRef<HTMLDivElement>(null);
  const previousHeight = useRef(0);
  const mobile = !!query && readIsMobile();
  const searchKey = query ? `${key}:${queryText}` : null;
  const [previousSearchKey, setPreviousSearchKey] = useState(searchKey);
  if (previousSearchKey !== searchKey) {
    setPreviousSearchKey(searchKey);
    if (!mobile) setMatches([]);
    setActive(0); setSearchState('loading');
  }
  useLayoutEffect(() => {
    const list = menu.current;
    const from = previousHeight.current;
    const to = mobile && matches.length && list ? list.offsetHeight : 0;
    previousHeight.current = to;
    if (list && from && to && from !== to && !prefersReducedMotion()) {
      const animation = list.animate([{ height: `${from}px` }, { height: `${to}px` }], { duration: 200, easing: MOTION_SPRING });
      return () => animation.cancel();
    }
  }, [mobile, matches]);
  useEffect(() => {
    if (queryText === undefined || !key) return;
    const controller = new AbortController();
    const timer = setTimeout(() => {
      void notesApi.lookup({ for_ai: 1, q: queryText }, controller.signal).then(notes => {
        if (!controller.signal.aborted) { setMatches(notes); setSearchState('ready'); }
      }).catch(() => { if (!controller.signal.aborted) setSearchState('error'); });
    }, 120);
    return () => { controller.abort(); clearTimeout(timer); };
  }, [queryText, key]);
  const updateQuery = (value: string, cursor: number) => {
    if (!enabled) return;
    const match = value.slice(0, cursor).match(/(?:^|\s)@([^\s@]*)$/u);
    setQuery(match ? { from: cursor - match[1].length - 1, to: cursor, text: match[1] } : null);
  };
  const persist = (notes: NoteSummary[], pins = store.getSnapshot().pinned) => {
    const session = store.getSnapshot();
    if (disabled || !botId || !session.ready || session.pending) return;
    const pinned = pins.filter(id => notes.some(note => note.id === id));
    store.update({ notes, pinned, error: '' });
    const pending = notesApi.saveReferences(botId, conversationId, pinned).then(() => {
      if (current()) store.update({ error: '' });
    }).catch(() => { if (current()) store.update({ error: t('笔记引用保存失败') }); }).finally(() => {
      if (current()) { store.update({ pending: undefined }); }
    });
    store.update({ pending });
  };
  const choose = (note: NoteSummary) => {
    if (disabled || !query || searchState !== 'ready' || !session.ready || session.pending || session.notes.length >= 30 && !session.notes.some(item => item.id === note.id)) return;
    const cursor = query.from;
    setInput(input.slice(0, query.from) + input.slice(query.to));
    setQuery(null);
    if (!session.notes.some(item => item.id === note.id)) {
      setAddedChip({ id: note.id, key });
      store.update({ notes: [...session.notes, note] });
    }
    requestAnimationFrame(() => { textareaRef.current?.focus(); textareaRef.current?.setSelectionRange(cursor, cursor); });
  };
  const onKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>, composing: boolean) => {
    if (!query || composing || event.nativeEvent.isComposing) return false;
    if (event.key === 'Escape') { event.preventDefault(); setQuery(null); return true; }
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault(); setActive(value => matches.length ? (value + (event.key === 'ArrowDown' ? 1 : -1) + matches.length) % matches.length : 0); return true;
    }
    if (event.key === 'Enter' && !event.shiftKey) { event.preventDefault(); if (matches[active]) choose(matches[active]); return true; }
    return false;
  };
  const beforeSend = async () => {
    if (!key) return;
    await store.getSnapshot().pending;
    const session = store.getSnapshot();
    if (!current() || !session.ready || session.error) throw new Error(session.error || t('笔记引用正在加载，请稍后重试。'));
    if (!session.notes.length) return;
    const latest = await notesApi.lookup({ for_ai: 1, ids: session.notes.map(note => note.id).join(',') });
    if (!current()) throw new Error(t('会话已切换，请重新发送。'));
    if (latest.length !== session.notes.length) throw new Error(t('引用的笔记已不可用，请移除后重试。'));
    store.update({ notes: latest });
  };
  const panel = !key ? null : <div className="note-mentions">
    {!!chips.rows.length && <div className="note-mention-chips">{chips.rows.map(({ item: note, leaving, style }) => (
      <span className="note-mention-chip" key={note.id} data-motion-chip="" style={style} inert={leaving}
        data-chip-exiting={leaving || undefined}
        data-motion-highlight={!leaving && addedChip?.key === key && addedChip.id === note.id || undefined}>
        <FileText size={14} /><Link to={`/notes/${note.id}`} title={notebookPath(note.notebook, books)}>{note.title || t('未命名笔记')}</Link>
        <button type="button" aria-label={t('持续引用')} aria-pressed={session.pinned.includes(note.id)} onClick={() =>
          persist(session.notes, session.pinned.includes(note.id) ? session.pinned.filter(id => id !== note.id) : [...session.pinned, note.id])}>
          <PushPin size={14} weight={session.pinned.includes(note.id) ? 'fill' : 'regular'} /></button>
        <button type="button" aria-label={t('移除引用 {0}', { 0: note.title })} disabled={leaving || disabled || !!session.pending} onClick={event => {
          chips.remove(note, event.currentTarget, () => persist(session.notes.filter(item => item.id !== note.id)));
          textareaRef.current?.focus();
        }}><X size={13} /></button>
      </span>
    ))}</div>}
    {session.error && <div className="note-mention-error" role="alert">{session.error}<button type="button" onClick={() => session.ready ? persist(session.notes) : setRetry(value => value + 1)}>{t('重试')}</button></div>}
    {query && <div ref={menu} className="note-mention-menu" role="listbox" aria-busy={searchState === 'loading'} inert={mobile && searchState === 'loading' && matches.length > 0} aria-label={t('选择笔记')}>{searchState === 'error' || (searchState === 'loading' && !matches.length) ? <div role="status">{searchState === 'loading' ? t('搜索中…') : t('搜索失败，请重新输入')}</div> : !matches.length ? <div role="status">{t('没有匹配的笔记')}</div> : matches.map((note, index) => <button type="button" key={note.id} role="option" aria-selected={index === active} disabled={disabled || !session.ready || !!session.pending || session.notes.length >= 30 && !session.notes.some(item => item.id === note.id)} onMouseDown={event => event.preventDefault()} onClick={() => choose(note)} onMouseEnter={() => setActive(index)}><FileText size={18} /><span><strong>{note.title || t('未命名笔记')}</strong><small>{notebookPath(note.notebook, books)}</small></span></button>)}</div>}
  </div>;
  const temporary = session.notes.filter(note => !session.pinned.includes(note.id));
  useEffect(() => {
    if (!session.ready) return;
    const ids = session.notes.filter(note => !session.pinned.includes(note.id)).map(note => note.id);
    saveTabDraft(key, ids.length ? ids : undefined);
  }, [session, key]);
  const clear = () => {
    if (temporary.length) store.update({ notes: store.getSnapshot().notes.filter(note => !temporary.some(item => item.id === note.id)) });
  };
  const restore = () => {
    if (!current() && temporary.length) saveTabDraft(key, temporary.map(note => note.id));
    const notes = store.getSnapshot().notes;
    store.update({ notes: [...notes, ...temporary.filter(item => !notes.some(note => item.id === note.id))] });
  };
  return { panel, beforeSend, onKeyDown, updateQuery, clear, restore,
    temporaryIds: temporary.map(note => note.id),
    payload: () => store.getSnapshot().ready ? { note_ids: store.getSnapshot().pinned } : {} };
}
