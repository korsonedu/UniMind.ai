import { useState } from 'react';
import { DotsThree, Folder } from '@phosphor-icons/react';
import { Button } from '@/components/ui/button';
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from '@/components/ui/dropdown-menu';
import { t } from '@/i18n';
import { useProjectFolder } from '@/lib/useProjectFolder';
import { formatApiErrorToast } from '@/lib/apiError';

export function ProjectFolderSettings({ projectId, disabled }: { projectId: number; disabled: boolean }) {
  const folder = useProjectFolder(projectId);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState('');
  if (!folder.enabled) return null;
  const busy = disabled || pending || folder.syncing;
  const name = folder.snapshot?.name;
  const choose = () => void run(async () => { if (await folder.choose()) await folder.sync(); });
  async function run(action: () => Promise<unknown>) {
    setPending(true);
    setError('');
    try { await action(); }
    catch (cause) { setError(formatApiErrorToast(cause, '本地文件夹操作失败，请重试。')); }
    finally { setPending(false); }
  }
  return <fieldset className="mb-[18px] min-w-0">
    <legend className="mb-2 font-medium">{t('本地文件夹')}</legend>
    <div className="flex min-w-0 items-center gap-2 rounded-lg border border-[var(--um-color-border)] bg-[var(--um-color-context)] py-1.5 pl-3 pr-1.5">
      <Folder size={17} className="shrink-0 text-muted-foreground" aria-hidden />
      <span className="min-w-0 flex-1 truncate text-sm" title={name}>
        {folder.syncing ? <span role="status">{t('正在同步文件夹…')}</span> : name ?? t('未关联文件夹')}
      </span>
      {folder.snapshot ? <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <button type="button" className="um-agent-icon-button" disabled={busy} aria-label={t('文件夹操作')}><DotsThree size={18} /></button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end" className="um-native-menu">
          <DropdownMenuItem onSelect={choose}>{t('更换文件夹')}</DropdownMenuItem>
          <DropdownMenuItem onSelect={() => void run(folder.sync)}>{t('立即同步')}</DropdownMenuItem>
          <DropdownMenuItem onSelect={() => void run(folder.unlink)}>{t('解除关联')}</DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu> : <Button type="button" variant="outline" size="sm" disabled={busy} onClick={choose}>{t('关联文件夹')}</Button>}
    </div>
    {(error || folder.error || folder.snapshot?.unavailable) && <p className="um-wb-error mt-1 text-sm" role="alert">{error || t('无法读取关联文件夹。')}</p>}
  </fieldset>;
}
