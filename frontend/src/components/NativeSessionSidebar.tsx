import { getLocale, t, useLocale } from '@/i18n';
import { useEffect, useId, useState } from 'react';
import { useLocation, useSearchParams } from 'react-router-dom';
import { MagnifyingGlass, Plus, Trash, CaretRight, Folder, DotsThree, MapTrifold, PencilSimple, NotePencil, PushPin, X } from '@phosphor-icons/react';
import { Collapse } from './ui/collapse';
import * as Dialog from '@radix-ui/react-dialog';
import * as AlertDialog from '@radix-ui/react-alert-dialog';
import { DropdownMenu, DropdownMenuTrigger, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuSub, DropdownMenuSubTrigger, DropdownMenuSubContent } from './ui/dropdown-menu';
import { ContextMenu, ContextMenuTrigger, ContextMenuContent, ContextMenuItem, ContextMenuSeparator, ContextMenuSub, ContextMenuSubTrigger, ContextMenuSubContent } from './ui/context-menu';
import type { SessionSidebarProps } from './SessionSidebar';
import type { ConversationPatch, ConversationSession } from '@/hooks/useAgentConversation';
import { isPersonalWorkspace } from '@/lib/workbenchMode';
import { useIsMobile } from '@/lib/useIsMobile';
import type { ConversationProjectControls } from '@/hooks/useConversationProjects';

export interface ProjectSidebarBlock {
  id: number;
  title: string;
  status: 'completed' | 'active' | 'unstarted';
  session: ConversationSession;
}

export interface ProjectSidebarNavigation {
  projectId: number;
  graphActive: boolean;
  activeBlockId?: number;
  blocks: readonly ProjectSidebarBlock[];
  onOpenGraph: () => void;
  onOpenBlock: (blockId: number) => void;
}

interface Props extends SessionSidebarProps {
  initialInstructions?: string;
  claimMenuRequest: (key: string) => boolean;
  projectControls: ConversationProjectControls;
  projectNavigation?: ProjectSidebarNavigation;
  onOpenProjectGraph?: (projectId: number) => void;
  onNewInProject: (id: number) => void;
  onUpdate: (session: ConversationSession, patch: ConversationPatch) => Promise<boolean>;
}

const blockStatusLabels = { completed: '已掌握', active: '进行中', unstarted: '未开始' } as const;

function BlockStatus({ status }: { status: ProjectSidebarBlock['status'] }) {
  const label = t(blockStatusLabels[status]);
  return <span className="um-agent-block-status" data-mastery={status} role="img" aria-label={label} title={label} />;
}

