import { useContext, useEffect, useMemo, useRef, useState } from 'react';
import { ArrowLeft, ArrowUpRight, CaretLeft, CaretRight, Graph, Spinner } from '@phosphor-icons/react';
import { t } from '@/i18n';
import { Link } from 'react-router-dom';
import * as Dialog from '@radix-ui/react-dialog';
import { MobileDismissHandle } from '@/components/MobileDismissHandle';
import { rememberReading, sourceIsProcessing, useWorkbenchSourceDetail } from '@/lib/workbenchApi';
import type { PageRegion, ProjectSourceSummary, SourceAnchor } from '@/types/workbench';
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from '@/components/ui/dropdown-menu';
import { WorkbenchCitationContext, type GraphPassage } from './workbenchCitations';
import { WorkbenchPlaybackLink } from './WorkbenchPlaybackLink';
import { useWorkbenchBlob } from './useWorkbenchBlob';
import { findAnchoredChunk, formatTimestamp, sourcePlaybackHref, sourceTypeLabel } from './workbenchSourcePresentation';

function PdfPreview({ path, page, title }: { path: string; page: number; title: string }) {
  const { url: blobUrl, retry } = useWorkbenchBlob(path);
  if (blobUrl === null) return <button className="um-agent-button" onClick={retry}>{t('原文件加载失败，重试')}</button>;
  if (!blobUrl) return <p className="um-wb-muted" role="status">{t('正在打开 PDF…')}</p>;
  const href = `${blobUrl}#page=${page}`;
  return <div className="um-wb-pdf">
    <a href={href} target="_blank" rel="noopener noreferrer">{t('在新窗口打开 PDF')}<ArrowUpRight size={13} /></a>
    <iframe src={href} title={title} />
  </div>;
}

function ImagePreview({ path, title, page = 1 }: { path: string; title: string; page?: number }) {
  const context = useContext(WorkbenchCitationContext);
  const anchor = context?.readerAnchor;
  const source = context?.projectSources?.find(row => row.id === anchor?.sourceId);
  const [drawing, setDrawing] = useState(false);
  const start = useRef<[number, number] | null>(null);
  const [box, setBox] = useState<PageRegion>();
  const region = box ?? (page === anchor?.pageNumber ? anchor.region : undefined);
  const { url, retry } = useWorkbenchBlob(path);
  if (url === null) return <button className="um-agent-button" onClick={retry}>{t('原文件加载失败，重试')}</button>;
  if (!url) return <p className="um-wb-muted" role="status">{t('正在打开图片…')}</p>;
  const point = (event: React.PointerEvent<HTMLImageElement>): [number, number] => {
    const rect = event.currentTarget.getBoundingClientRect();
    const clamp = (value: number) => Math.max(0, Math.min(1, value));
    return [clamp((event.clientX - rect.left) / rect.width), clamp((event.clientY - rect.top) / rect.height)];
  };
  return <div className="relative w-full">
    <img className="um-wb-image-preview" style={{ maxHeight: 'none', touchAction: drawing ? 'none' : 'auto', cursor: drawing ? 'crosshair' : undefined }}
      draggable={false} src={url} alt={title}
      onPointerDown={event => {
        if (!drawing) return;
        event.currentTarget.setPointerCapture(event.pointerId);
        start.current = point(event);
        setBox(undefined);
      }}
      onPointerMove={event => {
        if (!start.current) return;
        const [x, y] = start.current;
        const [u, v] = point(event);
        setBox([Math.min(x, u), Math.min(y, v), Math.abs(u - x), Math.abs(v - y)]);
      }}
      onPointerCancel={() => { start.current = null; setBox(undefined); }}
      onPointerUp={event => {
        if (!start.current || !source) return;
        start.current = null;
        if (!box || box[2] < .01 || box[3] < .01) return;
        const img = event.currentTarget;
        const [x, y, width, height] = box;
        const w = width * img.naturalWidth, h = height * img.naturalHeight;
        const canvas = document.createElement('canvas');
        const scale = Math.min(1, 1400 / Math.max(w, h));
        canvas.width = Math.ceil(w * scale);
        canvas.height = Math.ceil(h * scale);
        canvas.getContext('2d')!.drawImage(img, x * img.naturalWidth, y * img.naturalHeight, w, h, 0, 0, canvas.width, canvas.height);
        context?.ask?.({ sourceId: source.id, updated: source.updated_at, pageNumber: page, region: box }, canvas.toDataURL('image/jpeg', .85));
        setDrawing(false);
      }} />
    {region && <div className="pointer-events-none absolute border-2 border-primary bg-primary/10" style={{
      left: region[0] * 100 + '%', top: region[1] * 100 + '%', width: region[2] * 100 + '%', height: region[3] * 100 + '%',
    }} />}
    {source?.status === 'ready' && context?.ask && <button type="button" className="absolute right-1 top-1 rounded-md border bg-background/95 p-1 text-xs"
      onClick={() => { setDrawing(!drawing); setBox(undefined); }}>{drawing ? t('取消框选') : t('框选提问')}</button>}
  </div>;
}

