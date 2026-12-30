import { useEffect, useMemo, useRef, useState } from 'react';
import { Camera, FileText, Image, At, Plus, X, PushPin } from '@phosphor-icons/react';
import { toast } from 'sonner';
import { Dialog, DialogContent, DialogTitle } from './ui/dialog';
import { Popover, PopoverContent, PopoverTrigger } from './ui/popover';
import { t } from '@/i18n';
import { tabDraft, saveTabDraft } from '@/lib/conversationRecovery';
import api from '@/lib/api';
import { normalizeApiError } from '@/lib/apiError';

export type Material = { title: string; chunk_id?: number; offset?: number; text?: string; url?: string; truncated?: boolean; kind?: string; id?: string; version?: string; pinned?: boolean };
export type Origin = { message: number; action: 'branch' | 'edit' | 'explain' | 'regenerate' | 'reply'; basis?: 'original' | 'latest'; excerpt?: string };

export function MaterialPreview({ item, file }: { item: Material; file?: File }) {
  const [open, setOpen] = useState(false);
  const [preview, setPreview] = useState<string>();
  const [pdf, setPdf] = useState<string>();
  useEffect(() => {
    if (!open || !file?.name.toLowerCase().endsWith('.pdf')) return;
    const url = URL.createObjectURL(file.slice(0, file.size, 'application/pdf'));
    setPdf(url);
    return () => { URL.revokeObjectURL(url); setPdf(undefined); };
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

function ReferencePicker({ add, close }: { add: (item: Material) => void; close: () => void }) {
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

async function imageData(file: File) {
  const bitmap = await createImageBitmap(file);
  const canvas = document.createElement('canvas');
  const scale = Math.min(1, 1800 / Math.max(bitmap.width, bitmap.height));
  canvas.width = bitmap.width * scale;
  canvas.height = bitmap.height * scale;
  const context = canvas.getContext('2d')!;
  context.fillStyle = 'white';
  context.fillRect(0, 0, canvas.width, canvas.height);
  context.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
  bitmap.close();
  const data = canvas.toDataURL('image/jpeg', .88);
  return data.length < 2000000 ? data : canvas.toDataURL('image/jpeg', .55);
}

export function useChatMaterials(id: string, mobile: boolean, mention: () => void) {
  const originals = useRef(new WeakMap<Material, File>());
  const [sent, setSent] = useState<Record<string, File[]>>({});
  const savedFiles = useMemo(() => {
    const previous = window.history.state?.chatFiles;
    return previous?.id === id ? previous.files as File[] : [];
  }, [id]);
  const [byChat, setByChat] = useState<Record<string, Material[]>>({});
  const saved = useMemo(() => tabDraft<Material[]>(id, []), [id]);
  const items = byChat[id] ?? saved;
  useEffect(() => { saveTabDraft(id, items.length ? items : undefined); }, [id, items]);
  const update = (fn: (items: Material[]) => Material[]) => setByChat(prev => ({ ...prev, [id]: fn(prev[id] ?? saved) }));
  const [open, setOpen] = useState(false);
  const [picker, setPicker] = useState(false);
  const [busy, setBusy] = useState(false);
  const files = useRef<HTMLInputElement>(null);
  const camera = useRef<HTMLInputElement>(null);
  const pictures = useRef<HTMLInputElement>(null);
  const add = (item: Material) => {
    if (item.kind && items.some(row => row.kind === item.kind && row.id === item.id)) return;
    const group = items.filter(row => item.kind ? row.kind : item.url ? row.url : !row.url && !row.kind);
    if (group.length >= (item.kind ? 5 : 3)) return toast.error(t('本次引用数量已达上限'));
    update(list => [...list, item]);
  };
  const upload = async (file?: File) => {
    if (!file || busy) return;
    setBusy(true);
    try {
      if (file.type.startsWith('image/')) add({ title: file.name, url: await imageData(file) });
      else {
        const body = new FormData();
        body.append('file', file);
        const { data } = await api.post<Material>('/ai/chat/document/', body);
        originals.current.set(data, file);
        add(data);
      }
    } catch (error) { toast.error(normalizeApiError(error, t('文件读取失败')).message); }
    finally { setBusy(false); }
  };
  const input = (ref: typeof files, accept: string) => <input type="file" hidden ref={ref} accept={accept}
    capture={ref === camera ? 'environment' : undefined}
    onChange={event => { void upload(event.target.files?.[0]); event.target.value = ''; }} />;
  const button = <>
    {input(files, '.pdf,.docx,.pptx,.txt,.md')}{input(pictures, 'image/*')}{mobile && input(camera, 'image/*')}
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild><button className="um-agent-icon-button" aria-label={t('添加')}><Plus size={21} /></button></PopoverTrigger>
      <PopoverContent align="start" side="top" className="grid w-44 gap-1 p-1 text-sm [&_button]:flex [&_button]:items-center [&_button]:gap-2 [&_button]:rounded-lg [&_button]:p-2 hover:[&_button]:bg-muted"
        onClick={() => setOpen(false)} onCloseAutoFocus={event => event.preventDefault()}>
        {mobile && <button onClick={() => camera.current?.click()}><Camera />{t('拍照')}</button>}
        <button onClick={() => pictures.current?.click()}><Image />{t('选择图片')}</button>
        <button onClick={() => files.current?.click()}><FileText />{t('上传资料')}</button>
        <button onClick={mention}><At />{t('引用笔记')}</button>
        <button onClick={() => setPicker(true)}><At />{t('添加引用')}</button>
      </PopoverContent>
    </Popover>
    {picker && <ReferencePicker add={add} close={() => setPicker(false)} />}
  </>;
  const panel = (busy || items.length > 0) && <div className="note-mention-chips py-2">
    {busy && <small role="status">{t('正在读取资料…')}</small>}
    {items.map((item, i) => <span className="note-mention-chip" key={i}>
      <MaterialPreview item={item} file={originals.current.get(item)} />
      <button aria-label={t('持续引用')} aria-pressed={!!item.pinned} onClick={() =>
        update(list => list.map(x => {
          if (x !== item) return x;
          const next = { ...x, pinned: !x.pinned };
          const file = originals.current.get(x);
          if (file) originals.current.set(next, file);
          return next;
        }))}><PushPin size={15} weight={item.pinned ? 'fill' : 'regular'} /></button>
      <button aria-label={t('移除引用 {0}', { 0: item.title })} onClick={() => update(list => list.filter(x => x !== item))}><X size={14} /></button>
    </span>)}
  </div>;
  const images = items.filter(x => x.url).map(x => ({ url: x.url, alt: x.title }));
  const documents = items.filter(x => !x.url && !x.kind).map(({ title, text, truncated }) => ({ title, text, truncated }));
  const references = items.filter(x => x.kind).map(({ kind, id, version, chunk_id, offset }) => ({ kind, id, version, chunk_id, offset }));
  const payload = { ...(images.length && { images }), ...(documents.length || references.length ? { chat_materials: { documents, references } } : {}) };
  return { panel, button, busy, upload, payload,
    projectFiles: sent[id] ?? savedFiles,
    clear: () => {
      const files = items.flatMap(item => originals.current.get(item) ?? []);
      if (files.length) {
        const merged = Array.from(new Set([...(sent[id] ?? savedFiles), ...files]));
        setSent(previous => ({ ...previous, [id]: merged }));
        try {
          window.history.replaceState({ ...window.history.state, chatFiles: { id, files: merged } }, '');
        } catch { /* The in-memory originals remain available if history storage is full. */ }
      }
      update(list => list.filter(x => x.pinned || !items.includes(x)));
    },
    restore: () => update(list => [...items.filter(x => !x.pinned && !list.includes(x)), ...list]),
  };
}
