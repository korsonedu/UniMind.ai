import { toast } from 'sonner';
import { notesApi } from '@/lib/notes';
import type { Material } from './ChatMaterials';
import api from '@/lib/api';
import { MobileDismissHandle } from '@/components/MobileDismissHandle';
import { getLocale, t, useLocale } from '@/i18n';
import { useEffect, useEffectEvent, useId, useLayoutEffect, useRef, useState, type RefObject } from 'react';
import { useLocation, useNavigate, useSearchParams } from 'react-router-dom';
import { createPortal } from 'react-dom';
import { MagnifyingGlass, Plus, Trash, CaretRight, Folder, FolderOpen, DotsThree, MapTrifold, PencilSimple, PencilSimpleLine, NotePencil, PushPin, X } from '@phosphor-icons/react';
import { useWorkspaceSidebarHost } from './WorkspaceSidebar';
import { SourceFilePicker, SourceUploadProgress } from './workbench/AddSourceDialog';
import { ProjectFolderSettings } from './workbench/ProjectFolderSettings';
import { Collapse } from './ui/collapse';
import ProjectSections from './ProjectSections';
import * as Dialog from '@radix-ui/react-dialog';
import { AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle } from './ui/alert-dialog';
import { Dialog as FormDialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from './ui/dialog';
import { Button } from './ui/button';
import { Input } from './ui/input';
import { MorphButton } from './ui/morph-button';
import { InlineUndoBar } from './ui/inline-undo-bar';
import { DropdownMenu, DropdownMenuTrigger, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuSub, DropdownMenuSubTrigger, DropdownMenuSubContent } from './ui/dropdown-menu';
import { ContextMenu, ContextMenuTrigger, ContextMenuContent, ContextMenuItem, ContextMenuSeparator, ContextMenuSub, ContextMenuSubTrigger, ContextMenuSubContent } from './ui/context-menu';
import type { SessionSidebarProps } from './SessionSidebar';
import { latestTeaching, type ConversationPatch, type ConversationSession } from '@/hooks/useAgentConversation';
import { isPersonalWorkspace } from '@/lib/workbenchMode';
import { useIsMobile } from '@/lib/useIsMobile';
import { useListReflow, type ListReflowCarry } from '@/hooks/useListReflow';
import { SegmentedHighlight } from '@/components/ui/segmented-control';
import { captureRectsByKey, playFlipFromSnapshot } from '@/lib/motion';
import type { ConversationProjectControls } from '@/hooks/useConversationProjects';

const DELETE_UNDO_MS = 5000;
type DeleteTarget = { projectId: number; name: string } | { session: ConversationSession; name: string };

export interface ProjectSidebarNavigation {
  projectId: number;
  graphActive: boolean;
  activeBlockId?: number;
  blockIdBySession: ReadonlyMap<number, number>;
  onOpenGraph: () => void;
  onOpenIntake?: () => void;
  onDropExcerpt?: (text: string) => void;
}

type SearchHit = Material & { conversation_id?: string; project_id?: number; block_id?: number; locator?: string; build_id?: string };

interface Props extends SessionSidebarProps {
  projectFiles: File[];
  deleteReflow?: RefObject<ListReflowCarry | undefined>;
  claimMenuRequest: (key: string) => boolean;
  projectControls: ConversationProjectControls;
  projectNavigation?: ProjectSidebarNavigation;
  onOpenProjectGraph?: (projectId: number, mode?: 'graph') => void;
  onNewInProject: (id: number) => void;
  onUpdate: (session: ConversationSession, patch: ConversationPatch) => Promise<boolean>;
}

export default function NativeSessionSidebar({ sessions, activeSessionId, thinkingIds, unreadIds, onSelect, onDelete, onNew, projectControls: controls, projectNavigation, onOpenProjectGraph, onNewInProject, onUpdate, claimMenuRequest, projectFiles, deleteReflow }: Props) {
  useLocale();
  const isMobile = useIsMobile();
  const [showProjects, setShowProjects] = useState(false);
  const mobileHistory = isMobile && !showProjects;
  const [droppingExcerpt, setDroppingExcerpt] = useState(false);
  const searchHost = useWorkspaceSidebarHost()?.searchHost;
  const navigate = useNavigate();
  const [query, setQuery] = useState('');
  const [scope, setScope] = useState('对话');
  const [hits, setHits] = useState<SearchHit[]>();
  const [searchFailed, setSearchFailed] = useState(false);
  const current = sessions.find(row => row.id === activeSessionId);
  const term = query.trim().toLowerCase();
  const searchTabs = ['对话', ...(current ? ['本对话', '议题'] : []), '重要观点', '项目', '笔记', '知识点', '资料', '学习成果', '已收纳'];
  const [matches, setMatches] = useState<string[]>([]);
  const searchKey = scope + ':' + term;
  const [lastSearch, setLastSearch] = useState(searchKey);
  if (searchKey !== lastSearch) {
    setLastSearch(searchKey);
    setHits(undefined);
    setMatches([]);
    setSearchFailed(false);
  }
  useEffect(() => {
    if (['项目', '本对话', '议题', '已收纳'].includes(scope) || (!term && scope === '对话')) return;
    const controller = new AbortController();
    const { signal } = controller;
    const timer = window.setTimeout(async () => {
      try {
        if (scope === '对话') {
          const { data } = await api.get<string[]>('/ai/history/', { params: { summary: 1, search: term }, signal });
          if (!signal.aborted) setMatches(data);
        }
        const data: SearchHit[] = scope === '笔记'
          ? (await notesApi.lookup({ q: term }, signal)).map(note => ({ id: String(note.id), title: note.title || t('未命名笔记') }))
          : (await api.get<SearchHit[]>('/ai/chat/references/', { params: { kind: scope, q: term }, signal })).data;
        if (!signal.aborted) setHits(data);
      } catch { if (!signal.aborted) setSearchFailed(true); }
    }, 220);
    return () => { controller.abort(); window.clearTimeout(timer); };
  }, [term, scope]);
  const [searchOpen, setSearchOpen] = useState(false);
  const results = useRef<HTMLElement>(null);
  const captureResults = useListReflow(isMobile && searchOpen ? results : undefined, query);
  const [editing, setEditing] = useState<{ id?: number; sectionId?: number; name: string; instructions: string; files: File[]; planning?: boolean; closed?: boolean; conversationId?: string; folder?: boolean } | null>(null);
  const saveFolder = useRef<() => Promise<boolean>>(null);
  const [savingProject, setSavingProject] = useState(false);
  const projectNameInput = useRef<HTMLInputElement>(null);
  const closeProjectEditor = () => setEditing(current => current && { ...current, files: [], closed: true });
  const [deleting, setDeleting] = useState<DeleteTarget | null>(null);
  const [queuedDelete, setQueuedDelete] = useState<DeleteTarget | null>(null);
  const [deletingPending, setDeletingPending] = useState(false);
  const deleteTimer = useRef<number | undefined>(undefined);
  const deleteSlot = useRef<HTMLDivElement>(null);
  const [expandedProjects, setExpandedProjects] = useState<Record<number, boolean>>({});
  const setExpanded = (id: number, open: boolean) => setExpandedProjects(previous => ({ ...previous, [id]: open }));
  const [renaming, setRenaming] = useState<{ session: ConversationSession; name: string; subject?: boolean } | null>(null);
  const [updating, setUpdating] = useState(false);
  const [pinnedFeedback, setPinnedFeedback] = useState<number>();
  const listRef = useRef<HTMLElement>(null);
  const captureDeleteLayout = useListReflow(listRef, JSON.stringify([
    controls.projects.map(project => project.id), sessions.map(session => session.id),
    queuedDelete && ('session' in queuedDelete ? queuedDelete.session.id : queuedDelete.projectId),
  ]), deleteReflow);
  const pinMove = useRef<{ id: number; pinned: boolean; before: Map<string, DOMRect> }>(undefined);
  const location = useLocation();
  const [searchParams, setSearchParams] = useSearchParams();
  const personalSpace = isPersonalWorkspace();
  const newAction = searchParams.get('new');
  const fromChat = searchParams.get('from');
  const createFrom = (session: ConversationSession, planning = !personalSpace) => {
    const files = personalSpace && session.id === activeSessionId ? projectFiles : [];
    const name = files[0]?.name.replace(/\.[^.]+$/, '') || session.title || session.label;
    setSearchOpen(false);
    setEditing({ conversationId: session.conversationId, name: name.slice(0, 60), instructions: '', files, planning });
  };
  const planNewProject = searchParams.get('planning') === '1' || !personalSpace;
  const commitDelete = useEffectEvent(async (target: DeleteTarget) => {
    // Deleting the active project can remount the sidebar in free chat.
    captureDeleteLayout('projectId' in target && controls.projectId === target.projectId ? `project:${target.projectId}` : undefined);
    setDeletingPending(true);
    try {
      if ('projectId' in target) await controls.remove(target.projectId);
      else await onDelete?.(target.session);
    } finally {
      setQueuedDelete(null);
      setDeletingPending(false);
    }
  });
  useEffect(() => {
    if (!queuedDelete) return;
    deleteTimer.current = window.setTimeout(() => void commitDelete(queuedDelete), DELETE_UNDO_MS);
    return () => window.clearTimeout(deleteTimer.current);
  }, [queuedDelete]);
  const cancelDelete = () => {
    captureDeleteLayout();
    window.clearTimeout(deleteTimer.current);
    setQueuedDelete(null);
  };
  const deleteFeedback = queuedDelete && <div ref={deleteSlot} className="w-full min-w-0">
    <InlineUndoBar message={deletingPending ? t('删除中…') : t('可撤销删除「{0}」', { 0: queuedDelete.name })}
      undoLabel={t('撤销')} durationMs={DELETE_UNDO_MS} onUndo={cancelDelete} pending={deletingPending} />
  </div>;
  useEffect(() => {
    if (!['chat', 'project'].includes(newAction || '')) return;
    const timer = window.setTimeout(() => {
      if (!claimMenuRequest(location.key)) return;
      if (newAction === 'chat') onNew();
      else if (fromChat) {
        if (current?.conversationId === fromChat && !current.projectId) createFrom(current, true);
        else toast.error(t('请从当前自由对话新建项目。'));
      } else setEditing({ name: '', instructions: '', files: [], planning: planNewProject });
      setSearchParams(previous => { const next = new URLSearchParams(previous); next.delete('new'); next.delete('planning'); next.delete('from'); return next; }, { replace: true });
    }, 0);
    return () => window.clearTimeout(timer);
  }, [newAction, location.key, onNew, setSearchParams, claimMenuRequest, planNewProject, fromChat, current, projectFiles]);
  const projectsId = useId();
  // Keep block chats available through the graph, including older sessions matched after loading it.
  const all = sessions
    .filter(session => session.learningActivity?.block_id == null && !projectNavigation?.blockIdBySession.has(session.id))
    .reverse().sort((a, b) => Number(!!b.isPinned) - Number(!!a.isPinned));
  const ordered = all.filter(row => !row.isArchived);
  const historyGroups = new Map<string, ConversationSession[]>();
  if (mobileHistory) {
    const day = new Date();
    const today = day.setHours(0, 0, 0, 0);
    const yesterday = day.setDate(day.getDate() - 1);
    for (const session of ordered) {
      if (session.projectArchived) continue;
      if (queuedDelete && 'session' in queuedDelete && queuedDelete.session.id === session.id) continue;
      const time = Date.parse(session.lastTime);
      const key = session.isPinned ? t('已置顶') : time >= today ? t('今天') : time >= yesterday ? t('昨天') : t('更早');
      const group = historyGroups.get(key);
      if (group) group.push(session);
      else historyGroups.set(key, [session]);
    }
  }
  const filtered = (scope === '已收纳' ? all.filter(row => row.isArchived) : scope === '对话' ? (term ? all : ordered) : [])
    .filter(session => matches.includes(session.conversationId ?? '') || [session.title, session.label, ...session.messages.map(message => message.content)].join(' ').toLowerCase().includes(term));
  const found: SearchHit[] = scope === '本对话' || scope === '议题' ? (current?.messages ?? []).flatMap((row, index, rows) => {
    if (!row.id || row.toolStep || row.streaming) return [];
    const topic = row.metadata?.topic_title || row.metadata?.ulp?.title;
    const marked = row.metadata?.important;
    const starts = row.role === 'user' && (row.metadata?.topic_start || index === 0 ||
      Date.parse(row.timestamp || '') - Date.parse(rows[index - 1]?.timestamp || '') >= 30 * 60 * 1000);
    if (scope === '议题' && !topic && !starts && !marked) return [];
    if (!term && scope === '本对话' && row.role !== 'user' && !marked) return [];
    const title = (marked ? '★ ' : '') + (topic || (row.role === 'user' ? t('我') : t('小宇')));
    if (term && !(title + ' ' + row.content).toLowerCase().includes(term)) return [];
    return [{ id: String(row.id), conversation_id: current?.conversationId, title, text: row.content }];
  })
    : scope === '项目' ? controls.projects.filter(row => row.name.toLowerCase().includes(term)).map(row => ({ project_id: row.id, title: row.name }))
    : scope === '已收纳' || (scope === '对话' && !term) ? [] : hits ?? [];
  const uncategorized = ordered.filter(session => !controls.projects.some(project => project.id === session.projectId));
  const select = (session: ConversationSession) => {
    if (searchOpen && session.projectId) setExpanded(session.projectId, true);
    onSelect(session);
    setSearchOpen(false);
  };
  const openHit = (hit: SearchHit) => {
    if (hit.conversation_id) {
      const row = sessions.find(session => session.conversationId === hit.conversation_id);
      if (!row) return;
      select(row);
      setSearchParams(previous => { previous.set('message', hit.id!); return previous; }, { replace: true });
    } else if (scope === '笔记') navigate('/notes/' + hit.id);
    else if (hit.project_id) {
      const params = new URLSearchParams({ project: String(hit.project_id) });
      if (scope === '资料') {
        params.set('source', hit.id!);
        if (hit.chunk_id) params.set('chunk', String(hit.chunk_id));
      }
      if (scope === '学习成果') {
        if (hit.id?.startsWith('outcome-')) params.set('learning_view', 'report');
        else params.set('artifact', hit.id!);
      }
      if (scope === '知识点' && hit.block_id) params.set('block', String(hit.block_id));
      if (scope !== '项目' && !params.has('learning_view')) params.set('resourceProject', String(hit.project_id));
      navigate('/xiaoyu?' + params);
    }
    setSearchOpen(false);
  };
  const update = async (session: ConversationSession, patch: ConversationPatch) => {
    if (updating) return false;
    setUpdating(true);
    try { return await onUpdate(session, patch); }
    finally { setUpdating(false); }
  };
  useLayoutEffect(() => {
    const move = pinMove.current;
    if (!move || !sessions.some(session => session.id === move.id && !!session.isPinned === move.pinned)) return;
    pinMove.current = undefined;
    playFlipFromSnapshot(listRef.current, '[data-session-row-id]', 'data-session-row-id', move.before);
    setPinnedFeedback(move.id);
  }, [sessions, listRef]);
  useEffect(() => {
    if (pinnedFeedback === undefined) return;
    const timer = window.setTimeout(() => setPinnedFeedback(undefined), 1600);
    return () => window.clearTimeout(timer);
  }, [pinnedFeedback]);
  const updatePin = async (session: ConversationSession) => {
    if (updating) return;
    const move = { id: session.id, pinned: !session.isPinned,
      before: captureRectsByKey(listRef.current, '[data-session-row-id]', 'data-session-row-id') };
    pinMove.current = move;
    if (!await update(session, { is_pinned: move.pinned }) && pinMove.current === move) pinMove.current = undefined;
  };
  const ProjectMenu = isMobile ? ContextMenu : DropdownMenu;
  const ProjectContent = isMobile ? ContextMenuContent : DropdownMenuContent;
  const ProjectItem = isMobile ? ContextMenuItem : DropdownMenuItem;
  const ProjectSeparator = isMobile ? ContextMenuSeparator : DropdownMenuSeparator;
  const sessionActions = (session: ConversationSession, context = false) => {
    const Item = context ? ContextMenuItem : DropdownMenuItem;
    const Separator = context ? ContextMenuSeparator : DropdownMenuSeparator;
    const Sub = context ? ContextMenuSub : DropdownMenuSub;
    const SubTrigger = context ? ContextMenuSubTrigger : DropdownMenuSubTrigger;
    const SubContent = context ? ContextMenuSubContent : DropdownMenuSubContent;
    return <>
        <Item disabled={updating || !session.conversationId} onSelect={() => { setSearchOpen(false); setRenaming({ session, name: session.title || session.label }); }}><PencilSimple size={15} />{t('重命名')}</Item>
        {!!session.projectId && <Item disabled={updating || !session.conversationId} onSelect={() => {
          setSearchOpen(false);
          setRenaming({ session, name: session.subject || '', subject: true });
        }}><Folder size={15} />{t('设置科目分区')}</Item>}
        <Item disabled={updating || !session.conversationId} onSelect={() => void updatePin(session)}><PushPin size={15} />{session.isPinned ? t('取消置顶') : t('置顶')}</Item>
        <Item disabled={updating || !session.conversationId} onSelect={() => void update(session, { is_archived: !session.isArchived })}>
          <Folder size={15} />{session.isArchived ? t('移出收纳') : t('收纳对话')}</Item>
        <Sub><SubTrigger disabled={updating || controls.error || !session.conversationId || !!session.hasTeaching || !!latestTeaching(session.messages)}><Folder size={15} className="mr-2" />{t('移动到项目')}</SubTrigger><SubContent className="um-native-menu">
          {!session.projectId && <Item onSelect={() => createFrom(session)}>{t('用这段对话新建项目')}</Item>}
          <Item disabled={!session.projectId} onSelect={() => void update(session, { project_id: null })}>{t('自由对话')}</Item>
          {controls.projects.map(project => <Item key={project.id} disabled={session.projectId === project.id} onSelect={() => { setExpanded(project.id, true); void update(session, { project_id: project.id }); }}>{project.name}</Item>)}
        </SubContent></Sub>
        {onDelete && <><Separator /><Item className="um-agent-menu-danger" disabled={!!queuedDelete} onSelect={() => setDeleting({ session, name: session.title || session.label })}><Trash size={15} />{t('删除对话')}</Item></>}
    </>;
  };
  const renderSession = (session: ConversationSession, { search = false, active = session.id === activeSessionId }: {
    search?: boolean;
    active?: boolean;
  } = {}) => {
    if (!search && queuedDelete && 'session' in queuedDelete && queuedDelete.session.id === session.id)
      return isMobile ? null : <li key={session.id}>{deleteFeedback}</li>;
    const thinking = session.conversationId ? thinkingIds?.includes(session.conversationId) : false;
    const unread = session.conversationId ? unreadIds?.has(session.conversationId) : false;
    const title = session.title || session.label;
    const projectName = (search || mobileHistory) && session.projectId
      ? [controls.projects.find(project => project.id === session.projectId)?.name, session.subject].filter(Boolean).join(' · ') : undefined;
    return <ContextMenu key={session.id}><ContextMenuTrigger asChild><li data-active={active} data-session-row-id={search ? undefined : session.id} data-reflow-row={`session:${session.id}`}
      data-motion-highlight={!search && pinnedFeedback === session.id || undefined}>
    <button data-session-select aria-current={active ? 'page' : undefined} onClick={() => select(session)} title={t('{0} · {1} 条', { 0: title, 1: session.messageCount ?? session.messages.length })}>
      <span className="um-agent-session-title">{session.isPinned && <PushPin size={12} className="inline-block mr-1" aria-label={t('已置顶')} />}<span className="um-agent-session-name">{title}</span>{thinking ? <span className="um-agent-session-thinking" role="status" aria-label={t('正在思考')} title={t('正在思考')} /> : unread ? <span className="um-agent-unread-dot" role="status" aria-label={t('有新回复')} title={t('有新回复')} /> : null}</span>
      {search ? <span className="um-agent-session-meta">{projectName || t('自由对话')} · {session.lastTime ? new Date(session.lastTime).toLocaleDateString(getLocale()) : ''}</span>
        : projectName && <span className="um-agent-session-meta">{projectName}</span>}
    </button>
    {!isMobile && <DropdownMenu><DropdownMenuTrigger asChild><button className="um-agent-session-menu um-agent-icon-button" aria-label={t('对话菜单：{0}', { 0: session.title || session.label })}><DotsThree size={18} /></button></DropdownMenuTrigger>
      <DropdownMenuContent className="um-native-menu" align="start" onCloseAutoFocus={event => { if (renaming) event.preventDefault(); }}>
        {sessionActions(session)}
      </DropdownMenuContent>
    </DropdownMenu>}
  </li></ContextMenuTrigger><ContextMenuContent className="um-native-menu" onCloseAutoFocus={event => { if (renaming) event.preventDefault(); }}>{sessionActions(session, true)}</ContextMenuContent></ContextMenu>;
  };
  const filePicker = editing && editing.id === undefined && personalSpace &&
    <SourceFilePicker pending={controls.pending} onUpload={files => setEditing({ ...editing,
      name: editing.name || files[0]?.name.replace(/\.[^.]+$/, '').slice(0, 60) || '',
      files: [...editing.files, ...files] })} />;
  const searchDialog = (
      <Dialog.Root open={searchOpen} onOpenChange={setSearchOpen}>
        <Dialog.Trigger asChild><button className="um-agent-icon-button" aria-label={t('搜索对话')} title={t('搜索对话')}><MagnifyingGlass size={isMobile ? 18 : 16} /></button></Dialog.Trigger>
        <Dialog.Portal><Dialog.Overlay className="um-agent-search-overlay" onTouchEnd={isMobile ? event => event.preventDefault() : undefined} /><Dialog.Content className="um-native-agent um-agent-search-dialog" onCloseAutoFocus={() => { setQuery(''); setMatches([]); setScope('对话'); }}>
          <Dialog.Title className="sr-only">{t('搜索对话')}</Dialog.Title><Dialog.Description className="sr-only">{t('按标题或对话内容搜索所有项目。')}</Dialog.Description>
          <div className={isMobile ? 'um-mobile-history-search' : 'um-agent-search'}>
            <label className={isMobile ? 'um-agent-search' : 'contents'}>
              <MagnifyingGlass size={18} />
              <input autoFocus type={isMobile ? 'search' : 'text'} value={query} onChange={event => {
                if (isMobile && results.current) {
                  results.current.scrollTop = 0;
                  captureResults();
                }
                setMatches([]);
                setQuery(event.target.value);
              }} placeholder={t('搜索标题或正文…')} aria-label={t('搜索标题或对话内容')} />
            </label>
            <Dialog.Close asChild><button className={isMobile ? undefined : 'um-agent-icon-button'} aria-label={t('关闭搜索')}>{isMobile ? t('取消') : <X size={16} />}</button></Dialog.Close>
          </div>
          <div className="flex flex-wrap gap-1 border-b p-2 text-xs">{searchTabs.map(tab =>
            <button key={tab} className="rounded-md px-2 py-1.5 aria-pressed:bg-muted" aria-pressed={scope === tab}
              onClick={() => { setScope(tab); setHits(undefined); setMatches([]); }}>{t(tab)}</button>)}</div>
          <nav ref={results} aria-label={t('搜索结果')}>
            {found.map(hit => {
              const at = Math.max(0, (hit.text?.toLowerCase().indexOf(term) ?? 0) - 22);
              const snippet = hit.text?.slice(at, at + 160);
              const canOpen = hit.conversation_id ? sessions.some(row => row.conversationId === hit.conversation_id) : scope === '笔记' || hit.project_id;
              const content = <><span className="line-clamp-1">{hit.title} {hit.locator}</span>
                {snippet && !hit.title.includes(snippet) && <small className="line-clamp-2 text-muted-foreground">{snippet}</small>}</>;
              return canOpen ? <button key={hit.id || hit.project_id} onClick={() => openHit(hit)}
                className="block w-full rounded-lg p-2 text-left text-sm hover:bg-muted">{content}</button>
                : <details key={hit.id} className="p-2 text-sm"><summary>{hit.title}</summary>{hit.text}</details>;
            })}
            <ul>{filtered.map(session => renderSession(session, { search: true }))}</ul>
            {searchFailed ? <p role="alert">{t('搜索失败，请重试。')}</p> : !found.length && !filtered.length &&
              <p className="um-agent-empty">{!hits && !['项目', '已收纳', '本对话', '议题'].includes(scope) && (term || scope !== '对话') ? t('搜索中…') : t('暂无匹配内容')}</p>}
          </nav>
        </Dialog.Content></Dialog.Portal>
      </Dialog.Root>
  );
  return <aside className="um-agent-sessions" aria-label={t('历史对话')}>
    {searchHost ? createPortal(searchDialog, searchHost) : <header>
      {isMobile ? <div className="um-mobile-directory-switch" role="group" aria-label={t('会话列表')}>
        <SegmentedHighlight />
        <button type="button" data-segment-selected={mobileHistory || undefined} aria-pressed={mobileHistory} onClick={() => setShowProjects(false)}>{getLocale() === 'en' ? t('记录') : t('历史对话')}</button>
        <button type="button" data-segment-selected={showProjects || undefined} aria-pressed={showProjects} onClick={() => setShowProjects(true)}>{t('项目')}</button>
      </div> : <h2>{t('对话')}</h2>}
      <div className="um-agent-session-actions">
        {(!isMobile || mobileHistory) && <>
          <button className="um-agent-icon-button" data-session-new onClick={() => onNew()} aria-label={t('开始新对话')} title={t('新对话')}>
            {isMobile ? <PencilSimpleLine size={20} /> : <NotePencil size={18} />}
          </button>
          {searchDialog}
        </>}
      </div>
    </header>}
    {isMobile && deleteFeedback}
    <nav key={mobileHistory ? 'history' : 'projects'} ref={listRef} aria-label={t('会话列表')}>
      {(!isMobile || mobileHistory) && <SegmentedHighlight vertical />}
      {mobileHistory ? <>
        {Array.from(historyGroups, ([label, group]) => <section key={label}>
          {historyGroups.size > 1 && <h3 className="um-agent-section-label">{label}</h3>}
          <ul>{group.map(session => renderSession(session))}</ul>
        </section>)}
        {!ordered.length && <p className="um-agent-empty">{t('暂无历史对话')}</p>}
      </> : <ProjectSections controls={controls} onCreateProject={sectionId => setEditing({ sectionId, name: '', instructions: '', files: [], planning: !personalSpace })}>
        {(project, moveMenu, dragHandle) => {
          if (queuedDelete && 'projectId' in queuedDelete && queuedDelete.projectId === project.id)
            return isMobile ? null : <section key={project.id} className="um-agent-project">{deleteFeedback}</section>;
          const expanded = expandedProjects[project.id] ?? (controls.projectId === project.id);
          const toggle = () => setExpanded(project.id, !expanded);
          const newChat = () => { setExpanded(project.id, true); onNewInProject(project.id); };
          const contentId = `${projectsId}-${project.id}`;
          const projectSessions = ordered.filter(session => session.projectId === project.id);
          const subjects = [...new Set(projectSessions.map(row => row.subject || ''))];
          const navigation = projectNavigation?.projectId === project.id ? projectNavigation : undefined;
          const openGraph = navigation?.onOpenGraph ?? (onOpenProjectGraph ? () => onOpenProjectGraph(project.id, 'graph') : undefined);
          const openIntake = navigation?.onOpenIntake ?? (onOpenProjectGraph ? () => onOpenProjectGraph(project.id, 'graph') : openGraph);
          const entry = <button className="um-learning-project-entry" {...dragHandle} data-session-open={isMobile || !expanded || undefined} title={project.name}
            aria-expanded={isMobile ? undefined : expanded} aria-controls={isMobile ? undefined : contentId} onClick={() => {
            if (!isMobile) {
              toggle();
              if (expanded || controls.projectId === project.id) return;
            }
            if (onOpenProjectGraph) onOpenProjectGraph(project.id); else controls.open(project.id);
          }} aria-label={t('进入项目：{0}', { 0: project.name })}>{isMobile && <Folder size={16} />}<span>{project.name}</span></button>;
          return <section key={project.id} className="um-agent-project" aria-label={t('项目：{0}', { 0: project.name })}>
            <ProjectMenu>
              <div className="um-agent-project-heading" data-reflow-row={`project:${project.id}`} data-current={controls.projectId === project.id}>
                <button className="um-learning-project-disclosure" aria-label={t('{0}项目目录：{1}', { 0: expanded ? t('收起') : t('展开'), 1: project.name })} aria-expanded={expanded} aria-controls={contentId} onClick={toggle}>
                  {isMobile ? <CaretRight size={12} className="um-disclosure-chevron" /> : <><Folder size={17} /><FolderOpen size={17} /></>}
                </button>
                {isMobile ? <ContextMenuTrigger asChild>{entry}</ContextMenuTrigger> : entry}
                {!isMobile && <button className="um-agent-icon-button" data-session-new aria-label={t('在项目「{0}」中新建对话', { 0: project.name })} title={t('新建对话')} onClick={newChat}><NotePencil size={17} /></button>}
                {!isMobile && <DropdownMenuTrigger asChild><button className="um-agent-icon-button" aria-label={t('项目菜单：{0}', { 0: project.name })}><DotsThree size={18} /></button></DropdownMenuTrigger>}
              </div>
              <ProjectContent className="um-native-menu" align="start" collisionPadding={10} onCloseAutoFocus={event => { if (editing && !editing.closed) event.preventDefault(); }}>
                <ProjectItem data-session-new onSelect={newChat}><NotePencil size={15} />{t('在项目中新建对话')}</ProjectItem>
                {!isMobile && openGraph && !project.has_knowledge_graph && <ProjectItem data-session-open onSelect={() => {
                  setExpanded(project.id, true);
                  openIntake?.();
                }}><MapTrifold size={15} />{t('生成知识图谱')}</ProjectItem>}
                <ProjectItem onSelect={() => navigate('/xiaoyu?project=' + project.id + '&learning_view=path')}>{t('学习路径')}</ProjectItem>
                <ProjectItem onSelect={() => setEditing({ id: project.id, name: project.name, instructions: project.instructions || '', files: [] })}><PencilSimple size={15} />{t('项目设置')}</ProjectItem>
                <ProjectItem disabled={controls.pending} onSelect={() => void controls.archive(project.id, !project.is_archived)}>
                  {t(project.is_archived ? '重新启用项目' : '归档项目')}
                </ProjectItem>
                {moveMenu}
                <ProjectSeparator /><ProjectItem className="um-agent-menu-danger" disabled={controls.pending || !!queuedDelete} onSelect={() => setDeleting({ projectId: project.id, name: project.name })}><Trash size={15} />{t('删除项目')}</ProjectItem>
              </ProjectContent>
            </ProjectMenu>
            <Collapse open={expanded} id={contentId}><ul className="um-agent-project-sessions">
              {openGraph && (!isMobile || project.has_knowledge_graph) && <li className="um-agent-project-graph-entry" data-empty={!project.has_knowledge_graph || undefined} data-reflow-row={`graph:${project.id}`} data-active={navigation?.graphActive}>
                <button type="button" data-session-open data-drop-target={navigation?.onDropExcerpt && droppingExcerpt || undefined}
                  onDragOver={event => {
                    if (!navigation?.onDropExcerpt || !event.dataTransfer.types.includes('application/x-unimind-excerpt')) return;
                    event.preventDefault();
                    event.dataTransfer.dropEffect = 'copy';
                    setDroppingExcerpt(true);
                  }}
                  onDragLeave={() => setDroppingExcerpt(false)}
                  onDrop={event => {
                    setDroppingExcerpt(false);
                    const text = event.dataTransfer.getData('application/x-unimind-excerpt').trim();
                    if (!text || !navigation?.onDropExcerpt) return;
                    event.preventDefault();
                    navigation.onDropExcerpt(text);
                  }}
                  onClick={project.has_knowledge_graph ? openGraph : openIntake} title={t(isMobile ? '章节列表' : project.has_knowledge_graph ? '查看知识图谱' : '生成知识图谱')} aria-current={navigation?.graphActive ? 'page' : undefined}>
                  <span className="um-agent-session-title">
                    {isMobile ? null : project.has_knowledge_graph ? <MapTrifold size={15} aria-hidden /> : (
                      <svg width="15" height="15" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeDasharray="2 1.5" strokeLinecap="round" aria-hidden>
                        <path d="M1.5 2.5 6 4l4-1.5L14.5 4v9.5L10 12l-4 1.5L1.5 12zM6 4v9.5M10 2.5V12" />
                      </svg>
                    )}
                    <span className="um-agent-session-name">{t(isMobile ? '章节列表' : '知识图谱')}</span>
                  </span>
                </button>
              </li>}
              {subjects.flatMap(subject => [
                (subject || subjects.length > 1) && <li key={'subject:' + subject} className="um-agent-section-label">{subject || t('未分区')}</li>,
                ...projectSessions.filter(row => (row.subject || '') === subject).map(session => renderSession(session, {
                  active: !navigation?.graphActive && navigation?.activeBlockId === undefined && session.id === activeSessionId,
                })),
              ])}
              {!openGraph && !projectSessions.length && <li className="um-agent-project-empty"><button data-session-new onClick={() => onNewInProject(project.id)}>{t('开始对话')}</button></li>}
            </ul></Collapse>
          </section>;
        }}
      </ProjectSections>}
      {!isMobile && <>
        <div className="um-agent-section-label"><span>{t('自由对话')}</span><button type="button" className="um-agent-icon-button" data-session-new aria-label={t('新建自由对话')} title={t('新建自由对话')} onClick={() => onNew()}><Plus size={15} /></button></div>
        <ul>{uncategorized.map(session => renderSession(session))}</ul>
        {!uncategorized.length && <p className="um-agent-project-hint">{t('暂无对话')}</p>}
      </>}
    </nav>
    <FormDialog open={renaming !== null} onOpenChange={open => { if (!open && !updating) setRenaming(null); }}>
      <DialogContent compact showClose={!updating}>
        <DialogHeader>
          <DialogTitle className="text-lg">{t(renaming?.subject ? '设置科目分区' : '重命名对话')}</DialogTitle>
          <DialogDescription className="sr-only">{t(renaming?.subject ? '选择已有科目或输入新科目，留空移出分区。' : '为此对话设置一个便于查找的名称。')}</DialogDescription>
        </DialogHeader>
        {renaming && <form onSubmit={async event => { event.preventDefault(); if (await update(renaming.session, renaming.subject ? { subject: renaming.name.trim() } : { title: renaming.name.trim() })) setRenaming(null); }}>
          {renaming.subject && <datalist id="um-project-subjects">
            {[...new Set(sessions.filter(row => row.projectId === renaming.session.projectId && row.subject).map(row => row.subject))].map(subject => <option key={subject} value={subject} />)}
          </datalist>}
          <Input autoFocus aria-label={t(renaming.subject ? '科目名称' : '对话名称')} required={!renaming.subject} maxLength={renaming.subject ? 60 : 120}
            list={renaming.subject ? 'um-project-subjects' : undefined} placeholder={renaming.subject ? t('选择或输入科目，留空移出分区') : undefined} value={renaming.name} disabled={updating}
            className="mb-5" onChange={event => setRenaming({ ...renaming, name: event.target.value })} />
          <DialogFooter>
            <Button type="button" variant="outline" disabled={updating} onClick={() => setRenaming(null)}>{t('取消')}</Button>
            <MorphButton type="submit" status={updating ? 'loading' : 'idle'} disabled={!renaming.subject && !renaming.name.trim()}
              idleLabel={t('保存')} loadingLabel={t('保存中…')} />
          </DialogFooter>
        </form>}
      </DialogContent>
    </FormDialog>
    <Dialog.Root open={!!editing && !editing.closed} onOpenChange={open => { if (!open && !controls.pending && !savingProject) closeProjectEditor(); }}>
      <Dialog.Portal><Dialog.Overlay className="um-agent-project-overlay um-agent-project-sheet-overlay" /><Dialog.Content className="um-native-agent um-agent-project-dialog um-agent-project-sheet um-agent-project-editor" aria-describedby={undefined}
        onOpenAutoFocus={event => {
          if (isMobile && editing?.id === undefined) {
            event.preventDefault();
            projectNameInput.current?.focus({ preventScroll: true });
          }
        }}>
        {!controls.pending && editing && !editing.id && !editing.name && !editing.instructions && !editing.files.length &&
          <MobileDismissHandle onDismiss={closeProjectEditor} />}
        <header className="um-agent-project-sheet-header">
          <Dialog.Title>{editing?.id === undefined ? t('新建项目') : t('项目设置')}</Dialog.Title>
          {isMobile && <Dialog.Close asChild><button className="um-agent-icon-button" aria-label={t('关闭')} disabled={controls.pending}><X size={18} /></button></Dialog.Close>}
        </header>
        {editing && <form onSubmit={async event => {
          event.preventDefault();
          if (savingProject) return;
          setSavingProject(true);
          try {
            const saved = editing.id === undefined ? await controls.create(editing.name, editing.instructions, !!editing.planning, editing.files, editing.sectionId, editing.conversationId, editing.folder) : await controls.update(editing.id, editing.name, editing.instructions);
            if (saved && (!saveFolder.current || await saveFolder.current())) closeProjectEditor();
          } finally { setSavingProject(false); }
        }}>
          <div className="um-agent-project-fields">
            <label>
              {(!isMobile || editing.id !== undefined) && t('项目名称')}
              <input ref={projectNameInput} autoFocus={!isMobile} required aria-label={t('项目名称')}
                placeholder={isMobile ? t('项目名称，如公司金融') : t('例如：金融学考研复习')}
                maxLength={60} value={editing.name} disabled={controls.pending} onChange={event => setEditing({ ...editing, name: event.target.value })} />
            </label>
            {filePicker && (!isMobile || editing.files.length > 0) && <fieldset className="mb-4 min-w-0">
              {!isMobile && <><legend className="mb-2 font-medium">{t('附件与资料（选填）')}</legend>{filePicker}</>}
              {editing.files.length > 0 && <ul className="mt-2 max-h-32 overflow-y-auto">
                {editing.files.map((file, index) => <li key={index} className="flex items-center gap-2">
                  <span className="min-w-0 flex-1 truncate" title={file.name}>{file.name}</span>
                  <button type="button" className="um-agent-icon-button" aria-label={t('移除 {0}', { 0: file.name })} disabled={controls.pending}
                    onClick={() => setEditing({ ...editing, files: editing.files.filter((_, i) => i !== index) })}><X size={16} /></button>
                </li>)}
              </ul>}
              {controls.uploadProgress !== null && <SourceUploadProgress percent={controls.uploadProgress} />}
            </fieldset>}
            {editing.conversationId && <p className="mb-3 text-sm text-muted-foreground">{t('创建后，这段对话和原有讨论将移入新项目。')}</p>}
            {editing.id === undefined && !isMobile && personalSpace && window.unimindDesktop?.projectFiles &&
              <label><input type="checkbox" checked={!!editing.folder} disabled={controls.pending}
                onChange={event => setEditing({ ...editing, folder: event.target.checked })} />{t('创建后选择并关联本地文件夹')}</label>}
            {editing.id !== undefined &&
              <label>{t('项目背景与要求（选填）')}<textarea aria-label={t('项目背景与要求')} maxLength={4000} rows={isMobile ? 2 : 3} value={editing.instructions} disabled={controls.pending} onChange={event => setEditing({ ...editing, instructions: event.target.value })} /></label>}
            {editing.id !== undefined && !isMobile && personalSpace && window.unimindDesktop?.projectFiles &&
              <ProjectFolderSettings ref={saveFolder} key={editing.id} projectId={editing.id} disabled={controls.pending || savingProject} />}
          </div>
          <footer>
            {isMobile ? filePicker : <button className="um-agent-button" type="button" onClick={closeProjectEditor} disabled={controls.pending || savingProject}>{t('取消')}</button>}
            <MorphButton type="submit" status={controls.pending || savingProject ? 'loading' : 'idle'} disabled={!editing.name.trim()}
              idleLabel={t(editing.id === undefined ? '创建项目' : '保存')} loadingLabel={t('保存中…')} />
          </footer>
        </form>}
      </Dialog.Content></Dialog.Portal>
    </Dialog.Root>
    <AlertDialog open={deleting !== null} onOpenChange={open => { if (!open) setDeleting(null); }}>
      <AlertDialogContent onCloseAutoFocus={() => deleteSlot.current?.querySelector('button')?.focus()}>
        <AlertDialogHeader>
          <AlertDialogTitle>{deleting && 'projectId' in deleting ? t('删除项目？') : t('删除对话？')}</AlertDialogTitle>
          <AlertDialogDescription>{deleting && 'projectId' in deleting ? t('「{0}」及其中的全部会话和消息将一起删除，无法恢复。', { 0: deleting.name }) : t('「{0}」的全部消息将删除，无法恢复。', { 0: deleting?.name })} {t('确认后可在 5 秒内撤销。')}</AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel>{t('取消')}</AlertDialogCancel>
          <AlertDialogAction variant="destructive" onClick={() => {
            if (!deleting || queuedDelete) return;
            setSearchOpen(false);
            captureDeleteLayout();
            setQueuedDelete(deleting);
          }}>{t('删除')}</AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  </aside>;
}