export default function NativeSessionSidebar({ sessions, activeSessionId, thinkingIds, unreadIds, onSelect, onDelete, onNew, projectControls: controls, projectNavigation, onOpenProjectGraph, onNewInProject, onUpdate, claimMenuRequest, initialInstructions }: Props) {
  useLocale();
  const isMobile = useIsMobile();
  const [query, setQuery] = useState('');
  const [searchOpen, setSearchOpen] = useState(false);
  const [editing, setEditing] = useState<{ id?: number; name: string; instructions: string; planning?: boolean; closed?: boolean } | null>(null);
  const closeProjectEditor = () => setEditing(current => current && { ...current, closed: true });
  const [deleting, setDeleting] = useState<{ projectId: number; name: string } | { session: ConversationSession; name: string } | null>(null);
  const [deletingPending, setDeletingPending] = useState(false);
  const [closedProjects, setClosedProjects] = useState<number[]>([]);
  const [renaming, setRenaming] = useState<{ session: ConversationSession; name: string } | null>(null);
  const [updating, setUpdating] = useState(false);
  const location = useLocation();
  const [searchParams, setSearchParams] = useSearchParams();
  const personalSpace = isPersonalWorkspace();
  const creatingPersonalProject = personalSpace && editing?.id === undefined;
  const newAction = searchParams.get('new');
  const planNewProject = searchParams.get('planning') === '1' || !personalSpace;
  useEffect(() => {
    if (!['chat', 'project'].includes(newAction || '')) return;
    const timer = window.setTimeout(() => {
      if (!claimMenuRequest(location.key)) return;
      if (newAction === 'chat') onNew();
      else setEditing({ name: '', instructions: initialInstructions || '', planning: planNewProject });
      setSearchParams(previous => { const next = new URLSearchParams(previous); next.delete('new'); next.delete('planning'); return next; }, { replace: true });
    }, 0);
    return () => window.clearTimeout(timer);
  }, [newAction, location.key, onNew, setSearchParams, claimMenuRequest, planNewProject]);
  const projectsId = useId();
  const ordered = [...sessions].reverse().sort((a, b) => Number(!!b.isPinned) - Number(!!a.isPinned));
  const filtered = ordered.filter(session => [session.title, session.label, ...session.messages.map(message => message.content)].join(' ').toLowerCase().includes(query.trim().toLowerCase()));
  const uncategorized = ordered.filter(session => !controls.projects.some(project => project.id === session.projectId));
  const matchedBlockSessionIds = new Set(projectNavigation?.blocks.map(block => block.session.id));
  const select = (session: ConversationSession) => { onSelect(session); setSearchOpen(false); };
  const update = async (session: ConversationSession, patch: ConversationPatch) => {
    if (updating) return false;
    setUpdating(true);
    try { return await onUpdate(session, patch); }
    finally { setUpdating(false); }
  };
  const sessionActions = (session: ConversationSession, context = false) => {
    const Item = context ? ContextMenuItem : DropdownMenuItem;
    const Separator = context ? ContextMenuSeparator : DropdownMenuSeparator;
    const Sub = context ? ContextMenuSub : DropdownMenuSub;
    const SubTrigger = context ? ContextMenuSubTrigger : DropdownMenuSubTrigger;
    const SubContent = context ? ContextMenuSubContent : DropdownMenuSubContent;
    const isBlockChat = session.learningActivity?.block_id != null || matchedBlockSessionIds.has(session.id);
    return <>
        <Item disabled={updating || !session.conversationId} onSelect={() => { setSearchOpen(false); setRenaming({ session, name: session.title || session.label }); }}><PencilSimple size={15} />{t('重命名')}</Item>
        <Item disabled={updating || !session.conversationId} onSelect={() => void update(session, { is_pinned: !session.isPinned })}><PushPin size={15} />{session.isPinned ? t('取消置顶') : t('置顶')}</Item>
        <Sub><SubTrigger disabled={isBlockChat || updating || controls.error || !session.conversationId}><Folder size={15} className="mr-2" />{t('移动到项目')}</SubTrigger><SubContent className="um-native-menu">
          <Item disabled={!session.projectId} onSelect={() => void update(session, { project_id: null })}>{t('自由对话')}</Item>
          {controls.projects.map(project => <Item key={project.id} disabled={session.projectId === project.id} onSelect={() => { setClosedProjects(previous => previous.filter(id => id !== project.id)); void update(session, { project_id: project.id }); }}>{project.name}</Item>)}
        </SubContent></Sub>
        {onDelete && <><Separator /><Item className="um-agent-menu-danger" onSelect={() => setDeleting({ session, name: session.title || session.label })}><Trash size={15} />{t('删除对话')}</Item></>}
    </>;
  };
  const renderSession = (session: ConversationSession, { search = false, block, mastery = block?.status, active = session.id === activeSessionId, onOpen = () => select(session) }: {
    search?: boolean;
    block?: ProjectSidebarBlock;
    mastery?: ProjectSidebarBlock['status'];
    active?: boolean;
    onOpen?: () => void;
  } = {}) => {
    const thinking = session.conversationId ? thinkingIds?.includes(session.conversationId) : false;
    const unread = session.conversationId ? unreadIds?.has(session.conversationId) : false;
    const title = block?.title || session.title || session.label;
    return <ContextMenu key={block ? `block-${block.id}` : session.id}><ContextMenuTrigger asChild><li data-active={active}>
    <button data-session-select aria-current={active ? 'page' : undefined} onClick={onOpen} title={t('{0} · {1} 条', { 0: title, 1: session.messages.length })}>
      <span className="um-agent-session-title">{mastery && <BlockStatus status={mastery} />}{session.isPinned && <PushPin size={12} className="inline-block mr-1" aria-label={t('已置顶')} />}<span className="um-agent-session-name">{title}</span>{thinking ? <span className="um-agent-session-thinking" role="status" aria-label={t('正在思考')} title={t('正在思考')} /> : unread ? <span className="um-agent-unread-dot" role="status" aria-label={t('有新回复')} title={t('有新回复')} /> : null}</span>{search && <span className="um-agent-session-meta">{controls.projects.find(project => project.id === session.projectId)?.name || t('自由对话')} · {session.lastTime ? new Date(session.lastTime).toLocaleDateString(getLocale()) : ''}</span>}
    </button>
    <DropdownMenu><DropdownMenuTrigger asChild><button className="um-agent-session-menu um-agent-icon-button" aria-label={t('对话菜单：{0}', { 0: session.title || session.label })}><DotsThree size={18} /></button></DropdownMenuTrigger>
      <DropdownMenuContent className="um-native-menu" align="start" onCloseAutoFocus={event => { if (renaming) event.preventDefault(); }}>
        {sessionActions(session)}
      </DropdownMenuContent>
    </DropdownMenu>
  </li></ContextMenuTrigger><ContextMenuContent className="um-native-menu" onCloseAutoFocus={event => { if (renaming) event.preventDefault(); }}>{sessionActions(session, true)}</ContextMenuContent></ContextMenu>;
  };
  const directoryActions = <div className="um-agent-session-actions">
      <button className="um-agent-icon-button" data-session-new onClick={onNew} aria-label={t('开始新对话')} title={t('新对话')}><NotePencil size={18} /></button>
      <Dialog.Root open={searchOpen} onOpenChange={open => { setSearchOpen(open); if (!open) setQuery(''); }}>
        <Dialog.Trigger asChild><button className="um-agent-icon-button" aria-label={t('搜索对话')} title={t('搜索对话')}><MagnifyingGlass size={18} /></button></Dialog.Trigger>
        <Dialog.Portal><Dialog.Overlay className="um-agent-search-overlay" /><Dialog.Content className="um-native-agent um-agent-search-dialog">
          <Dialog.Title className="sr-only">{t('搜索对话')}</Dialog.Title><Dialog.Description className="sr-only">{t('按标题或对话内容搜索所有项目。')}</Dialog.Description>
          <label className="um-agent-search"><MagnifyingGlass size={18} /><input autoFocus value={query} onChange={event => setQuery(event.target.value)} placeholder={t('搜索标题或对话内容…')} aria-label={t('搜索标题或对话内容')} /><Dialog.Close asChild><button className="um-agent-icon-button" aria-label={t('关闭搜索')}><X size={16} /></button></Dialog.Close></label>
          <nav aria-label={t('搜索结果')}><ul>{filtered.map(session => renderSession(session, { search: true }))}</ul>{!filtered.length && <p className="um-agent-empty">{query.trim() ? t('没有匹配的对话') : t('暂无对话')}</p>}</nav>
        </Dialog.Content></Dialog.Portal>
      </Dialog.Root>
    </div>;
  const projectInstructions = editing && <textarea aria-label={t(creatingPersonalProject ? '学习目标' : '项目背景与要求')}
    maxLength={4000} rows={creatingPersonalProject ? 3 : isMobile ? 2 : 5} value={editing.instructions} disabled={controls.pending}
    onChange={event => setEditing({ ...editing, instructions: event.target.value })} />;
  return <aside className="um-agent-sessions" aria-label={t('历史对话')}>
    <header><h2>{t('对话')}</h2>{directoryActions}</header>
    <nav aria-label={t('会话列表')}>
      <>
        <div className="um-agent-section-label"><span>{t('项目')}</span><button className="um-agent-icon-button" aria-label={t('创建项目')} title={t('创建项目')} disabled={controls.error} onClick={() => setEditing({ name: '', instructions: initialInstructions || '', planning: !personalSpace })}><Plus size={15} /></button></div>
        {controls.error && <button className="um-agent-project-retry" onClick={controls.reload}>{t('项目未加载，重试')}</button>}
        {controls.projects.map(project => {
          const closed = closedProjects.includes(project.id);
          const projectSessions = ordered.filter(session => session.projectId === project.id);
          const navigation = projectNavigation?.projectId === project.id ? projectNavigation : undefined;
          const openGraph = navigation?.onOpenGraph ?? (onOpenProjectGraph ? () => onOpenProjectGraph(project.id) : undefined);
          const otherSessions = projectSessions.filter(session => !matchedBlockSessionIds.has(session.id));
          const unlistedBlockSessions = otherSessions.filter(session => session.learningActivity?.block_id != null);
          const generalSessions = otherSessions.filter(session => session.learningActivity?.block_id == null);
          return <section key={project.id} className="um-agent-project" aria-label={t('项目：{0}', { 0: project.name })}>
            <div className="um-agent-project-heading" data-current={controls.projectId === project.id}>
              <button className="um-learning-project-disclosure" aria-label={t('{0}项目目录：{1}', { 0: closed ? t('展开') : t('收起'), 1: project.name })} aria-expanded={!closed} aria-controls={`${projectsId}-${project.id}`} onClick={() => setClosedProjects(previous => closed ? previous.filter(id => id !== project.id) : [...previous, project.id])}><CaretRight size={12} className="um-disclosure-chevron" /></button><button className="um-learning-project-entry" data-session-open title={project.name} onClick={() => controls.open(project.id)} aria-label={t('进入项目：{0}', { 0: project.name })}><Folder size={16} /><span>{project.name}</span></button>
              <button className="um-agent-icon-button" data-session-new aria-label={t('在项目「{0}」中新建对话', { 0: project.name })} title={t('新建对话')} onClick={() => { setClosedProjects(previous => previous.filter(id => id !== project.id)); onNewInProject(project.id); }}><NotePencil size={17} /></button>
              <DropdownMenu><DropdownMenuTrigger asChild><button className="um-agent-icon-button" aria-label={t('项目菜单：{0}', { 0: project.name })}><DotsThree size={18} /></button></DropdownMenuTrigger><DropdownMenuContent className="um-native-menu" align="start" onCloseAutoFocus={event => { if (editing && !editing.closed) event.preventDefault(); }}>
                <DropdownMenuItem data-session-new onSelect={() => { setClosedProjects(previous => previous.filter(id => id !== project.id)); onNewInProject(project.id); }}><NotePencil size={15} />{t('在项目中新建对话')}</DropdownMenuItem>
                <DropdownMenuItem onSelect={() => setEditing({ id: project.id, name: project.name, instructions: project.instructions || '' })}><PencilSimple size={15} />{t('项目设置')}</DropdownMenuItem>
                <DropdownMenuSeparator /><DropdownMenuItem className="um-agent-menu-danger" disabled={controls.pending} onSelect={() => setDeleting({ projectId: project.id, name: project.name })}><Trash size={15} />{t('删除项目')}</DropdownMenuItem>
              </DropdownMenuContent></DropdownMenu>
            </div>
            <Collapse open={!closed} id={`${projectsId}-${project.id}`}><ul className="um-agent-project-sessions">
              {openGraph && <li className="um-agent-project-graph-entry" data-active={navigation?.graphActive}>
                <button type="button" data-session-open onClick={openGraph} aria-current={navigation?.graphActive ? 'page' : undefined}>
                  <span className="um-agent-session-title"><MapTrifold size={15} aria-hidden /><span className="um-agent-session-name">{t('知识结构图谱')}</span></span>
                </button>
              </li>}
              {navigation?.blocks.map(block => renderSession(block.session, {
                block, active: navigation.activeBlockId === block.id, onOpen: () => navigation.onOpenBlock(block.id),
              }))}
              {[...unlistedBlockSessions, ...generalSessions].map(session => renderSession(session, {
                active: !navigation?.graphActive && navigation?.activeBlockId === undefined && session.id === activeSessionId,
                mastery: session.learningActivity?.block_id == null ? undefined
                  : session.messages.some(message => message.role === 'user') ? 'active' : 'unstarted',
              }))}
              {!navigation && !projectSessions.length && <li className="um-agent-project-empty"><button data-session-new onClick={() => onNewInProject(project.id)}>{t('开始对话')}</button></li>}
            </ul></Collapse>
          </section>;
        })}
        <div className="um-agent-section-label"><span>{t('自由对话')}</span><button type="button" className="um-agent-icon-button" data-session-new aria-label={t('新建自由对话')} title={t('新建自由对话')} onClick={() => onNew()}><Plus size={15} /></button></div>
      </>
      <ul>{uncategorized.map(session => renderSession(session))}</ul>
      {!uncategorized.length && <p className="um-agent-project-hint" data-empty-free={controls.projects.length > 0 || undefined}>{t('暂无对话')}</p>}
    </nav>
    <Dialog.Root open={renaming !== null} onOpenChange={open => { if (!open && !updating) setRenaming(null); }}>
      <Dialog.Portal><Dialog.Overlay className="um-agent-project-overlay" /><Dialog.Content className="um-native-agent um-agent-project-dialog">
        <Dialog.Title>{t('重命名对话')}</Dialog.Title><Dialog.Description className="sr-only">{t('为此对话设置一个便于查找的名称。')}</Dialog.Description>
        {renaming && <form onSubmit={async event => { event.preventDefault(); if (await update(renaming.session, { title: renaming.name.trim() })) setRenaming(null); }}>
          <label>{t('对话名称')}<input autoFocus required maxLength={120} value={renaming.name} disabled={updating} onChange={event => setRenaming({ ...renaming, name: event.target.value })} /></label>
          <footer><button className="um-agent-button" type="button" disabled={updating} onClick={() => setRenaming(null)}>{t('取消')}</button><button className="um-agent-button um-agent-button-primary" disabled={updating || !renaming.name.trim()} type="submit">{updating ? t('保存中…') : t('保存')}</button></footer>
        </form>}
      </Dialog.Content></Dialog.Portal>
    </Dialog.Root>
    <Dialog.Root open={!!editing && !editing.closed} onOpenChange={open => { if (!open && !controls.pending) closeProjectEditor(); }}>
      <Dialog.Portal><Dialog.Overlay className="um-agent-project-overlay um-agent-project-sheet-overlay" /><Dialog.Content className="um-native-agent um-agent-project-dialog um-agent-project-sheet um-agent-project-editor" aria-describedby={undefined}>
        <header className="um-agent-project-sheet-header">
          <Dialog.Title>{editing?.id === undefined ? t('新建项目') : t('项目设置')}</Dialog.Title>
          {isMobile && <Dialog.Close asChild><button className="um-agent-icon-button" aria-label={t('关闭')} disabled={controls.pending}><X size={18} /></button></Dialog.Close>}
        </header>
        {editing && <form onSubmit={async event => {
          event.preventDefault();
          const saved = editing.id === undefined ? await controls.create(editing.name, editing.instructions, personalSpace || !!editing.planning) : await controls.update(editing.id, editing.name, editing.instructions);
          if (saved) closeProjectEditor();
        }}>
          <div className="um-agent-project-fields">
            <label>{t('项目名称')}<input autoFocus={!isMobile} required aria-label={t('项目名称')} placeholder={t(creatingPersonalProject ? '给这个项目起个名字' : '例如：金融学考研复习')} maxLength={60} value={editing.name} disabled={controls.pending} onChange={event => setEditing({ ...editing, name: event.target.value })} /></label>
            <label className={creatingPersonalProject ? 'um-agent-project-goal' : undefined}>
              {t(creatingPersonalProject ? '学习目标（选填）' : '项目背景与要求（选填）')}{projectInstructions}
            </label>
            {!personalSpace && editing.id === undefined && <fieldset className="um-project-mode" disabled={controls.pending}>
              <legend>{t('项目模式')}</legend>
              <label><input type="radio" name="project-mode" checked={!editing.planning} onChange={() => setEditing({ ...editing, planning: false })} />{t('自由对话')}</label>
              <label><input type="radio" name="project-mode" checked={!!editing.planning} onChange={() => setEditing({ ...editing, planning: true })} />{t('规划模式')}</label>
            </fieldset>}
          </div>
          <footer><button className="um-agent-button" type="button" onClick={closeProjectEditor} disabled={controls.pending}>{t('取消')}</button><button className="um-agent-button um-agent-button-primary" type="submit" disabled={controls.pending || !editing.name.trim()}>{controls.pending ? t('保存中…') : editing.id === undefined ? t('创建项目') : t('保存')}</button></footer>
        </form>}
      </Dialog.Content></Dialog.Portal>
    </Dialog.Root>
    <AlertDialog.Root open={deleting !== null} onOpenChange={open => { if (!open && !deletingPending) setDeleting(null); }}>
      <AlertDialog.Portal><AlertDialog.Overlay className="um-agent-project-overlay" /><AlertDialog.Content className="um-native-agent um-agent-project-dialog">
        <AlertDialog.Title>{deleting && 'projectId' in deleting ? t('删除项目？') : t('删除对话？')}</AlertDialog.Title>
        <AlertDialog.Description>{deleting && 'projectId' in deleting ? t('「{0}」及其中的全部会话和消息将一起删除，无法恢复。', { 0: deleting.name }) : t('「{0}」的全部消息将删除，无法恢复。', { 0: deleting?.name })}</AlertDialog.Description>
        <footer><AlertDialog.Cancel asChild><button className="um-agent-button" disabled={deletingPending}>{t('取消')}</button></AlertDialog.Cancel><AlertDialog.Action asChild><button className="um-agent-button um-agent-button-danger" disabled={deletingPending} onClick={async event => {
          event.preventDefault();
          if (!deleting || deletingPending) return;
          setDeletingPending(true);
          try {
            if ('projectId' in deleting) { if (await controls.remove(deleting.projectId)) setDeleting(null); }
            else { await onDelete?.(deleting.session); setDeleting(null); }
          } finally { setDeletingPending(false); }
        }}>{deletingPending ? t('删除中…') : t('删除')}</button></AlertDialog.Action></footer>
      </AlertDialog.Content></AlertDialog.Portal>
    </AlertDialog.Root>
  </aside>;
}
