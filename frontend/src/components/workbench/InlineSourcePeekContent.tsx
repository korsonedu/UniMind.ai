import { useCallback, useId, useState, type SyntheticEvent } from 'react';
import { ClipboardText } from '@phosphor-icons/react';
import { toast } from 'sonner';
import { t } from '@/i18n';
import { useWorkbenchSourceDetail } from '@/lib/workbenchApi';
import type { ProjectSourceChunk, ProjectSourceSummary, SourceAnchor } from '@/types/workbench';
import { WorkbenchPlaybackLink } from './WorkbenchPlaybackLink';
import { useWorkbenchBlob } from './useWorkbenchBlob';
import { findAnchoredChunk, formatTimestamp, playbackHref, sourcePlaybackHref } from './workbenchSourcePresentation';

export interface InlineSourcePeekContentProps {
  projectId?: number;
  anchor: SourceAnchor;
  summary?: ProjectSourceSummary;
  sourceTitle?: string;
  locatorLabel?: string;
  excerpt?: string;
  companionUrl?: string | null;
  conversationId?: string;
  onExpand?: (anchor: SourceAnchor) => void;
  titleId: string;
}

function citedRange(text: string, quote?: string, chunkLine?: number) {
  if (chunkLine) {
    const lines = text.split('\n');
    const line = lines[chunkLine - 1];
    if (line) {
      const start = lines.slice(0, chunkLine - 1).reduce((offset, previous) => offset + previous.length + 1, 0);
      return { start, text: line };
    }
  }

  const trimmed = quote?.trim();
  if (!trimmed) return;
  const start = text.indexOf(trimmed);
  if (start >= 0) return { start, text: trimmed };

  // Saved alignments collapse whitespace and may end with a truncation marker.
  const searchable = trimmed.replace(/…$/, '').trimEnd();
  if (!searchable) return;
  const pattern = searchable.split(/\s+/)
    .map(word => word.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('\\s+');
  const match = new RegExp(pattern).exec(text);
  if (match) return { start: match.index, text: match[0] };
}

function timedCitationRange(chunk: ProjectSourceChunk, { startSeconds, quote }: SourceAnchor) {
  const segments = chunk.metadata.segments;
  if (startSeconds == null || !quote || !Array.isArray(segments)) return;

  let offset = 0;
  for (const segment of segments) {
    if (typeof segment?.text !== 'string') continue;
    // Match ingest's CJK spacing and search in subtitle order for repeated lines.
    const text = segment.text.replace(/(?<=[\u3400-\u9fff。！？；，、]) (?=[\u3400-\u9fff。！？；，、])/g, '');
    const start = chunk.content.indexOf(text, offset);
    if (start < 0) continue;
    if (segment.start_time === startSeconds) {
      const range = citedRange(text, quote);
      return range && { start: start + range.start, text: range.text };
    }
    offset = start + text.length;
  }
}

function AdjacentChunk({ label, text }: { label: string; text: string }) {
  const [open, setOpen] = useState(false);
  const id = useId();
  return <div className="um-inline-source-peek-adjacent">
    <button type="button" aria-expanded={open} aria-controls={open ? id : undefined}
      onClick={() => setOpen(value => !value)}>{label}</button>
    {open && <p id={id} className="um-inline-source-peek-excerpt">{text}</p>}
  </div>;
}

function SourceFilePreview({ path, title, page }: { path: string; title: string; page?: number }) {
  const { url, retry } = useWorkbenchBlob(path);
  return <div className="um-inline-source-peek-preview">
    {url === null
      ? <button type="button" onClick={retry}>{t('原文件加载失败，重试')}</button>
      : !url
        ? <p role="status">{page != null ? t('正在打开 PDF…') : t('正在打开图片…')}</p>
        : page != null
          ? <iframe src={`${url}#page=${page}&view=Fit&toolbar=0&navpanes=0`} title={title} tabIndex={-1} />
          : <img src={url} alt={title} />}
  </div>;
}

function SourceMediaPreview({ path, title, seconds, audio }: { path: string; title: string; seconds: number; audio: boolean }) {
  const { url, retry } = useWorkbenchBlob(path);
  const [failed, setFailed] = useState(false);
  const stopOnUnmount = useCallback((media: HTMLMediaElement | null) => {
    if (media) return () => media.pause();
  }, []);
  if (url === null) return <button type="button" onClick={retry}>{t('原文件加载失败，重试')}</button>;
  if (!url) return <p role="status">{t('正在打开音视频…')}</p>;

  const mediaProps = {
    ref: stopOnUnmount,
    src: url,
    controls: true,
    'aria-label': title,
    onLoadedMetadata: ({ currentTarget }: SyntheticEvent<HTMLMediaElement>) => {
      currentTarget.currentTime = seconds;
      void currentTarget.play().catch(error => {
        // The native controls can start playback when the browser requires a new user gesture.
        if (error?.name !== 'NotAllowedError') setFailed(true);
      });
    },
    onError: () => setFailed(true),
  };
  return <div className="um-inline-source-peek-preview">
    {audio ? <audio {...mediaProps} /> : <video {...mediaProps} playsInline />}
    {failed && <p role="status">{t('无法播放该片段。')}</p>}
  </div>;
}

export function InlineSourcePeekContent({
  projectId, anchor, summary, sourceTitle, locatorLabel, excerpt, companionUrl, conversationId, onExpand, titleId,
}: InlineSourcePeekContentProps) {
  const detailProjectId = anchor.sourceId ? projectId : undefined;
  const detail = useWorkbenchSourceDetail(detailProjectId, anchor.sourceId, summary);
  const source = detail.data;
  const entry = source ?? summary;
  const [showPage, setShowPage] = useState(false);
  const [showMedia, setShowMedia] = useState(false);
  const matched = source && findAnchoredChunk(source.chunks, anchor);
  const chunk = anchor.chunkLine && anchor.chunkId != null && matched?.id !== anchor.chunkId ? undefined : matched;
  const index = chunk && source ? source.chunks.indexOf(chunk) : -1;
  const previous = index > 0 ? source?.chunks[index - 1] : undefined;
  const next = index >= 0 ? source?.chunks[index + 1] : undefined;
  const title = entry?.title || sourceTitle || t('资料原文');
  const page = anchor.pageNumber ?? chunk?.page_number;
  const seconds = anchor.startSeconds ?? chunk?.start_seconds ?? null;
  const timestamp = seconds === null ? null : formatTimestamp(seconds);
  const locator = timestamp !== null ? `[${timestamp}]` : [...new Set([
    page != null && `P.${page}`,
    anchor.line && t('第 {0} 行', { 0: anchor.line }),
    chunk?.heading || locatorLabel || chunk?.locator_label,
  ].filter(Boolean))].join(' · ');
  const href = seconds === null ? null : (entry && sourcePlaybackHref(entry, seconds, conversationId))
    || playbackHref(companionUrl ?? null, seconds, conversationId);
  const pdfPath = entry?.source_type === 'pdf' && page != null ? entry.file_preview_url : null;
  const imagePath = entry?.source_type === 'image' ? entry.file_preview_url : null;
  const mediaPath = !href && entry?.source_type === 'uploaded_media' ? entry.file_preview_url : null;
  const playLabel = timestamp !== null ? t('定位播放该片段 ({0})', { 0: timestamp }) : null;
  const savedText = excerpt || anchor.quote || '';
  const liveText = chunk?.content;
  const liveCitation = chunk && (timedCitationRange(chunk, anchor)
    ?? citedRange(chunk.content, anchor.quote, anchor.chunkLine));
  // Alignment excerpts can omit Markdown markup, and timed citations can come from subtitle metadata.
  const savedCitation = !liveCitation && (!liveText || excerpt || timestamp !== null)
    ? citedRange(savedText, anchor.quote)
    : undefined;
  const text = savedCitation || !liveText ? savedText : liveText;
  const cited = liveCitation ?? savedCitation;

  const copy = async () => {
    const attribution = [`《${title}》`, locator].filter(Boolean).join(' · ');
    const quoted = (cited?.text ?? text).trim().split(/\r?\n/).map(line => `> ${line}`).join('\n');
    try {
      await navigator.clipboard.writeText(`${quoted}\n>\n> — ${attribution}`);
      toast.success(t('已复制'));
    } catch {
      toast.error(t('复制失败，请手动选中复制。'));
    }
  };

  return <>
    <header className="um-inline-source-peek-header">
      <h2 id={titleId} className="um-inline-source-peek-title">《{title}》</h2>
      {locator && <span className={timestamp === null ? 'um-inline-source-peek-locator' : 'um-inline-source-peek-timestamp'}>{locator}</span>}
      {pdfPath && <button type="button" aria-pressed={showPage} onClick={() => setShowPage(value => !value)}>{t('原页预览')}</button>}
    </header>
    <div className="um-inline-source-peek-body">
      {href && <WorkbenchPlaybackLink href={href}>{playLabel}</WorkbenchPlaybackLink>}
      {mediaPath && seconds !== null && (showMedia
        ? <SourceMediaPreview path={mediaPath} title={title} seconds={seconds} audio={entry?.mime_type.startsWith('audio/') === true} />
        : <button type="button" className="um-wb-play" onClick={() => setShowMedia(true)}>
          <span aria-hidden="true">▶</span>{playLabel}
        </button>)}
      {imagePath && <SourceFilePreview path={imagePath} title={title} />}
      {showPage && pdfPath && page != null ? <SourceFilePreview path={pdfPath} page={page} title={title} /> : <>
        {previous?.content && <AdjacentChunk label={t('查看上一段')} text={previous.content} />}
        {text && <blockquote className="um-inline-source-peek-excerpt">{cited ? <>
          {text.slice(0, cited.start)}<mark>{cited.text}</mark>{text.slice(cited.start + cited.text.length)}
        </> : text}</blockquote>}
        {next?.content && <AdjacentChunk label={t('查看下一段')} text={next.content} />}
        {!text && !imagePath && (detailProjectId !== undefined && detail.isPending
          ? <p role="status">{t('正在读取资料切片…')}</p>
          : detail.isError
            ? <button type="button" onClick={() => void detail.refetch()}>{t('资料读取失败，重试')}</button>
            : <p>{t('未找到这段原文。')}</p>)}
      </>}
    </div>
    <footer className="um-inline-source-peek-actions">
      <button type="button" disabled={!text} onClick={() => void copy()}>
        <ClipboardText size={15} aria-hidden="true" />{t('复制引用片段')}
      </button>
      {onExpand && <button type="button" className="um-inline-source-peek-expand" onClick={() => onExpand(chunk ? {
        ...anchor, chunkId: chunk.id, chunkIndex: chunk.chunk_index,
        pageNumber: page, slideNumber: anchor.slideNumber ?? chunk.slide_number, startSeconds: seconds,
      } : anchor)}>{t('在完整资料源中展开 →')}</button>}
    </footer>
  </>;
}