function PageImages({ path, count, page, onScroll }: { path: string; count: number; page: number; onScroll: React.UIEventHandler<HTMLDivElement> }) {
  const scroller = useRef<HTMLDivElement>(null);
  const [visible, setVisible] = useState(new Set<number>());
  useEffect(() => {
    const root = scroller.current!;
    const observer = new IntersectionObserver(entries => {
      setVisible(previous => {
        const next = new Set(previous);
        for (const entry of entries) {
          const number = Number((entry.target as HTMLElement).dataset.page);
          if (entry.isIntersecting) next.add(number);
          else next.delete(number);
        }
        return next;
      });
    }, { root, rootMargin: '400px 0px' });
    for (const child of root.children) observer.observe(child);
    return () => observer.disconnect();
  }, [count]);
  useEffect(() => {
    scroller.current?.children[page - 1]?.scrollIntoView({ block: 'start' });
  }, [page, count]);

  return <div ref={scroller} className="um-source-pages" onScroll={onScroll}>
    {Array.from({ length: count }, (_, i) => i + 1).map(number =>
      <div key={number} style={{ aspectRatio: '1 / 1.414' }} data-page={number} onLoad={event => {
        const image = event.target as HTMLImageElement;
        event.currentTarget.style.aspectRatio = `${image.naturalWidth} / ${image.naturalHeight}`;
      }}>
        {visible.has(number) && <ImagePreview page={number} path={`${path}?page=${number}`} title={t('第 {0} 页', { 0: number })} />}
      </div>)}
  </div>;
}

function excerpt(text: string, quote?: string) {
  const offset = quote ? text.indexOf(quote) : -1;
  if (offset < 0 || !quote) return text;
  return <>{text.slice(0, offset)}<mark>{quote}</mark>{text.slice(offset + quote.length)}</>;
}

