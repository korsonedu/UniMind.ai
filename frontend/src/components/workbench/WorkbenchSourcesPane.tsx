import { useEffect, useRef, useState } from 'react';
import * as AlertDialog from '@radix-ui/react-alert-dialog';
import * as Dialog from '@radix-ui/react-dialog';
import { DotsThree, PencilSimple, Plus, Spinner, Trash, UploadSimple } from '@phosphor-icons/react';
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from '@/components/ui/dropdown-menu';
import { ContextMenu, ContextMenuTrigger, ContextMenuContent, ContextMenuItem } from '@/components/ui/context-menu';
import { t } from '@/i18n';
import { formatApiErrorToast } from '@/lib/apiError';
import { sourceIsProcessing, useWorkbenchSourceActions, type SourceChange, type useWorkbenchSources } from '@/lib/workbenchApi';
import type { ProjectSourceSummary, SourceAnchor } from '@/types/workbench';
import { AddSourceDialog } from './AddSourceDialog';
import type { useProjectFolder } from '@/lib/useProjectFolder';
import { ProjectFileTree, ProjectTreeFileLabel, ProjectTreeFolder } from './ProjectFileTree';
import { SourceInspectorDrawer } from './SourceInspectorDrawer';
import { sourceTypeLabel, sourceUnitLabel } from './workbenchSourcePresentation';

