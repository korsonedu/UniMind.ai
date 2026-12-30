import { useEffect, useState } from 'react';
import { Dialog, DialogContent, DialogTitle } from './ui/dialog';
import { t } from '@/i18n';
import api from '@/lib/api';

export type Material = { title: string; chunk_id?: number; offset?: number; text?: string; url?: string; truncated?: boolean; kind?: string; id?: string; version?: string; pinned?: boolean };
export type Origin = { message: number; action: 'branch' | 'edit' | 'explain' | 'regenerate' | 'reply'; basis?: 'original' | 'latest'; excerpt?: string };

export function MaterialPreview({ item, file }: { item: Material; file?: File }) {
  const [open, setOpen] = useState(false);
  const [preview, setPreview] = useState<string>();
  const [pdf, setPdf] = useState<string>();
  useEffect(() => {
    if (!open || !file?.name.toLowerCase().endsWith('.pdf')) return;
    const url = URL.createObjectURL(file.slice(0, file.size, 'application/pdf'));
    const frame = requestAnimationFrame(() => setPdf(url));
    return () => { cancelAnimationFrame(frame); URL.revokeObjectURL(url); setPdf(undefined); };
  }, [file, open]);
  useEffect(() => {
    if (!open || !item.kind || item.text !== undefined) return;
    const controller = new AbortController();
    const { kind, id, version, offset, chunk_id } = item;
    void api.get<Material>('/ai/chat/references/', { params: { kind, id, version, offset, chunk_id }, signal: controller.signal })
      .then(({ data }) => setPreview(data.text || t('没有可预览的正文。')))
      .catch(() => { if (!controller.signal.aborted) setPreview(t('原引用已更新或暂时不可用。')); });
    return () => { controller.abort(); setPreview(undefined); };
  }, [open, item]);
  return <>
    <button className="max-w-44 truncate text-left" onClick={() => setOpen(true)}>{item.title}</button>
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogContent aria-describedby={undefined}>
        <DialogTitle className="break-all">{item.title}</DialogTitle>
        {pdf ? <><iframe title={item.title} className="h-[65dvh] w-full" src={pdf} />
          <a href={pdf} target="_blank" rel="noopener noreferrer">{t('在新窗口打开 PDF')}</a></>
          : item.url ? <img className="max-h-[65dvh] object-contain" src={item.url} alt={item.title} />
          : <div className="max-h-[60dvh] overflow-auto whitespace-pre-wrap break-words text-sm">{item.text ?? preview ?? t('正在读取原文…')}</div>}
        {item.truncated && <small>{t('本次仅引用前 12000 字')}</small>}
      </DialogContent>
    </Dialog>
  </>;
}

export function SentMaterials({ metadata }: { metadata?: Record<string, unknown> }) {
  const docs = (metadata?.chat_materials as { documents?: Material[] })?.documents ?? [];
  const images = (metadata?.chat_images as { url: string; alt?: string }[] ?? []).filter(i => i.url.startsWith('data:image/'));
  const refs = metadata?.chat_references as Material[] ?? [];
  if (!docs.length && !images.length && !refs.length) return null;
  return <div className="note-mention-chips note-message-attachments">
    {[...docs, ...images.map(i => ({ title: i.alt || t('图片'), url: i.url }))].map((item, i) =>
      <span className="note-mention-chip" key={i}><MaterialPreview item={item} /></span>)}
    {refs.map(item => <span key={item.kind + ':' + item.id} className="note-mention-chip">{item.kind} · <MaterialPreview item={item} /></span>)}
  </div>;
}

export function ReferencePicker({ add, close }: { add: (item: Material) => void; close: () => void }) {
  const [kind, setKind] = useState('对话');
  const [query, setQuery] = useState('');
  const [rows, setRows] = useState<Material[]>();
  const [error, setError] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    const timer = setTimeout(() => {
      void api.get<Material[]>('/ai/chat/references/', { params: { kind, q: query }, signal: controller.signal })
        .then(({ data }) => { if (!controller.signal.aborted) setRows(data); })
        .catch(() => { if (!controller.signal.aborted) setError(true); });
    }, 160);
    return () => { clearTimeout(timer); controller.abort(); };
  }, [kind, query]);
  const reset = () => { setRows(undefined); setError(false); };
  return <Dialog open onOpenChange={close}><DialogContent aria-describedby={undefined}>
    <DialogTitle>{t('添加引用')}</DialogTitle>
    <div className="flex flex-wrap gap-2">{['对话', '分支', '资料', '知识点', '学习成果', '课程'].map(label =>
      <button key={label} className="rounded-lg px-2 py-1 text-sm aria-pressed:bg-muted" aria-pressed={kind === label}
        onClick={() => { if (kind !== label) { reset(); setKind(label); } }}>{t(label)}</button>)}</div>
    <input className="rounded-lg border px-3 py-2" aria-label={t('搜索引用')} placeholder={t('搜索')} value={query}
      onChange={event => { reset(); setQuery(event.target.value); }} />
    <div className="max-h-[46dvh] overflow-auto text-sm">{error ? t('搜索失败，请重新输入') : !rows ? t('搜索中…') : !rows.length ? t('暂无匹配内容') :
      rows.map(item => <button key={item.id} className="block w-full rounded-lg p-2 text-left hover:bg-muted" onClick={() => { add(item); close(); }}>
        <span className="line-clamp-1">{item.title}</span><small className="line-clamp-2 text-muted-foreground">{item.text}</small>
      </button>)}</div>
  </DialogContent></Dialog>;
}
