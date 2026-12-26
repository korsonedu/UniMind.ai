import { useEffect, useState } from 'react';
import { Button } from '@/components/ui/button';
import { t } from '@/i18n';
import { noteFolder, openNoteFolder } from '@/lib/noteFiles';

export function NoteStorageSettings({ userId }: { userId: number }) {
  const [folder, setFolder] = useState<{ path: string; isDefault: boolean }>();
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState('');
  useEffect(() => {
    let active = true;
    void noteFolder(userId, 'location').then(result => {
      if (active) setFolder(result);
    }).catch(() => {
      if (active) setError('无法读取存储位置');
    }).finally(() => { if (active) setBusy(false); });
    return () => { active = false; };
  }, [userId]);

  const change = async (action: 'open' | 'choose' | 'reset') => {
    setBusy(true); setError('');
    try {
      if (action === 'open') await openNoteFolder(userId);
      else setFolder(await noteFolder(userId, action));
    } catch {
      setError(action === 'open' ? '请在文件管理器中打开此目录。' : '未能更改存储位置，请检查目录权限。');
    } finally { setBusy(false); }
  };

  return <>
    <h3 className="um-settings-group-title">{t('本地笔记')}</h3>
    <section className="um-settings-group">
      <div className="um-settings-row">
        <div>
          <span>{t(folder?.isDefault ? '默认存储位置' : '存储位置')}</span>
          <p className="break-all" dir="auto">{folder?.path || (busy ? t('加载中…') : '')}</p>
        </div>
        <Button variant="outline" disabled={busy || !folder} onClick={() => void change('open')}>{t('打开目录')}</Button>
      </div>
      <div className="um-settings-row flex-wrap">
        <div className="um-desktop-actions">
          <Button variant="outline" disabled={busy} onClick={() => void change('choose')}>{t('更改位置')}</Button>
          {folder && !folder.isDefault && <Button variant="ghost" disabled={busy} onClick={() => void change('reset')}>{t('恢复默认')}</Button>}
        </div>
      </div>
      {error && <div className="um-settings-row" role="status">{t(error)}</div>}
    </section>
  </>;
}
