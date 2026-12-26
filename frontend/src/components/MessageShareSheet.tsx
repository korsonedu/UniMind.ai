import { useEffect, useRef, useState } from 'react';
import { Capacitor, registerPlugin } from '@capacitor/core';
import { CaretLeft, CaretRight, Copy, DownloadSimple, Export, ImageSquare, LinkSimple } from '@phosphor-icons/react';
import { toast } from 'sonner';
import { Dialog, DialogContent, DialogTitle } from '@/components/ui/dialog';
import { t } from '@/i18n';
import api from '@/lib/api';
import { getServerOrigin } from '@/lib/serverConfig';
import { shareText, type ShareItem } from '@/lib/messageShare';

const nativeShare = registerPlugin<{
  share(data: { text: string } | { images: string[] }): Promise<void>;
  save(data: { image: string }): Promise<{ saved: boolean }>;
}>('MessageShare');

async function messageImages(text: string) {
  const artwork = new Image();
  artwork.src = '/share-abstract.webp';
  const signature = '600 40px "DM Sans", system-ui, sans-serif';
  await Promise.all([artwork.decode(), document.fonts.load(signature)]);

  const canvas = document.createElement('canvas');
  const ctx = canvas.getContext('2d')!;
  const lines: { text: string; y: number; font: string }[] = [];
  let y = 128;
  const typeset = (content: string, size: number) => {
    const font = `300 ${size}px "PingFang SC", "Noto Sans SC", system-ui, sans-serif`;
    ctx.font = font;
    const push = (line: string) => {
      lines.push({ text: line.trimEnd(), font, y: y + size });
      y += size * 1.48;
    };
    for (const paragraph of content.split('\n')) {
      let line = '';
      for (const part of paragraph.match(/[a-zA-Z0-9']+|./gu) ?? []) {
        const chunks = ctx.measureText(part).width > 850 ? Array.from(part) : [part];
        for (const chunk of chunks) {
          if (ctx.measureText(line + chunk).width > 850 && !/^[，。？！、：；）》,.!?]$/.test(chunk)) {
            push(line);
            line = '';
          }
          if (line || chunk.trim()) line += chunk;
        }
      }
      push(line);
    }
  };
  const content = text.trim().replace(/^#{1,6}\s+/gm, '').replace(/\*\*([^*\n]+)\*\*/g, '$1')
    .replace(/^\|[ :|-]+\|\s*$/gm, '').replace(/^\|(.+)\|$/gm, '$1').replace(/ +\| +/g, '   ·   ');
  const lead = content.match(/^.{1,36}?(?:[。！？]|[.!?](?=\s)|\n|$)/u)?.[0] ?? '';
  const rest = content.slice(lead.length).trimStart();
  if (lead) typeset(lead.trim(), rest ? 70 : 82);
  if (lead && rest) y += 28;
  if (rest) typeset(rest, rest.length > 180 ? 44 : 50);

  canvas.width = 1080;
  canvas.height = 1440;
  const pages: (typeof lines)[] = [];
  let top = 0;
  for (const line of lines) {
    if (!pages.length || line.y - top > 970) {
      if (!line.text) continue;
      top = pages.length ? line.y - 175 : 0;
      pages.push([]);
    }
    pages[pages.length - 1].push({ ...line, y: line.y - top });
  }
  const files: File[] = [];
  for (const [index, page] of pages.entries()) {
    ctx.fillStyle = '#100f0e';
    ctx.fillRect(0, 0, 1080, 1440);
    ctx.drawImage(artwork, 0, 1440 - artwork.height);
    const bottom = page[page.length - 1].y;
    if (bottom > 520) {
      const shade = ctx.createLinearGradient(0, 490, 0, bottom + 200);
      shade.addColorStop(0, '#100f0e');
      shade.addColorStop(.74, '#100f0ed9');
      shade.addColorStop(1, '#100f0e00');
      ctx.fillStyle = shade;
      ctx.fillRect(0, 490, 1080, 950);
    }
    ctx.save();
    ctx.fillStyle = '#f2ede5';
    for (const line of page) {
      ctx.font = line.font;
      ctx.fillText(line.text, 96, line.y);
    }
    if (pages.length > 1) {
      ctx.font = '32px system-ui';
      ctx.fillText(`${index + 1} / ${pages.length}`, 96, 1362);
    }
    ctx.font = signature;
    ctx.textAlign = 'center';
    ctx.letterSpacing = '10px';
    ctx.fillText('unimind.ai', 545, 1362);
    ctx.restore();
    const blob = await new Promise<Blob | null>(resolve => canvas.toBlob(resolve, 'image/png'));
    if (!blob) throw new Error();
    files.push(new File([blob], pages.length > 1 ? `UniMind-${index + 1}.png` : 'UniMind.png', { type: blob.type }));
  }
  return files;
}

function dataUrl(file: File) {
  return new Promise<string>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result));
    reader.onerror = reject;
    reader.readAsDataURL(file);
  });
}

