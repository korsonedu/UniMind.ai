import { Fragment, useId, useState, type DragEvent, type ReactNode } from 'react';
import { CaretRight, DotsThree, Folders, PencilSimple, Plus, Trash } from '@phosphor-icons/react';
import * as Dialog from '@radix-ui/react-dialog';
import * as AlertDialog from '@radix-ui/react-alert-dialog';
import type { ConversationProject, ConversationProjectControls, ProjectSection } from '@/hooks/useConversationProjects';
import { t } from '@/i18n';
import { useIsMobile } from '@/lib/useIsMobile';
import { ContextMenu, ContextMenuTrigger, ContextMenuContent, ContextMenuItem, ContextMenuSeparator, ContextMenuSub, ContextMenuSubTrigger, ContextMenuSubContent } from './ui/context-menu';
import { Collapse } from './ui/collapse';
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuPortal, DropdownMenuSeparator, DropdownMenuSub, DropdownMenuSubContent, DropdownMenuSubTrigger, DropdownMenuTrigger } from './ui/dropdown-menu';

interface Props {
  controls: ConversationProjectControls;
  onCreateProject: (sectionId?: number) => void;
  children: (project: ConversationProject, moveMenu: ReactNode, dragHandle: {
    draggable: boolean;
    onDragStart: (event: DragEvent) => void;
    onDragEnd: () => void;
  }) => ReactNode;
}

