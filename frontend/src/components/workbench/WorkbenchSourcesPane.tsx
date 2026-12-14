import { DeferredDelete } from '@/components/ui/deferred-delete';
import { useDeferredDelete } from '@/components/ui/use-deferred-delete';
import { OdometerNumber } from '@/components/ui/odometer-number';
import { useState } from 'react';
import { AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle } from '@/components/ui/alert-dialog';
import { Dialog, DialogClose, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { MorphButton } from '@/components/ui/morph-button';
import { DotsThree, PencilSimple, Plus, Spinner, Trash, UploadSimple } from '@phosphor-icons/react';
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from '@/components/ui/dropdown-menu';
import { ContextMenu, ContextMenuTrigger, ContextMenuContent, ContextMenuItem } from '@/components/ui/context-menu';
import { t } from '@/i18n';
import { formatApiErrorToast } from '@/lib/apiError';
import { sourceIsProcessing, useWorkbenchSourceActions, type SourceChange, type useWorkbenchSources } from '@/lib/workbenchApi';
import type { ProjectSourceSummary, SourceAnchor } from '@/types/workbench';
import { AddSourceDialog, SourceUploadProgress } from './AddSourceDialog';
import { useFileDrop } from './useFileDrop';
import { SourceInspectorDrawer } from './SourceInspectorDrawer';
import { sourceTypeLabel, sourceUnitLabel } from './workbenchSourcePresentation';

export function WorkbenchSourcesPane({ projectId, query, activeAnchor, onSelect, onBack, conversationId }: {
  projectId: number;
  query: ReturnType<typeof useWorkbenchSources>;
  activeAnchor: SourceAnchor | null;
  onSelect: (anchor: SourceAnchor) => void;
  onBack: () => void;
  conversationId: string;
}) {
  const sources = query.data?.sources ?? [];
  const selectedCount = sources.filter(source => source.is_selected).length;
  const [selectedPrefix, selectedSuffix] = t('已选 {0}/{1}', { 1: sources.length }).split('{0}');
  const allSelected = sources.length > 0 && selectedCount === sources.length;
  const [addOpen, setAddOpen] = useState(false);
  const [editing, setEditing] = useState<{ source: ProjectSourceSummary; title: string } | null>(null);
  const [deleting, setDeleting] = useState<ProjectSourceSummary | null>(null);
  const [error, setError] = useState('');
  const [uploading, setUploading] = useState<number | null>(null);
  const [addedIds, setAddedIds] = useState<string[]>([]);
  const actions = useWorkbenchSourceActions(projectId);
  const deletion = useDeferredDelete(projectId);
  const pending = actions.isPending;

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
  const drop = useFileDrop(files => void upload(files), pending);
  const openRename = (source: ProjectSourceSummary) => { setError(''); setEditing({ source, title: source.title }); };
  const openDelete = (source: ProjectSourceSummary) => { setError(''); setDeleting(source); };

  return <>
    {activeAnchor ? <SourceInspectorDrawer key={activeAnchor.sourceId}
      projectId={projectId} activeAnchor={activeAnchor} onBack={onBack} conversationId={conversationId}
      summary={sources.find(source => source.id === activeAnchor.sourceId)} />
    : <>
      <header className="um-wb-pane-header">
        <h2>{t('资料源')}</h2>
        <button className="um-agent-button um-wb-add" type="button" onClick={() => setAdd(true)} disabled={pending}>
          <Plus size={15} />{t('添加')}
        </button>
      </header>
      <div className="um-wb-source-body" {...drop}>
        {!addOpen && uploading !== null ? <div className="um-wb-dropzone um-wb-dropzone-small"><SourceUploadProgress percent={uploading} /></div>
          : <button type="button" className="um-wb-dropzone um-wb-dropzone-small um-file-drop-target"
              data-file-drag-active={drop['data-file-drag-active']} onClick={() => setAdd(true)} disabled={pending}>
            <UploadSimple className="um-file-drop-icon" size={18} />
            <span>{t(drop['data-file-drag-active'] ? '松开以上传' : '拖放文件到这里上传')}</span>
          </button>}
        {query.isPending && <p className="um-wb-muted" role="status">{t('正在加载资料…')}</p>}
        {query.isError && <button className="um-agent-button" onClick={() => void query.refetch()}>{t('资料列表加载失败，重试')}</button>}
        {!!sources.length && <label className="um-wb-select-all">
          <input type="checkbox" checked={allSelected} disabled={pending}
            ref={input => { if (input) input.indeterminate = selectedCount > 0 && !allSelected; }}
            onChange={() => void change({ type: 'selectAll', selected: !allSelected })} />
          <span>{t('全选')}</span><small>{selectedPrefix}<OdometerNumber value={selectedCount} />{selectedSuffix}</small>
        </label>}
        {error && !addOpen && !editing && !deleting && <p className="um-wb-error" role="alert">{error}</p>}
        <ul className="um-wb-sources">
          {sources.map(source => {
            if (deletion.pending?.id === source.id) return <li key={source.id}>
              <DeferredDelete state={deletion.pending} onUndo={deletion.undo} />
            </li>;
            const actionItems = (MenuItem: typeof DropdownMenuItem | typeof ContextMenuItem) => <>
              <MenuItem disabled={pending} onSelect={() => openRename(source)}><PencilSimple size={15} />{t('重命名')}</MenuItem>
              <MenuItem className="um-agent-menu-danger" disabled={pending || !!deletion.pending} onSelect={() => openDelete(source)}><Trash size={15} />{t('删除资料')}</MenuItem>
            </>;
            return <ContextMenu key={source.id}>
              <ContextMenuTrigger asChild>
                <li className="um-wb-source" data-selected={source.is_selected} data-motion-highlight={!addOpen && addedIds.includes(source.id) || undefined}>
                  <input type="checkbox" checked={source.is_selected} disabled={pending}
                    aria-label={t('选择资料：{0}', { 0: source.title })}
                    onChange={event => void change({ type: 'patch', sourceId: source.id, patch: { is_selected: event.target.checked } })} />
                  <div className="um-wb-source-info">
                    <button type="button" className="um-wb-source-title" title={source.title} onClick={() => onSelect({ sourceId: source.id })}>{source.title}</button>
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
          })}
        </ul>
      </div>
    </>}
    <AddSourceDialog projectId={projectId} open={addOpen} setOpen={setAdd} uploading={uploading} pending={pending} error={error}
      courseIds={new Set(sources.map(source => source.course_id))}
      onUpload={files => void upload(files)} onUrl={url => void add({ type: 'import', input: { kind: 'web_url', url } })}
      onCourse={course_id => void add({ type: 'import', input: { kind: 'course', course_id } })} />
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
      <AlertDialogContent>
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
