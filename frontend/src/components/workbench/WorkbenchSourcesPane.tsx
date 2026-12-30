import { DeferredDelete } from '@/components/ui/deferred-delete';
import { useDeferredDelete } from '@/components/ui/use-deferred-delete';
import { OdometerNumber } from '@/components/ui/odometer-number';
import { useEffect, useRef, useState } from 'react';
import { AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle } from '@/components/ui/alert-dialog';
import { Dialog, DialogClose, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { MorphButton } from '@/components/ui/morph-button';
import { ArrowsClockwise, DotsThree, Folder, Graph, ListBullets, PencilSimple, Plus, Spinner, Trash, UploadSimple } from '@phosphor-icons/react';
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from '@/components/ui/dropdown-menu';
import { ContextMenu, ContextMenuTrigger, ContextMenuContent, ContextMenuItem } from '@/components/ui/context-menu';
import { t } from '@/i18n';
import { formatApiErrorToast } from '@/lib/apiError';
import { sourceIsProcessing, useWorkbenchSourceActions, type SourceChange, type useWorkbenchSources } from '@/lib/workbenchApi';
import type { ProjectSourceSummary, SourceAnchor } from '@/types/workbench';
import { AddSourceDialog, SourceUploadProgress } from './AddSourceDialog';
import { useIsMobile } from '@/lib/useIsMobile';
import { useFileDrop } from './useFileDrop';
import type { useProjectFolder } from '@/lib/useProjectFolder';
import { ProjectFileTree, ProjectTreeFileLabel, ProjectTreeFolder } from './ProjectFileTree';
import { SourceInspectorDrawer } from './SourceInspectorDrawer';
import { sourceTypeLabel, sourceUnitLabel } from './workbenchSourcePresentation';

export function WorkbenchSourcesPane({ projectId, query, addOpen, setAddOpen, activeAnchor, onSelect, onLocateSource, onBack, conversationId, folder, locate, turnSources, toggleTurnSource }: {
  projectId: number;
  addOpen: boolean;
  setAddOpen: (open: boolean) => void;
  query: ReturnType<typeof useWorkbenchSources>;
  activeAnchor: SourceAnchor | null;
  onSelect: (anchor: SourceAnchor) => void;
  onLocateSource?: (source: ProjectSourceSummary, target?: SourceAnchor) => void;
  onBack: () => void;
  conversationId: string;
  folder?: ReturnType<typeof useProjectFolder>;
  locate?: string;
  turnSources: string[];
  toggleTurnSource: (source: ProjectSourceSummary) => void;
}) {
  const sources = query.data?.sources ?? [];
  const selectedCount = sources.filter(source => source.is_selected).length;
  const [selectedPrefix, selectedSuffix] = t('已选 {0}/{1}', { 1: sources.length }).split('{0}');
  const allSelected = sources.length > 0 && selectedCount === sources.length;
  const touchSources = useIsMobile() && !folder?.enabled;
  const [editing, setEditing] = useState<{ source: ProjectSourceSummary; title: string } | null>(null);
  const [deleting, setDeleting] = useState<ProjectSourceSummary | null>(null);
  const [replacement, setReplacement] = useState<{ file?: File; folderId: string; uploads: File[] } | null>(null);
  const [linking, setLinking] = useState(false);
  const [error, setError] = useState('');
  const [uploading, setUploading] = useState<number | null>(null);
  const [addedIds, setAddedIds] = useState<string[]>([]);
  const actions = useWorkbenchSourceActions(projectId);
  const deleteListRef = useRef<HTMLUListElement>(null);
  const undoRow = useRef<HTMLLIElement>(null);
  const deletion = useDeferredDelete(projectId, deleteListRef, sources.map(source => source.id));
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
      return await actions.mutateAsync(action);
    } catch (exception) {
      setError(formatApiErrorToast(exception, '资料操作失败，请重试。'));
      return false;
    }
  }

  const setAdd = (open: boolean) => { setError(''); setAddOpen(open); };
  async function add(action: SourceChange) {
    if (pending) return;
    const added = await change(action);
    if (!added) return;
    setAddedIds(added.filter(source => !sources.some(row => row.id === source.id)).map(source => source.id));
    setAdd(false);
  }
  async function upload(files: File[]) {
    if (pending) return;
    setUploading(0);
    try {
      await add({ type: 'upload', files, onProgress: setUploading });
    } finally {
      setUploading(null);
    }
  }
  async function linkFolder(dropped?: { file: File; folderId: string | null }, uploads: File[] = []) {
    if (!folder || linking) return;
    setLinking(true);
    setError('');
    try {
      if (!await folder.choose(dropped)) return;
      await folder.sync();
      if (uploads.length) await upload(uploads);
    } catch (cause) {
      setError(formatApiErrorToast(cause, '本地文件夹操作失败，请重试。'));
    } finally { setLinking(false); }
  }
  const affected = folder?.snapshot && sources.filter(row => row.external_key.startsWith('local:' + folder.snapshot!.id + ':')).length;
  const drop = useFileDrop((files, items) => {
    const folders = files.filter((_, index) => items[index]?.webkitGetAsEntry?.()?.isDirectory);
    if (!folders.length) {
      void upload(files);
      return;
    }
    if (!folder?.canDrop || folders.length > 1) {
      setError(t(!folder?.canDrop
        ? (folder?.enabled ? '请通过「关联文件夹」选择文件夹。' : '请在桌面客户端关联本地文件夹。')
        : '一次可关联一个文件夹。'));
      return;
    }
    const uploads = files.filter(file => !folders.includes(file));
    if (folder.snapshot && affected) setReplacement({ file: folders[0], folderId: folder.snapshot.id, uploads });
    else void linkFolder({ file: folders[0], folderId: folder.snapshot?.id ?? null }, uploads);
  }, pending || linking || !!replacement);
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
  function renderSource(source: ProjectSourceSummary, local?: { path: string; title: string; updatedKey?: string }) {
    const queued = deletion.pending?.id === source.id ? deletion.pending : undefined;
    const actionItems = (MenuItem: typeof DropdownMenuItem | typeof ContextMenuItem) => <>
      {source.status === 'ready' && <>
        <MenuItem disabled={pending} onSelect={() => void change({ type: 'patch', sourceId: source.id, patch: { is_primary: !source.is_primary } })}>
          {source.is_primary ? t('取消主要教材') : t('设为主要教材')}
        </MenuItem>
        <MenuItem onSelect={() => toggleTurnSource(source)}>
          {turnSources.includes(source.id) ? t('移出本次范围') : t('加入本次提问范围')}
        </MenuItem>
      </>}
      {onLocateSource && source.status === 'ready' && <MenuItem onSelect={() => onLocateSource(source)}>
        {touchSources ? <ListBullets size={15} /> : <Graph size={15} />}{t(touchSources ? '关联章节' : '查看关联知识块')}
      </MenuItem>}
      {local ? <MenuItem onSelect={() => revealLocal(local.path)}>{t('在文件夹中显示')}</MenuItem>
        : <MenuItem disabled={pending} onSelect={() => openRename(source)}><PencilSimple size={15} />{t('重命名')}</MenuItem>}
      {!local && <MenuItem className="um-agent-menu-danger" disabled={pending || !!deletion.pending} onSelect={() => openDelete(source)}><Trash size={15} />{t('删除资料')}</MenuItem>}
    </>;
    return <ContextMenu key={source.id}>
      <ContextMenuTrigger asChild disabled={!!queued}>
        <li className={queued ? undefined : 'um-wb-source'} data-reflow-row={source.id} data-selected={source.is_selected}
          data-located={!!locate && local?.path === locate}
          data-motion-highlight={!addOpen && addedIds.includes(source.id) || undefined}
          ref={queued ? undoRow : locate && local?.path === locate ? focused : undefined}>
          {queued ? <DeferredDelete state={queued} onUndo={deletion.undo} /> : <>
            <input type="checkbox" checked={source.is_selected} disabled={pending}
              aria-label={t('选择资料：{0}', { 0: source.title })}
              onChange={event => void change({ type: 'patch', sourceId: source.id, patch: { is_selected: event.target.checked } })} />
            <div className="um-wb-source-info" data-graph-source={source.status === 'ready' ? source.id : undefined}>
              <button type="button" className="um-wb-source-title" title={source.title} onClick={() => onSelect({ sourceId: source.id })}><ProjectTreeFileLabel title={local?.title ?? source.title} /></button>
              <div className="um-wb-source-meta">
                {source.is_primary && <span>{t('主要教材')}</span>}
                {turnSources.includes(source.id) && <span>{t('本次提问')}</span>}
                {local?.updatedKey && folder && <button type="button" disabled={folder.syncing}
                  onClick={() => void folder.sync(local.updatedKey).catch(err => setError(formatApiErrorToast(err, '上传失败，请重试。')))}>
                  {t('本地已变更 · 更新到项目')}</button>}
                <span className="um-wb-file-type" data-type={source.source_type}>{sourceTypeLabel(source)}</span>
                {sourceIsProcessing(source) ? <span role="status"><Spinner size={13} className="um-wb-spin" />{t('解析中…')}</span>
                  : source.status === 'failed'
                    ? <button className="um-wb-retry" title={source.error_message} disabled={pending}
                      onClick={() => void change({ type: 'patch', sourceId: source.id, patch: { action: 'retry' } })}>{t('失败 · 重试')}</button>
                    : <span>{touchSources && source.source_type === 'pptx' ? t('{0} 页', { 0: source.unit_count }) : sourceUnitLabel(source)}</span>}
                {source.status === 'ready' && (source.aligned_atom_count ?? 0) > 0 && (
                  <span className="um-wb-alignment-count">{t('已对齐 {0} 个知识点', { 0: source.aligned_atom_count })}</span>
                )}
              </div>
            </div>
            <DropdownMenu>
              <DropdownMenuTrigger asChild><button className="um-agent-icon-button" aria-label={t('资料菜单：{0}', { 0: source.title })}><DotsThree size={18} /></button></DropdownMenuTrigger>
              <DropdownMenuContent align="end" className="um-native-menu">{actionItems(DropdownMenuItem)}</DropdownMenuContent>
            </DropdownMenu>
          </>}
        </li>
      </ContextMenuTrigger>
      {!queued && <ContextMenuContent className="um-native-menu">{actionItems(ContextMenuItem)}</ContextMenuContent>}
    </ContextMenu>;
  }

  return <>
    {activeAnchor && <SourceInspectorDrawer key={JSON.stringify(activeAnchor)} mobile={touchSources}
      projectId={projectId} activeAnchor={activeAnchor} onBack={onBack} conversationId={conversationId}
      onLocateSource={onLocateSource} summary={sources.find(source => source.id === activeAnchor.sourceId)} />}
    <div className="um-wb-file-tree" inert={!!activeAnchor} hidden={!!activeAnchor && !touchSources}>
      {!touchSources && <header className="um-wb-pane-header">
        <h2 className="mr-auto whitespace-nowrap">{t('资料源')}</h2>
        <div className="flex shrink-0 items-center gap-1">
          {folder?.enabled && <button className="um-agent-button um-wb-add" type="button" disabled={pending || linking || folder.syncing}
            onClick={() => folder.snapshot && affected
              ? setReplacement({ folderId: folder.snapshot.id, uploads: [] }) : void linkFolder()}>
            <Folder size={15} aria-hidden />{t(folder.snapshot ? '更换文件夹' : '关联文件夹')}
          </button>}
          {folder?.snapshot && <button className="um-agent-icon-button" type="button" disabled={linking || folder.syncing}
            title={t('立即同步')} aria-label={t('立即同步')}
            onClick={() => { setError(''); void folder.sync().catch(cause => setError(formatApiErrorToast(cause, '文件夹同步失败，请重试。'))); }}>
            <ArrowsClockwise size={17} aria-hidden />
          </button>}
          <button className="um-agent-button um-wb-add" type="button" onClick={() => setAdd(true)} disabled={pending || linking}>
            <Plus size={15} />{t('添加')}
          </button>
        </div>
      </header>}
      <div className="um-wb-source-body" {...drop}>
        {!addOpen && uploading !== null ? <div className="um-wb-dropzone um-wb-dropzone-small"><SourceUploadProgress percent={uploading} /></div>
          : <button type="button" className="um-wb-dropzone um-wb-dropzone-small um-file-drop-target"
              data-file-drag-active={drop['data-file-drag-active']} onClick={() => setAdd(true)} disabled={pending || linking}>
            <UploadSimple className="um-file-drop-icon" size={18} />
            <span>{touchSources ? t('添加资料') : t(folder?.canDrop
              ? (drop['data-file-drag-active'] ? '松开以添加' : '拖放文件或文件夹到这里')
              : (drop['data-file-drag-active'] ? '松开以上传' : '拖放文件到这里上传'))}</span>
          </button>}
        {folder?.syncing && <p className="um-wb-muted" role="status">{t('正在同步文件夹…')}</p>}
        {query.isPending && <p className="um-wb-muted" role="status">{t('正在加载资料…')}</p>}
        {folder?.snapshot?.unavailable && <p className="um-wb-error" role="alert">{t('无法读取关联文件夹。')}</p>}
        {query.isError && <button className="um-agent-button" onClick={() => void query.refetch()}>{t('资料列表加载失败，重试')}</button>}
        {sources.length > (touchSources ? 1 : 0) && <label className="um-wb-select-all">
          <input type="checkbox" checked={allSelected} disabled={pending}
            ref={input => { if (input) input.indeterminate = selectedCount > 0 && !allSelected; }}
            onChange={() => void change({ type: 'selectAll', selected: !allSelected })} />
          <span>{t('全选')}</span><small>{selectedPrefix}<OdometerNumber value={selectedCount} />{selectedSuffix}</small>
        </label>}
        {error && !addOpen && !editing && !deleting && <p className="um-wb-error" role="alert">{error}</p>}
        <ul ref={deleteListRef} className="um-wb-sources">
          {touchSources ? sources.map(source => renderSource(source)) : <>
            {folder?.snapshot && <ProjectFileTree key={folder.snapshot.id} name={folder.snapshot.name} entries={folder.snapshot.entries} locate={locate}
              renderFile={(entry, title) => {
                const source = byKey.get(`local:${folder.snapshot!.id}:${entry.key}`);
                return source ? renderSource(source, { path: entry.path, title,
                  updatedKey: entry.media && entry.revision && entry.revision !== source.metadata.local_revision ? entry.key : undefined })
                  : <li key={entry.path} className="um-wb-file-unsynced" data-located={locate === entry.path}
                    ref={locate === entry.path ? focused : undefined}>
                    {entry.media && entry.revision ? <button type="button" className="um-agent-button shrink-0" disabled={folder.syncing}
                      onClick={() => { setError(''); void folder.sync(entry.key).catch(err => setError(formatApiErrorToast(err, '上传失败，请重试。'))); }}>
                      {t('仅本地 · 加入项目')}</button> : <small>{t('仅本地')}</small>}
                    <button type="button" className="um-wb-source-title" title={t('在文件夹中显示')}
                      onClick={() => revealLocal(entry.path)}><ProjectTreeFileLabel title={title} /></button>
                  </li>;
              }} />}
            {uploaded.length > 0 && <ProjectTreeFolder title={t('已上传')} reflowKey="uploaded">{uploaded.map(source => renderSource(source))}</ProjectTreeFolder>}
            {linkedElsewhere.length > 0 && <ProjectTreeFolder title={t('关联资料')} reflowKey="linked">{linkedElsewhere.map(source => renderSource(source))}</ProjectTreeFolder>}
            {other.length > 0 && <ProjectTreeFolder title={t('其他资料')} reflowKey="other">{other.map(source => renderSource(source))}</ProjectTreeFolder>}
          </>}
        </ul>
      </div>
    </div>
    <AddSourceDialog projectId={projectId} open={addOpen} setOpen={setAdd} uploading={uploading} pending={pending} error={error}
      courseIds={new Set(sources.map(source => source.course_id))}
      onUpload={files => void upload(files)} onUrl={url => void add({ type: 'import', input: { kind: 'web_url', url } })}
      onCourse={course_id => void add({ type: 'import', input: { kind: 'course', course_id } })} />
    <AlertDialog open={!!replacement} onOpenChange={open => { if (!open) setReplacement(null); }}>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>{t('更换关联文件夹？')}</AlertDialogTitle>
          <AlertDialogDescription>{t('更换后将从项目移除原文件夹的 {0} 份资料，本地文件保留。', { 0: affected ?? 0 })}</AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel>{t('取消')}</AlertDialogCancel>
          <AlertDialogAction onClick={() => {
            if (replacement) void linkFolder(replacement.file ? { file: replacement.file, folderId: replacement.folderId } : undefined, replacement.uploads);
          }}>{t('更换文件夹')}</AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
    <Dialog open={!!editing} onOpenChange={open => { if (!open && !pending) setEditing(null); }}>
      <DialogContent compact showClose={!pending}>
        <DialogHeader>
          <DialogTitle className="text-lg">{t('重命名资料')}</DialogTitle>
          <DialogDescription className="sr-only">{t('修改这份资料在项目中的显示名称。')}</DialogDescription>
        </DialogHeader>
        {editing && <form onSubmit={async event => {
          event.preventDefault();
          if (await change({ type: 'patch', sourceId: editing.source.id, patch: { title: editing.title.trim() } })) setEditing(null);
        }}>
          <Input autoFocus aria-label={t('资料名称')} required maxLength={240} value={editing.title} disabled={pending}
            className="mb-5" onChange={event => setEditing({ ...editing, title: event.target.value })} />
          {error && <p className="mb-3 text-sm text-destructive" role="alert">{error}</p>}
          <DialogFooter>
            <DialogClose asChild><Button type="button" variant="outline" disabled={pending}>{t('取消')}</Button></DialogClose>
            <MorphButton type="submit" status={pending ? 'loading' : error ? 'error' : 'idle'} disabled={!editing.title.trim()}
              idleLabel={t('保存')} loadingLabel={t('保存中…')} errorLabel={t('重试保存')} />
          </DialogFooter>
        </form>}
      </DialogContent>
    </Dialog>
    <AlertDialog open={!!deleting} onOpenChange={open => { if (!open && !pending) setDeleting(null); }}>
      <AlertDialogContent onCloseAutoFocus={event => {
        const undo = undoRow.current?.querySelector('button');
        if (!undo) return;
        event.preventDefault();
        undo.focus({ preventScroll: true });
      }}>
        <AlertDialogHeader>
          <AlertDialogTitle>{t('删除资料')}</AlertDialogTitle>
          <AlertDialogDescription>{t('确定从项目中删除「{0}」？', { 0: deleting?.title ?? '' })} {t('确认后可在 5 秒内撤销。')}</AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel>{t('取消')}</AlertDialogCancel>
          <AlertDialogAction variant="destructive" disabled={pending || !!deletion.pending} onClick={() => {
            if (deleting) deletion.schedule(deleting.id, deleting.title, () => change({ type: 'delete', sourceId: deleting.id }));
          }}>{t('删除')}</AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  </>;
}