export function WorkbenchSourcesPane({ projectId, query, activeAnchor, onSelect, onBack, conversationId, folder, locate }: {
  projectId: number;
  query: ReturnType<typeof useWorkbenchSources>;
  activeAnchor: SourceAnchor | null;
  onSelect: (anchor: SourceAnchor) => void;
  onBack: () => void;
  conversationId: string;
  folder?: ReturnType<typeof useProjectFolder>;
  locate?: string;
}) {
  const sources = query.data?.sources ?? [];
  const selectedCount = sources.filter(source => source.is_selected).length;
  const allSelected = sources.length > 0 && selectedCount === sources.length;
  const [addOpen, setAddOpen] = useState(false);
  const [editing, setEditing] = useState<{ source: ProjectSourceSummary; title: string } | null>(null);
  const [deleting, setDeleting] = useState<ProjectSourceSummary | null>(null);
  const [error, setError] = useState('');
  const [uploading, setUploading] = useState<number | null>(null);
  const actions = useWorkbenchSourceActions(projectId);
  const pending = actions.isPending;
  const focused = useRef<HTMLLIElement>(null);
  const fileEntries = folder?.snapshot?.entries;
  useEffect(() => {
    if (locate && focused.current) {
      const frame = requestAnimationFrame(() => focused.current?.scrollIntoView?.({ block: 'nearest' }));
      return () => cancelAnimationFrame(frame);
    }
  }, [locate, fileEntries]);

  async function change(action: SourceChange) {
    setError('');
    try {
      await actions.mutateAsync(action);
      return true;
    } catch (exception) {
      setError(formatApiErrorToast(exception, '资料操作失败，请重试。'));
      return false;
    }
  }

  const setAdd = (open: boolean) => { setError(''); setAddOpen(open); };
  async function add(action: SourceChange) {
    if (pending) return;
    if (await change(action)) setAdd(false);
  }
  async function upload(files: File[]) {
    if (pending) return;
    setAdd(true);
    setUploading(0);
    try {
      await add({ type: 'upload', files, onProgress: setUploading });
    } finally {
      setUploading(null);
    }
  }
  const openRename = (source: ProjectSourceSummary) => { setError(''); setEditing({ source, title: source.title }); };
  const openDelete = (source: ProjectSourceSummary) => { setError(''); setDeleting(source); };

  function revealLocal(path: string) {
    void folder?.reveal(path).catch(cause => setError(formatApiErrorToast(cause, '无法打开本地文件。')));
  }
  const byKey = new Map(sources.map(source => [source.external_key, source]));
  const localKeys = new Set(folder?.snapshot?.entries.map(entry => `local:${folder.snapshot!.id}:${entry.key}`));
  const uploaded = sources.filter(source => !source.external_key.startsWith('local:') && source.file_preview_url);
  const linkedElsewhere = sources.filter(source => source.external_key.startsWith('local:') && !localKeys.has(source.external_key));
  const other = sources.filter(source => !source.external_key.startsWith('local:') && !source.file_preview_url);
  function renderSource(source: ProjectSourceSummary, local?: { path: string; title: string }) {
    const actionItems = (MenuItem: typeof DropdownMenuItem | typeof ContextMenuItem) => <>
      {local ? <MenuItem onSelect={() => revealLocal(local.path)}>{t('在文件夹中显示')}</MenuItem>
        : <MenuItem disabled={pending} onSelect={() => openRename(source)}><PencilSimple size={15} />{t('重命名')}</MenuItem>}
      {!local && <MenuItem className="um-agent-menu-danger" disabled={pending} onSelect={() => openDelete(source)}><Trash size={15} />{t('删除资料')}</MenuItem>}
    </>;
    return <ContextMenu key={source.id}>
      <ContextMenuTrigger asChild>
        <li className="um-wb-source" data-selected={source.is_selected}
          data-located={!!locate && local?.path === locate}
          ref={locate && local?.path === locate ? focused : undefined}>
          <input type="checkbox" checked={source.is_selected} disabled={pending}
            aria-label={t('选择资料：{0}', { 0: source.title })}
            onChange={event => void change({ type: 'patch', sourceId: source.id, patch: { is_selected: event.target.checked } })} />
          <div className="um-wb-source-info">
            <button type="button" className="um-wb-source-title" title={source.title} onClick={() => onSelect({ sourceId: source.id })}><ProjectTreeFileLabel title={local?.title ?? source.title} /></button>
            <div className="um-wb-source-meta">
              <span className="um-wb-file-type" data-type={source.source_type}>{sourceTypeLabel(source)}</span>
              {sourceIsProcessing(source) ? <span role="status"><Spinner size={13} className="um-wb-spin" />{t('解析中…')}</span>
                : source.status === 'failed'
                  ? <button className="um-wb-retry" title={source.error_message} disabled={pending}
                    onClick={() => void change({ type: 'patch', sourceId: source.id, patch: { action: 'retry' } })}>{t('失败 · 重试')}</button>
                  : <span>{sourceUnitLabel(source)}</span>}
              {source.status === 'ready' && (source.aligned_atom_count ?? 0) > 0 && (
                <span className="um-wb-alignment-count">{t('已对齐 {0} 个知识点', { 0: source.aligned_atom_count })}</span>
              )}
            </div>
          </div>
          <DropdownMenu>
            <DropdownMenuTrigger asChild><button className="um-agent-icon-button" aria-label={t('资料菜单：{0}', { 0: source.title })}><DotsThree size={18} /></button></DropdownMenuTrigger>
            <DropdownMenuContent align="end" className="um-native-menu">{actionItems(DropdownMenuItem)}</DropdownMenuContent>
          </DropdownMenu>
        </li>
      </ContextMenuTrigger>
      <ContextMenuContent className="um-native-menu">{actionItems(ContextMenuItem)}</ContextMenuContent>
    </ContextMenu>;
  }

  return <>
    {activeAnchor && <SourceInspectorDrawer key={activeAnchor.sourceId}
      projectId={projectId} activeAnchor={activeAnchor} onBack={onBack} conversationId={conversationId}
      summary={sources.find(source => source.id === activeAnchor.sourceId)} />
    }
    <div className="um-wb-file-tree" hidden={!!activeAnchor}>
      <header className="um-wb-pane-header">
        <h2>{t('资料源')}</h2>
        {folder?.snapshot && <button className="um-agent-button" type="button" disabled={folder.syncing}
          onClick={() => { setError(''); void folder.sync().catch(cause => setError(formatApiErrorToast(cause, '文件夹同步失败，请重试。'))); }}>
          {folder.syncing ? t('正在同步文件夹…') : t('立即同步')}
        </button>}
        <button className="um-agent-button um-wb-add" type="button" onClick={() => setAdd(true)} disabled={pending}>
          <Plus size={15} />{t('添加')}
        </button>
      </header>
      <div className="um-wb-source-body"
        onDragOver={event => {
          if (!event.dataTransfer.types.includes('Files')) return;
          event.preventDefault();
          event.dataTransfer.dropEffect = pending ? 'none' : 'copy';
        }}
        onDrop={event => {
          if (!event.dataTransfer.files.length) return;
          event.preventDefault();
          void upload(Array.from(event.dataTransfer.files));
        }}>
        <button type="button" className="um-wb-dropzone um-wb-dropzone-small" onClick={() => setAdd(true)} disabled={pending}>
          <UploadSimple size={18} />
          <span>{t('拖放文件到这里上传')}</span>
        </button>
        {query.isPending && <p className="um-wb-muted" role="status">{t('正在加载资料…')}</p>}
        {folder?.snapshot?.unavailable && <p className="um-wb-error" role="alert">{t('无法读取关联文件夹。')}</p>}
        {query.isError && <button className="um-agent-button" onClick={() => void query.refetch()}>{t('资料列表加载失败，重试')}</button>}
        {!!sources.length && <label className="um-wb-select-all">
          <input type="checkbox" checked={allSelected} disabled={pending}
            ref={input => { if (input) input.indeterminate = selectedCount > 0 && !allSelected; }}
            onChange={() => void change({ type: 'selectAll', selected: !allSelected })} />
          <span>{t('全选')}</span><small>{t('已选 {0}/{1}', { 0: selectedCount, 1: sources.length })}</small>
        </label>}
        {error && !addOpen && !editing && !deleting && <p className="um-wb-error" role="alert">{error}</p>}
        <ul className="um-wb-sources">
          {folder?.snapshot && <ProjectFileTree key={folder.snapshot.id} name={folder.snapshot.name} entries={folder.snapshot.entries} locate={locate}
            renderFile={(entry, title) => {
              const source = byKey.get(`local:${folder.snapshot!.id}:${entry.key}`);
              return source ? renderSource(source, { path: entry.path, title })
                : <li key={entry.path} className="um-wb-file-unsynced" data-located={locate === entry.path}
                  ref={locate === entry.path ? focused : undefined}>
                  <button type="button" className="um-wb-source-title" title={t('在文件夹中显示')}
                    onClick={() => revealLocal(entry.path)}><ProjectTreeFileLabel title={title} /></button>
                </li>;
            }} />}
          {uploaded.length > 0 && <ProjectTreeFolder title={t('已上传')}>{uploaded.map(source => renderSource(source))}</ProjectTreeFolder>}
          {linkedElsewhere.length > 0 && <ProjectTreeFolder title={t('关联资料')}>{linkedElsewhere.map(source => renderSource(source))}</ProjectTreeFolder>}
          {other.length > 0 && <ProjectTreeFolder title={t('其他资料')}>{other.map(source => renderSource(source))}</ProjectTreeFolder>}
        </ul>
      </div>
    </div>
    <AddSourceDialog projectId={projectId} open={addOpen} setOpen={setAdd} uploading={uploading} pending={pending} error={error}
      courseIds={new Set(sources.map(source => source.course_id))}
      onUpload={files => void upload(files)} onUrl={url => void add({ type: 'import', input: { kind: 'web_url', url } })}
      onCourse={course_id => void add({ type: 'import', input: { kind: 'course', course_id } })} />
    <Dialog.Root open={!!editing} onOpenChange={open => { if (!open && !pending) setEditing(null); }}>
      <Dialog.Portal>
        <Dialog.Overlay className="um-agent-project-overlay" />
        <Dialog.Content className="um-native-agent um-agent-project-dialog">
          <Dialog.Title>{t('重命名资料')}</Dialog.Title>
          <Dialog.Description className="sr-only">{t('修改这份资料在项目中的显示名称。')}</Dialog.Description>
          {editing && <form onSubmit={async event => {
            event.preventDefault();
            if (await change({ type: 'patch', sourceId: editing.source.id, patch: { title: editing.title.trim() } })) setEditing(null);
          }}>
            <label>{t('资料名称')}<input autoFocus required maxLength={240} value={editing.title} disabled={pending}
              onChange={event => setEditing({ ...editing, title: event.target.value })} /></label>
            {error && <p className="um-wb-error" role="alert">{error}</p>}
            <footer>
              <Dialog.Close asChild><button type="button" className="um-agent-button" disabled={pending}>{t('取消')}</button></Dialog.Close>
              <button className="um-agent-button um-agent-button-primary" disabled={pending || !editing.title.trim()}>{t('保存')}</button>
            </footer>
          </form>}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
    <AlertDialog.Root open={!!deleting} onOpenChange={open => { if (!open && !pending) setDeleting(null); }}>
      <AlertDialog.Portal>
        <AlertDialog.Overlay className="um-agent-project-overlay" />
        <AlertDialog.Content className="um-native-agent um-agent-project-dialog">
          <AlertDialog.Title>{t('删除资料')}</AlertDialog.Title>
          <AlertDialog.Description>{t('确定从项目中删除「{0}」？', { 0: deleting?.title ?? '' })}</AlertDialog.Description>
          {error && <p className="um-wb-error" role="alert">{error}</p>}
          <footer>
            <AlertDialog.Cancel className="um-agent-button" disabled={pending}>{t('取消')}</AlertDialog.Cancel>
            <button type="button" className="um-agent-button um-agent-button-danger" disabled={pending} onClick={async () => {
              if (deleting && await change({ type: 'delete', sourceId: deleting.id })) setDeleting(null);
            }}>{t('删除')}</button>
          </footer>
        </AlertDialog.Content>
      </AlertDialog.Portal>
    </AlertDialog.Root>
  </>;
}