export function SourceInspectorDrawer({ projectId, activeAnchor, summary, conversationId, onBack, onLocateSource, mobile }: {
  mobile: boolean;
  projectId: number;
  activeAnchor: SourceAnchor;
  summary?: ProjectSourceSummary;
  conversationId: string;
  onBack: () => void;
  onLocateSource?: (source: ProjectSourceSummary, target?: SourceAnchor) => void;
}) {
  const [textMode, setTextMode] = useState(!!(activeAnchor.quote || activeAnchor.span));
  const [find, setFind] = useState('');
  const detail = useWorkbenchSourceDetail(projectId, activeAnchor.sourceId, summary);
  const source = detail.data;
  const [pages, setPages] = useState(!mobile && !!activeAnchor.region);
  const [selection, setSelection] = useState<{ chunkId: number; quote: string }>();
  useEffect(() => {
    const read = () => {
      const range = window.getSelection();
      const quote = range?.toString().trim();
      const node = range?.anchorNode?.parentElement?.closest<HTMLElement>('[data-graph-chunk]');
      if (!quote || !node || node.dataset.sourceId !== activeAnchor.sourceId || !node.contains(range?.focusNode ?? null)) return setSelection(undefined);
      const chunkId = Number(node.dataset.graphChunk);
      if (source?.chunks.some(row => row.id === chunkId && row.content.includes(quote))) setSelection({ chunkId, quote });
    };
    document.addEventListener('selectionchange', read);
    return () => document.removeEventListener('selectionchange', read);
  }, [source, activeAnchor.sourceId]);
  const [previewChoice, setPreviewChoice] = useState<{ anchor: SourceAnchor; pdf: boolean }>();
  const backButton = useRef<HTMLButtonElement>(null);
  const activeChunkRef = useRef<HTMLElement>(null);
  const saved = Object.keys(activeAnchor).length === 1 ? source?.reading_position : undefined;
  const resumeChunk = saved && source?.chunks.find(row => row.id === saved.chunkId || (saved.pageNumber && row.page_number === saved.pageNumber));
  const activeChunk = resumeChunk || source && (activeAnchor.chunkLine
    ? source.chunks.find(chunk => chunk.id === activeAnchor.chunkId)
    : findAnchoredChunk(source.chunks, activeAnchor));
  const citations = useContext(WorkbenchCitationContext);
  const byChunk = useMemo(() => {
    const result = new Map<number, GraphPassage[]>();
    if (!source) return result;
    for (const passage of citations?.passages ?? []) {
      if (passage.sourceId !== activeAnchor.sourceId) continue;
      const id = passage.chunkId ?? findAnchoredChunk(source.chunks, passage)?.id;
      if (id == null) continue;
      const group = result.get(id) ?? [];
      group.push(passage);
      result.set(id, group);
    }
    return result;
  }, [citations?.passages, source, activeAnchor.sourceId]);
  const references = source?.chunks.flatMap(chunk => byChunk.get(chunk.id)?.filter(p => p.blockId === activeAnchor.blockId) ?? []) ?? [];
  const current = references.findIndex(p => p.chunkId === activeAnchor.chunkId && p.quote === activeAnchor.quote);
  function blockLink(passages: GraphPassage[]) {
    if (!summary || !onLocateSource || !passages.length) return null;
    const targets = [...new Map(passages.map(p => [p.blockId, p])).values()];
    const label = t('定位知识块：{0}', { 0: targets.map(p => p.blockTitle).join(' / ') });
    const trigger = <button type="button" className="um-agent-icon-button" title={label} aria-label={label}
      onClick={targets.length === 1 ? () => onLocateSource(summary, targets[0]) : undefined}><Graph size={16} /></button>;
    return targets.length === 1 ? trigger : <DropdownMenu>
      <DropdownMenuTrigger asChild>{trigger}</DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="um-native-menu">
        {targets.map(p => <DropdownMenuItem key={p.blockId} onSelect={() => onLocateSource(summary, p)}>{p.blockTitle}</DropdownMenuItem>)}
      </DropdownMenuContent>
    </DropdownMenu>;
  }
  const entry = source ?? summary;
  const pdfPath = entry?.source_type === 'pdf' ? entry.file_preview_url : null;
  const preview = !mobile && !!pdfPath && (previewChoice?.anchor === activeAnchor ? previewChoice.pdf
    : activeAnchor.pageNumber != null && (activeAnchor.chunkId == null || !activeChunk));
  useEffect(() => { backButton.current?.focus({ preventScroll: true }); }, []);
  useEffect(() => {
    const target = activeChunkRef.current;
    if (!preview && target) (target.querySelector('mark') ?? target).scrollIntoView({
      behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth',
      block: 'center',
    });
  }, [activeAnchor, activeChunk, preview, textMode]);

  const seconds = activeAnchor.startSeconds ?? activeChunk?.start_seconds ?? null;
  const topPlayback = source && sourcePlaybackHref(source, seconds, conversationId);
  const title = entry?.title ?? t('资料原文');
  const page = activeChunk?.page_number ?? activeAnchor.pageNumber ?? saved?.pageNumber ?? 1;
  const readingTimer = useRef<number | undefined>(undefined);
  useEffect(() => () => window.clearTimeout(readingTimer.current), []);
  const onRead = (event: React.UIEvent<HTMLDivElement>) => {
    const pane = event.currentTarget;
    window.clearTimeout(readingTimer.current);
    readingTimer.current = window.setTimeout(() => {
      if (!source || !pane.clientHeight || document.hidden) return;
      const top = pane.getBoundingClientRect().top + 16;
      const row = Array.from(pane.querySelectorAll<HTMLElement>('[data-page], [data-graph-chunk]'))
        .find(node => node.getBoundingClientRect().bottom > top);
      if (!row) return;
      const position = row.dataset.page ? { pageNumber: Number(row.dataset.page) } : { chunkId: Number(row.dataset.graphChunk) };
      void rememberReading(projectId, source, position).catch(() => {});
    }, 600);
  };

  const header = !mobile && <>
    <header className="um-wb-pane-header um-wb-reader-back">
      <button ref={backButton} type="button" className="um-agent-button" onClick={onBack}><ArrowLeft size={16} />{t('返回资料列表')}</button>
      {onLocateSource && summary?.status === 'ready' && <button type="button" className="um-agent-button"
        onClick={() => onLocateSource(summary)}><Graph size={16} />{t('查看关联知识块')}</button>}
      {entry && <span className="um-wb-file-type">{sourceTypeLabel(entry)}</span>}
    </header>
    <div className="um-wb-reader-heading">
      <div className="flex items-center justify-between gap-2">
        <h2>{title}</h2>
        {!preview && current >= 0 && references.length > 1 && <div className="flex shrink-0 items-center text-xs tabular-nums text-muted-foreground">
          <button type="button" className="um-agent-icon-button" aria-label={t('上一处原文')} title={t('上一处原文')}
            disabled={current === 0} onClick={() => citations?.onSelect(references[current - 1])}><CaretLeft size={15} /></button>
          <span>{current + 1} / {references.length}</span>
          <button type="button" className="um-agent-icon-button" aria-label={t('下一处原文')} title={t('下一处原文')}
            disabled={current === references.length - 1} onClick={() => citations?.onSelect(references[current + 1])}><CaretRight size={15} /></button>
        </div>}
      </div>
      {pdfPath && <div className="um-wb-segments" role="group" aria-label={t('PDF 阅读方式')}>
        <button type="button" aria-pressed={!preview} onClick={() => setPreviewChoice({ anchor: activeAnchor, pdf: false })}>{t('文本定位视图')}</button>
        <button type="button" aria-pressed={preview} onClick={() => setPreviewChoice({ anchor: activeAnchor, pdf: true })}>{t('原文件预览')}</button>
      </div>}
      {topPlayback && <WorkbenchPlaybackLink href={topPlayback}>
        {seconds === null ? t('去伴学观看') : t('去伴学观看 ({0})', { 0: formatTimestamp(seconds) })}
      </WorkbenchPlaybackLink>}
    </div>
  </>;
  const questions = citations?.passageQuestions?.filter(row => row.passage.sourceId === entry?.id && row.passage.updated === entry?.updated_at) ?? [];
  const others = source?.questions?.filter(row => row.conversation_id !== conversationId) ?? [];
  const history = (questions.length + others.length > 0) && <details className="max-h-36 overflow-auto px-3 py-1 text-sm">
    <summary>{t('原文提问')} · {questions.length + others.length}</summary>
    {questions.map(row => <button className="block w-full truncate py-1 text-left" key={row.id} onClick={() => citations?.revisit?.(row.id)}>
      {row.passage.quote || t('第 {0} 页', { 0: row.passage.pageNumber })} · {row.text}</button>)}
    {others.map(row => <Link className="block truncate py-1" key={row.id}
      to={'/xiaoyu?project=' + projectId + '&conversation=' + row.conversation_id + '&message=' + row.id} onClick={onBack}>
      {row.passage.quote || t('第 {0} 页', { 0: row.passage.pageNumber })} · {row.text}</Link>)}
  </details>;
  const term = find.trim().toLowerCase();
  const results = term ? source?.chunks.filter(chunk => chunk.content.toLowerCase().includes(term)) : [];
  const reader = <>
    {header}
    {!mobile && history}
    {!!source?.chunks.length && !preview && !pages && <div className="mx-3 max-h-40 overflow-auto text-sm">
      <input type="search" aria-label={t('查找原文')} placeholder={t('查找原文')} className="w-full rounded-md bg-muted px-2 py-1.5"
        value={find} onChange={event => setFind(event.currentTarget.value)} />
      {term && !results?.length && <p>{t('暂无匹配内容')}</p>}
      {results?.map(chunk => {
        const at = chunk.content.toLowerCase().indexOf(term);
        return <button className="block w-full truncate py-1 text-left" key={chunk.id} onClick={() =>
          citations?.onSelect({ sourceId: source.id, chunkId: chunk.id, quote: chunk.content.slice(at, at + term.length) })}>
          {chunk.locator_label} · {chunk.content.slice(Math.max(0, at - 18), at + term.length + 48)}</button>;
      })}
    </div>}
    {!mobile && pdfPath && !!source?.unit_count && <button className="um-agent-button" onClick={() => setPages(!pages)}>
      {pages ? t('退出原页框选') : t('原页框选')}</button>}
    {selection && source && citations?.ask && <button className="um-agent-button" onMouseDown={event => event.preventDefault()}
      onClick={() => citations.ask?.({ sourceId: source.id, updated: source.updated_at, ...selection })}>{t('选段提问')}</button>}
    <div className="um-wb-reader-content" onScroll={onRead}>
      {detail.isPending && <p className="um-wb-muted" role="status"><Spinner size={16} className="um-wb-spin" />{t('正在读取资料…')}</p>}
      {detail.isError && <button className="um-agent-button" onClick={() => void detail.refetch()}>{t('资料读取失败，重试')}</button>}
      {pages && pdfPath && source ? <PageImages onScroll={onRead} path={pdfPath} count={source.unit_count} page={page} />
        : preview && pdfPath && source
        ? <PdfPreview path={pdfPath} page={page} title={source.title} />
        : source && <>
          {source.source_type === 'image' && source.file_preview_url &&
            <ImagePreview path={source.file_preview_url} title={source.title} />}
          {sourceIsProcessing(source) && <p className="um-wb-muted" role="status"><Spinner size={16} className="um-wb-spin" />{t('正在解析资料…')}</p>}
          {source.status === 'failed' && <p className="um-wb-error">{source.error_message}</p>}
          {source.status === 'ready' && source.chunks.length === 0 && <p className="um-wb-muted">{t('这份资料暂无可读文本。')}</p>}
          {activeAnchor.chunkLine && !activeChunk && <p role="status">{t('原文已更新，引用行号可能已变化。')}</p>}
          {source.chunks.map(chunk => {
            const selected = chunk.id === activeChunk?.id;
            const stamp = chunk.start_seconds;
            const segmentPlayback = stamp !== null && sourcePlaybackHref(source, stamp, conversationId);
            const notesStart = chunk.anchor_type === 'slide' ? chunk.content.search(/(?:^|\n)\[讲者备注\] /) : -1;
            const content = notesStart < 0 ? chunk.content : chunk.content.slice(0, notesStart);
            const notes = notesStart < 0 ? '' : chunk.content.slice(notesStart).replace(/^\s*\[讲者备注\] /, '');
            const span = selected && activeAnchor.span;
            const quote = span ? Array.from(chunk.content).slice(span[0], span[0] + span[1]).join('') : selected ? activeAnchor.quote : undefined;
            const citedLine = selected ? activeAnchor.chunkLine : undefined;
            const lines = citedLine ? content.split('\n') : [];
            return <article key={chunk.id} className="um-wb-chunk" data-graph-chunk={chunk.id} data-source-id={activeAnchor.sourceId}
              data-highlight={selected || undefined} ref={selected && !citedLine ? activeChunkRef : undefined}>
              <div className="um-wb-chunk-label">
                <span>{citedLine && activeAnchor.line
                  ? [chunk.page_number && `P.${chunk.page_number}`, t('第 {0} 行', { 0: activeAnchor.line })].filter(Boolean).join(' · ')
                  : stamp === null ? chunk.locator_label : `[${formatTimestamp(stamp)}]`}</span>
                {blockLink(byChunk.get(chunk.id) ?? [])}
                {segmentPlayback && stamp !== null && <WorkbenchPlaybackLink href={segmentPlayback}>{t('去伴学观看 ({0})', { 0: formatTimestamp(stamp) })}</WorkbenchPlaybackLink>}
              </div>
              {chunk.heading && chunk.heading !== chunk.locator_label && <h3>{chunk.heading}</h3>}
              {content && <p>{citedLine ? <>
                {lines.slice(0, citedLine - 1).join('\n')}{citedLine > 1 && '\n'}
                <mark ref={activeChunkRef} data-cited-line={activeAnchor.line}>{lines[citedLine - 1]}</mark>
                {citedLine < lines.length && '\n'}{lines.slice(citedLine).join('\n')}
              </> : excerpt(content, quote)}</p>}
              {notes && <aside className="um-wb-slide-notes"><strong>{t('讲者备注')}</strong><p>{excerpt(notes, quote)}</p></aside>}
            </article>;
          })}
        </>}
    </div>
  </>;
  if (!mobile) return reader;

  return <Dialog.Root open onOpenChange={open => { if (!open) onBack(); }}>
    <Dialog.Portal>
      <Dialog.Content className="um-source-reader" aria-describedby={undefined}>
        <MobileDismissHandle edge onDismiss={onBack} />
        <header>
          <button type="button" aria-label={t('返回资料列表')} onClick={onBack}><ArrowLeft size={21} /></button>
          <Dialog.Title>{title}</Dialog.Title>
        </header>
        {history}
        {topPlayback && <WorkbenchPlaybackLink href={topPlayback}>{t('去伴学观看')}</WorkbenchPlaybackLink>}
        {pdfPath && !!source?.chunks.length && <button className="um-agent-button" onClick={() => setTextMode(!textMode)}>
          {textMode ? t('查看原页') : t('文本定位视图')}</button>}
        {pdfPath && entry && entry.unit_count > 0 && !textMode
          ? <PageImages onScroll={onRead} path={pdfPath} count={entry.unit_count} page={page} />
          : entry?.source_type === 'image' && entry.file_preview_url
            ? <div className="um-wb-reader-content"><ImagePreview path={entry.file_preview_url} title={title} /></div>
            : reader}
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>;
}