export default function ProjectSections({ controls, onCreateProject, children }: Props) {
  const { sections, projects, pending } = controls;
  const prefix = useId();
  const mobile = useIsMobile();
  const [closed, setClosed] = useState<number[]>([]);
  const [editing, setEditing] = useState<{ id?: number; name: string } | null>(null);
  const [deleting, setDeleting] = useState<ProjectSection | null>(null);
  const [dragging, setDragging] = useState<ConversationProject | null>(null);
  const [target, setTarget] = useState<number | null>();
  const duplicate = editing && sections.some(section => section.id !== editing.id && section.name === editing.name.trim());
  const expand = (id: number) => setClosed(previous => previous.filter(value => value !== id));
  const move = async (project: ConversationProject, sectionId: number | null) => {
    if (await controls.moveProject(project.id, sectionId) && sectionId !== null) expand(sectionId);
  };
  const endDrag = () => { setDragging(null); setTarget(undefined); };
  const Menu = mobile ? ContextMenu : DropdownMenu;
  const Content = mobile ? ContextMenuContent : DropdownMenuContent;
  const Item = mobile ? ContextMenuItem : DropdownMenuItem;
  const Separator = mobile ? ContextMenuSeparator : DropdownMenuSeparator;
  const Sub = mobile ? ContextMenuSub : DropdownMenuSub;
  const SubTrigger = mobile ? ContextMenuSubTrigger : DropdownMenuSubTrigger;
  const SubContent = mobile ? ContextMenuSubContent : DropdownMenuSubContent;
  const Portal = mobile ? Fragment : DropdownMenuPortal;
  const renderProject = (project: ConversationProject) => children(project, sections.length > 0 && (
    <Sub>
      <SubTrigger disabled={pending}><Folders size={15} />{t('移动到分区')}</SubTrigger>
      <Portal><SubContent className="um-native-menu um-project-section-menu" collisionPadding={6}>
        {sections.map(section => <Item key={section.id} disabled={section.id === project.section_id}
          onSelect={() => void move(project, section.id)}><span className="truncate" title={section.name}>{section.name}</span></Item>)}
        {project.section_id !== null && <><Separator />
          <Item onSelect={() => void move(project, null)}>{t('移出分区')}</Item></>}
      </SubContent></Portal>
    </Sub>
  ), {
    draggable: !mobile && !pending && sections.length > 0,
    onDragStart: event => {
      event.dataTransfer.effectAllowed = 'move';
      event.dataTransfer.setData('application/x-unimind-project', String(project.id));
      setDragging(project);
    },
    onDragEnd: endDrag,
  });
  const dropZone = (id: number | null) => ({
    'data-drop-target': target === id,
    onDragOver: (event: DragEvent) => {
      if (!dragging || dragging.section_id === id) return;
      event.preventDefault();
      event.dataTransfer.dropEffect = 'move';
      setTarget(id);
    },
    onDragLeave: (event: DragEvent) => {
      if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setTarget(undefined);
    },
    onDrop: (event: DragEvent) => {
      if (!dragging || dragging.section_id === id) return;
      event.preventDefault();
      void move(dragging, id);
      endDrag();
    },
  });
  const groups = new Map(sections.map(section => [section.id, [] as ConversationProject[]]));
  const ungrouped: ConversationProject[] = [];
  const archived = projects.filter(project => project.is_archived);
  for (const project of projects) {
    if (project.is_archived) continue;
    const group = project.section_id === null ? ungrouped : groups.get(project.section_id);
    (group ?? ungrouped).push(project);
  }

  return <>
    <div className="um-agent-section-label">
      <Menu>
        {mobile ? <ContextMenuTrigger asChild disabled={controls.error || pending}>
          <button className="um-mobile-create-project" aria-label={t('创建项目')} disabled={controls.error || pending}
            onClick={() => onCreateProject()}><Plus size={17} />{t('新建项目')}</button>
        </ContextMenuTrigger> : <>
          <span className="flex-1">{t('项目')}</span>
          <DropdownMenuTrigger asChild><button className="um-agent-icon-button" aria-label={t('更多项目操作')} title={t('更多项目操作')} disabled={controls.error || pending}><DotsThree size={18} /></button></DropdownMenuTrigger>
        </>}
        <Content className="um-native-menu" align="start">
          <Item onSelect={() => setEditing({ name: '' })}><Folders size={15} />{t('新建分区')}</Item>
        </Content>
      </Menu>
      {!mobile && <button className="um-agent-icon-button" aria-label={t('创建项目')} title={t('创建项目')}
        disabled={controls.error || pending} onClick={() => onCreateProject()}><Plus size={15} /></button>}
    </div>
    {controls.error && <button className="um-agent-project-retry" onClick={controls.reload}>{t('项目未加载，重试')}</button>}
    {sections.map(section => {
      const items = groups.get(section.id)!;
      const collapsed = closed.includes(section.id);
      const contentId = `${prefix}-${section.id}`;
      const heading = <button aria-expanded={!collapsed} aria-controls={contentId} title={section.name}
        onClick={() => collapsed ? expand(section.id) : setClosed(previous => [...previous, section.id])}>
        <CaretRight size={12} className="um-disclosure-chevron" /><span className="truncate">{section.name}</span>
        <span aria-hidden="true">{items.length}</span>
      </button>;
      return <section key={section.id} className="um-project-section" aria-label={t('分区：{0}', { 0: section.name })} {...dropZone(section.id)}>
        <div className="um-project-section-heading">
          <Menu>
            {mobile ? <ContextMenuTrigger asChild>{heading}</ContextMenuTrigger> : heading}
            <button className="um-agent-icon-button" disabled={pending} aria-label={t('在分区「{0}」中新建项目', { 0: section.name })}
              title={t('新建项目')} onClick={() => { expand(section.id); onCreateProject(section.id); }}><Plus size={15} /></button>
            {!mobile && <DropdownMenuTrigger asChild><button className="um-agent-icon-button" aria-label={t('分区菜单：{0}', { 0: section.name })}><DotsThree size={18} /></button></DropdownMenuTrigger>}
            <Content className="um-native-menu" align="start">
              <Item disabled={pending} onSelect={() => setEditing(section)}><PencilSimple size={15} />{t('重命名分区')}</Item>
              <Separator />
              <Item disabled={pending} className="um-agent-menu-danger" onSelect={() => setDeleting(section)}><Trash size={15} />{t('删除分区')}</Item>
            </Content>
          </Menu>
        </div>
        <Collapse open={!collapsed} id={contentId}>
          <div className="um-project-section-items">
            {items.map(renderProject)}
            {!items.length && <p className="um-agent-project-hint">{mobile ? t('长按项目，选择「移动到分区」') : t('拖动项目到这里，或使用项目菜单')}</p>}
          </div>
        </Collapse>
      </section>;
    })}
    <div className="um-project-section" {...dropZone(null)}>
      {sections.length > 0 && (ungrouped.length > 0 || dragging) && <div className="um-agent-section-label">{t('未分区')}</div>}
      {ungrouped.map(renderProject)}
      {!!archived.length && <details>
        <summary className="um-agent-section-label">{t('已归档项目')} · {archived.length}</summary>
        {archived.map(renderProject)}
      </details>}
    </div>
    <Dialog.Root open={!!editing} onOpenChange={open => { if (!open && !pending) setEditing(null); }}>
      <Dialog.Portal><Dialog.Overlay className="um-agent-project-overlay" /><Dialog.Content className="um-native-agent um-agent-project-dialog">
        <Dialog.Title>{editing?.id === undefined ? t('新建分区') : t('重命名分区')}</Dialog.Title>
        <Dialog.Description>{t('把相关项目放在一起，方便查找。')}</Dialog.Description>
        {editing && <form onSubmit={async event => {
          event.preventDefault();
          if (!duplicate && editing.name.trim() && await controls.saveSection(editing.name.trim(), editing.id)) setEditing(null);
        }}>
          <label>{t('分区名称')}<input autoFocus required maxLength={60} disabled={pending} value={editing.name}
            onChange={event => setEditing({ ...editing, name: event.target.value })} /></label>
          {duplicate && <p role="alert" className="um-agent-project-hint">{t('这个分区名称已存在')}</p>}
          <footer><Dialog.Close asChild><button type="button" className="um-agent-button" disabled={pending}>{t('取消')}</button></Dialog.Close>
            <button type="submit" className="um-agent-button um-agent-button-primary" disabled={pending || !editing.name.trim() || !!duplicate}>{editing.id === undefined ? t('创建分区') : t('保存')}</button></footer>
        </form>}
      </Dialog.Content></Dialog.Portal>
    </Dialog.Root>
    <AlertDialog.Root open={!!deleting} onOpenChange={open => { if (!open && !pending) setDeleting(null); }}>
      <AlertDialog.Portal><AlertDialog.Overlay className="um-agent-project-overlay" /><AlertDialog.Content className="um-native-agent um-agent-project-dialog">
        <AlertDialog.Title>{t('删除分区？')}</AlertDialog.Title>
        <AlertDialog.Description>{t('删除「{0}」后，项目会移到未分区，所有对话和资料都会保留。', { 0: deleting?.name })}</AlertDialog.Description>
        <footer><AlertDialog.Cancel asChild><button className="um-agent-button" disabled={pending}>{t('取消')}</button></AlertDialog.Cancel>
          <button className="um-agent-button um-agent-button-danger" disabled={pending} onClick={async () => {
            if (deleting && await controls.removeSection(deleting.id)) setDeleting(null);
          }}>{t('删除分区')}</button></footer>
      </AlertDialog.Content></AlertDialog.Portal>
    </AlertDialog.Root>
  </>;
}
