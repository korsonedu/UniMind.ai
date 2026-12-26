import { useImperativeHandle, useState, type Ref } from 'react';
import { DotsThree, Folder } from '@phosphor-icons/react';
import { Button } from '@/components/ui/button';
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from '@/components/ui/dropdown-menu';
import { t } from '@/i18n';
import { useWorkbenchSources } from '@/lib/workbenchApi';
import { useProjectFolder } from '@/lib/useProjectFolder';
import { formatApiErrorToast } from '@/lib/apiError';

export function ProjectFolderSettings({ projectId, disabled, ref }: {
  projectId: number; disabled: boolean; ref: Ref<() => Promise<boolean>>;
}) {
  const folder = useProjectFolder(projectId);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState('');
  const [draft, setDraft] = useState<{ id: string; name: string } | null>();
  const replacing = draft !== undefined && !!folder.snapshot;
  const { data: sources } = useWorkbenchSources(replacing ? projectId : 0);
  const affected = sources?.sources.filter(row => row.external_key.startsWith('local:' + folder.snapshot?.id + ':')).length;
  useImperativeHandle(ref, () => async () => {
    if (pending) return false;
    if (draft === undefined) return true;
    return run(async () => {
      if (draft) await folder.apply(draft.id);
      else await folder.unlink();
      setDraft(undefined);
      if (draft) await folder.sync();
    });
  });
  if (!folder.enabled) return null;
  const busy = disabled || pending || folder.syncing;
  const name = draft === undefined ? folder.snapshot?.name : draft?.name;
  const choose = () => void run(async () => {
    const picked = await window.unimindDesktop?.projectFiles?.({ projectId, action: 'preview' });
    if (picked) setDraft(picked.id === folder.snapshot?.id ? undefined : picked);
  });
  async function run(action: () => Promise<unknown>) {
    setPending(true);
    setError('');
    try { await action(); return true; }
    catch (cause) { setError(formatApiErrorToast(cause, '本地文件夹操作失败，请重试。')); return false; }
    finally { setPending(false); }
  }
  return <fieldset className="mb-[18px] min-w-0">
    <legend className="mb-2 font-medium">{t('本地文件夹')}</legend>
    <div className="flex min-w-0 items-center gap-2 rounded-lg border border-[var(--um-color-border)] bg-[var(--um-color-context)] py-1.5 pl-3 pr-1.5">
      <Folder size={17} className="shrink-0 text-muted-foreground" aria-hidden />
      <span className="min-w-0 flex-1 truncate text-sm" title={name}>
        {folder.syncing ? <span role="status">{t('正在同步文件夹…')}</span> : name ?? t('未关联文件夹')}
      </span>
      {name ? <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <button type="button" className="um-agent-icon-button" disabled={busy} aria-label={t('文件夹操作')}><DotsThree size={18} /></button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end" className="um-native-menu">
          <DropdownMenuItem onSelect={choose}>{t('更换文件夹')}</DropdownMenuItem>
          {draft === undefined && <DropdownMenuItem onSelect={() => void run(folder.sync)}>{t('立即同步')}</DropdownMenuItem>}
          <DropdownMenuItem onSelect={() => setDraft(folder.snapshot ? null : undefined)}>{t('解除关联')}</DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu> : <Button type="button" variant="outline" size="sm" disabled={busy} onClick={choose}>{t('关联文件夹')}</Button>}
    </div>
    {replacing && affected !== 0 && <p className="mt-1 text-xs text-muted-foreground">{affected
      ? t('保存后将从项目移除原文件夹的 {0} 份资料，本地文件保留。', { 0: affected })
      : t('保存后将从项目移除原文件夹同步的资料，本地文件保留。')}</p>}
    {(error || folder.error || folder.snapshot?.unavailable) && <p className="um-wb-error mt-1 text-sm" role="alert">{error || t('无法读取关联文件夹。')}</p>}
  </fieldset>;
}
