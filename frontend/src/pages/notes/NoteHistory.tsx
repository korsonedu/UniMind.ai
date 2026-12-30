import { useEffect, useState } from 'react';
import { Dialog, DialogContent, DialogTitle } from '@/components/ui/dialog';
import { getLocale, t } from '@/i18n';
import { notesApi, type Note } from '@/lib/notes';

export function NoteHistory({ note, versions, close, restore, busy }: {
  note: Note; versions: Awaited<ReturnType<typeof notesApi.history>>; close: () => void;
  restore: (title: string, content: string) => void; busy: boolean;
}) {
  const [version, setVersion] = useState(versions[0]?.version);
  const [old, setOld] = useState<Awaited<ReturnType<typeof notesApi.revision>>>();
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    if (!version) return;
    const controller = new AbortController();
    void notesApi.revision(note.id, version, controller.signal)
      .then(data => { if (!controller.signal.aborted) setOld(data); })
      .catch(() => { if (!controller.signal.aborted) setFailed(true); });
    return () => controller.abort();
  }, [note.id, version]);
  return <Dialog open onOpenChange={close}><DialogContent aria-describedby={undefined}>
    <DialogTitle>{t('版本历史')}</DialogTitle>
    {!versions.length ? <p>{t('尚无更早的版本')}</p> : <>
      <select className="w-full min-w-0 rounded-lg border bg-background p-2 text-sm" value={version}
        aria-label={t('历史版本')} onChange={e => { setOld(undefined); setFailed(false); setVersion(Number(e.target.value)); }}>
        {versions.map(row => <option key={row.version} value={row.version}>v{row.version} · {new Date(row.updated_at).toLocaleString(getLocale())} · {row.title}</option>)}
      </select>
      {failed ? <p role="alert">{t('无法加载版本，请重试。')}</p> : !old ? <p>{t('加载中…')}</p>
        : old.current !== note.version ? <p role="alert">{t('笔记已在其他位置更新，请重新打开。')}</p> : <>
          <div className="max-h-[50dvh] overflow-auto whitespace-pre-wrap break-words text-sm leading-6">
            <h3 className="mb-2 font-medium">{t('与当前版本的差异')}</h3>
            {!old.changes.length && t('标题和正文相同')}
            {old.changes.map((line, i) => line.startsWith('@@') ? <hr key={i} className="my-2" /> :
              line.startsWith('-') ? <del key={i} className="block bg-red-500/10">{line}</del> :
              line.startsWith('+') ? <ins key={i} className="block bg-green-500/10 no-underline">{line}</ins> : <div key={i}>{line}</div>)}
            <details className="mt-4"><summary>{t('查看历史原文')}</summary><strong>{old.title}</strong><p>{old.content}</p></details>
          </div>
          <button className="rounded-lg bg-primary py-2 text-primary-foreground disabled:opacity-50"
            disabled={busy || !old.changes.length} onClick={() => restore(old.title, old.content)}>{t('恢复此版本')}</button>
        </>}
    </>}
  </DialogContent></Dialog>;
}
