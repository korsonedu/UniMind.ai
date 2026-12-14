import { useState } from 'react';
import { t } from '@/i18n';
import { useProjectFolder } from '@/lib/useProjectFolder';
import { formatApiErrorToast } from '@/lib/apiError';

export function ProjectFolderSettings({ projectId, disabled }: { projectId: number; disabled: boolean }) {
  const folder = useProjectFolder(projectId);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState('');
  if (!folder.enabled) return null;
  async function run(action: () => Promise<unknown>) {
    setPending(true);
    setError('');
    try { await action(); }
    catch (cause) { setError(formatApiErrorToast(cause, '本地文件夹操作失败，请重试。')); }
    finally { setPending(false); }
  }
  return <fieldset className="mb-4 min-w-0">
    <legend className="mb-2 font-medium">{t('本地文件夹')}</legend>
    {folder.snapshot && <p className="mb-2 truncate">{folder.snapshot.name}</p>}
    <p className="mb-2 text-sm text-muted-foreground">{t('小宇可以操作关联文件夹。纳入资料库的文件会上传到项目中解析。')}</p>
    <div className="flex flex-wrap gap-2">
      <button type="button" className="um-agent-button" disabled={disabled || pending}
        onClick={() => void run(async () => { if (await folder.choose()) await folder.sync(); })}>
        {folder.snapshot ? t('更换文件夹') : t('关联文件夹')}
      </button>
      {folder.snapshot && <>
        <button type="button" className="um-agent-button" disabled={disabled || pending}
          onClick={() => void run(folder.sync)}>{t('立即同步')}</button>
        <button type="button" className="um-agent-button" disabled={disabled || pending}
          onClick={() => void run(folder.unlink)}>{t('解除关联')}</button>
      </>}
    </div>
    {(error || folder.error || folder.snapshot?.unavailable) && <p className="um-wb-error" role="alert">{error || t('无法读取关联文件夹。')}</p>}
    {folder.syncing && <p role="status">{t('正在同步文件夹…')}</p>}
  </fieldset>;
}