export function MessageShareSheet({ items, onClose }: {
  items: ShareItem[]; onClose: (done?: boolean) => void;
}) {
  const [files, setFiles] = useState<File[]>([]);
  const [page, setPage] = useState(0);
  const image = useRef<HTMLImageElement>(null);
  const download = useRef<HTMLAnchorElement>(null);
  const [busy, setBusy] = useState(false);
  const [manualCopy, setManualCopy] = useState('');
  const text = shareText(items);
  const file = files[page];
  const native = Capacitor.isPluginAvailable('MessageShare');
  const canShare = native || (typeof navigator.share === 'function' && (!file || navigator.canShare?.({ files })));
  const endpoint = items.every(item => item.id) ? `/ai/messages/${items[0].id}/share/` : '';

  useEffect(() => {
    if (!file) return;
    const url = URL.createObjectURL(file);
    if (image.current) image.current.src = url;
    if (download.current) download.current.href = url;
    return () => URL.revokeObjectURL(url);
  }, [file]);

  const run = async (action: () => Promise<void>, errorText: string) => {
    setBusy(true);
    try {
      await action();
    } catch (error) {
      if (!(error instanceof Error && error.name === 'AbortError')) toast.error(errorText);
    } finally {
      setBusy(false);
    }
  };

  const share = () => run(async () => {
    if (native) await nativeShare.share(file ? { images: await Promise.all(files.map(dataUrl)) } : { text });
    else await navigator.share(file ? { files } : { text });
    onClose(true);
  }, t('分享失败，请重试'));

  const copy = (asLink: boolean) => run(async () => {
    let value = text;
    if (asLink) {
      const { data } = await api.post(endpoint, { messages: items.map(({ id, text }) => ({ id, text })) });
      if (!data.path) throw new Error();
      value = new URL(data.path, getServerOrigin()).href;
    }
    try {
      await navigator.clipboard.writeText(value);
      toast.success(asLink ? t('链接已复制') : t('已复制'));
      onClose(true);
    } catch {
      setManualCopy(value);
      toast.error(t('复制失败，请手动选中复制。'));
    }
  }, t('链接生成失败，请重试'));

  const save = () => run(async () => {
    const { saved } = await nativeShare.save({ image: await dataUrl(file) });
    if (saved) toast.success(t('图片已保存'));
  }, t('图片保存失败，请重试'));

  return <Dialog open onOpenChange={() => onClose()}>
    <DialogContent compact aria-describedby={undefined} className="gap-3" onOpenAutoFocus={event => event.preventDefault()}>
      <DialogTitle className="flex items-center gap-2">
        {file && <button aria-label={t('返回')} className="-ml-2 p-2" onClick={() => {
          setPage(0); setFiles([]);
        }}><CaretLeft size={18} /></button>}
        {file ? t('分享图片') : t('分享')}
      </DialogTitle>
      {file ? <>
        <img ref={image} className="mx-auto w-[min(100%,31dvh)] rounded-xl shadow-sm" alt={t('分享图片')} />
        {files.length > 1 && <div className="flex items-center justify-center gap-4 text-sm tabular-nums">
          <button aria-label={t('上一页')} className="p-3 disabled:opacity-30" disabled={!page || busy} onClick={() => setPage(page - 1)}><CaretLeft size={20} /></button>
          {page + 1} / {files.length}
          <button aria-label={t('下一页')} className="p-3 disabled:opacity-30" disabled={page + 1 === files.length || busy} onClick={() => setPage(page + 1)}><CaretRight size={20} /></button>
        </div>}
        <div className="um-message-share">
          {canShare && <button disabled={busy} onClick={share}><Export />{files.length > 1 ? t('分享全部') : t('分享图片')}</button>}
          {native ? <button disabled={busy} onClick={save}><DownloadSimple />{files.length > 1 ? t('保存本页') : t('保存图片')}</button>
            : <a ref={download} download={file.name}><DownloadSimple />{files.length > 1 ? t('下载本页') : t('下载图片')}</a>}
        </div>
      </> : <>
        <div className="um-message-share">
          {canShare && <button disabled={busy} onClick={share}><Export />{t('系统分享')}</button>}
          <button disabled={busy} onClick={() => run(async () => setFiles(await messageImages(text)), t('图片生成失败，请重试'))}><ImageSquare />{t('生成图片')}</button>
          {endpoint && <button disabled={busy} onClick={() => copy(true)}><LinkSimple />{t('复制链接')}</button>}
          <button disabled={busy} onClick={() => copy(false)}><Copy />{t('复制文字')}</button>
        </div>
        {endpoint && <p className="text-center text-xs text-muted-foreground">{t('持链接者可在 7 天内查看所选消息')}</p>}
        {manualCopy && <input aria-label={t('手动复制')} readOnly value={manualCopy} onFocus={event => event.currentTarget.select()} className="w-full rounded-lg bg-muted p-3 text-sm" />}
      </>}
    </DialogContent>
  </Dialog>;
}
