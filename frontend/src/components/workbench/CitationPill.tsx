import { createContext, useContext, useId, useMemo, useRef, useState, type Dispatch, type ReactNode, type SetStateAction } from 'react';
import * as HoverCard from '@radix-ui/react-hover-card';
import { Play } from '@phosphor-icons/react';
import { Link } from 'react-router-dom';
import { t } from '@/i18n';
import { cn } from '@/lib/utils';
import { Dialog, DialogContent, DialogDescription, DialogTitle, DialogTrigger } from '@/components/ui/dialog';
import type { SourceAnchor, WorkbenchCitation } from '@/types/workbench';
import { InlineSourcePeekPopover } from './InlineSourcePeekPopover';
import { WorkbenchPlaybackLink } from './WorkbenchPlaybackLink';
import type { WorkbenchCitationContextValue } from './workbenchCitations';
import { formatTimestamp, playbackHref } from './workbenchSourcePresentation';

interface CitationHighlightContextValue {
  hoveredKey: string | null;
  setHoveredKey: Dispatch<SetStateAction<string | null>>;
}

const CitationHighlightContext = createContext<CitationHighlightContextValue | null>(null);

export function CitationHighlightProvider({
  hoveredKey,
  onHoverChange,
  children,
}: {
  hoveredKey: string | null;
  onHoverChange: Dispatch<SetStateAction<string | null>>;
  children: ReactNode;
}) {
  const value = useMemo(
    () => ({ hoveredKey, setHoveredKey: onHoverChange }),
    [hoveredKey, onHoverChange],
  );
  return (
    <CitationHighlightContext.Provider value={value}>
      {children}
    </CitationHighlightContext.Provider>
  );
}

export function CitationPill({ citation, conversationId, projectId, projectSources, onSelect }:
  WorkbenchCitationContextValue & { citation: WorkbenchCitation }) {
  const [peekOpen, setPeekOpen] = useState(false);
  const [hoverOpen, setHoverOpen] = useState(false);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const id = useId();
  const highlight = useContext(CitationHighlightContext);
  const isHighlighted = highlight?.hoveredKey === citation.cite_key;
  const pillClassName = cn(
    'um-wb-citation',
    highlight && 'um-wb-citation-animated transition-[box-shadow,background-color,border-color,transform] duration-150',
    isHighlighted && 'ring-2 ring-[hsl(var(--unimind-blue))] border-[hsl(var(--unimind-blue))] bg-[hsl(var(--unimind-blue)/0.14)] -translate-y-[1px]',
  );
  const highlightProps = highlight
    ? {
        'data-highlighted': isHighlighted ? 'true' : 'false',
        onMouseEnter: () => highlight.setHoveredKey(citation.cite_key),
        onMouseLeave: () => highlight.setHoveredKey(prev => (prev === citation.cite_key ? null : prev)),
        onFocus: () => highlight.setHoveredKey(citation.cite_key),
        onBlur: () => highlight.setHoveredKey(prev => (prev === citation.cite_key ? null : prev)),
      }
    : undefined;

  const seconds = citation.start_seconds;
  const locator = citation.line
    ? [citation.page_number && `P.${citation.page_number}`, t('第 {0} 行', { 0: citation.line })].filter(Boolean).join(' · ')
    : seconds === null ? citation.locator_label : formatTimestamp(seconds);
  const title = `${citation.source_title} · ${locator}`;
  const label = <>
    {seconds === null ? <span className="um-wb-citation-index">{citation.index}</span> : <Play size={11} weight="fill" aria-hidden />}
    <span className="um-wb-citation-title">{citation.source_title}</span>
    <span className="um-wb-citation-locator">{locator}</span>
  </>;
  const anchor: SourceAnchor = {
    sourceId: citation.source_id, chunkId: citation.chunk_id, chunkIndex: citation.chunk_index,
    pageNumber: citation.page_number, slideNumber: citation.slide_number, startSeconds: seconds, quote: citation.quote,
    ...(citation.line != null && { line: citation.line }),
    ...(citation.chunk_line != null && { chunkLine: citation.chunk_line }),
  };
  const sourceProjectId = projectId ?? projectSources?.[0]?.project_id;
  if (projectSources && citation.source_updated_at && !projectSources.some(row =>
    row.id === anchor.sourceId && row.status === 'ready' && Date.parse(row.updated_at) === Date.parse(citation.source_updated_at!))) {
    return <span className="text-xs text-muted-foreground">{title} · {t('原资料已变化或不可用')}</span>;
  }
  if (sourceProjectId != null && anchor.sourceId) {
    return <>
      <button type="button" className={pillClassName} ref={triggerRef} title={title}
        aria-haspopup="dialog" aria-expanded={peekOpen} aria-controls={peekOpen ? id : undefined}
        {...highlightProps}
        onClick={() => setPeekOpen(value => !value)}>{label}</button>
      {peekOpen && <InlineSourcePeekPopover id={id} triggerRef={triggerRef} projectId={sourceProjectId} anchor={anchor}
        summary={projectSources?.find(source => source.id === anchor.sourceId)} sourceTitle={citation.source_title}
        locatorLabel={citation.heading || citation.locator_label} companionUrl={citation.companion_url} conversationId={conversationId}
        onClose={() => setPeekOpen(false)} onExpand={onSelect} />}
    </>;
  }

  const href = playbackHref(citation.companion_url, seconds, conversationId);
  if (href && seconds !== null && /T\d+$/.test(citation.cite_key)) {
    return href.startsWith('/')
      ? <Link to={href} className={pillClassName} title={title} {...highlightProps}>{label}</Link>
      : <a href={href} className={pillClassName} title={title} target="_blank" rel="noopener noreferrer" {...highlightProps}>{label}</a>;
  }

  return <HoverCard.Root open={hoverOpen} onOpenChange={setHoverOpen} openDelay={160} closeDelay={220}>
    <HoverCard.Trigger asChild>
      <button type="button" className={pillClassName} aria-describedby={hoverOpen ? id : undefined} title={title}
        {...highlightProps}
        onClick={() => {
          setHoverOpen(false);
          onSelect(anchor);
        }}>{label}</button>
    </HoverCard.Trigger>
    <HoverCard.Portal>
      <HoverCard.Content id={id} className="um-native-agent um-wb-citation-popover" side="top" align="start" sideOffset={8} collisionPadding={12}>
        <strong>{citation.source_title}</strong>
        <span className="um-wb-muted">{locator}</span>
        {citation.quote && <blockquote>{citation.quote}</blockquote>}
        {href && seconds !== null && <WorkbenchPlaybackLink href={href}>
          {t('去伴学看画面 ({0})', { 0: formatTimestamp(seconds) })}
        </WorkbenchPlaybackLink>}
      </HoverCard.Content>
    </HoverCard.Portal>
  </HoverCard.Root>;
}

export type AssetCitation = { key: string; title: string; href: string } & (
  { kind: 'article' | 'note'; line: number } | { kind: 'video'; seconds: number }
  | { kind: 'web'; line: number; text: string }
);

export function AssetCitationLink({ citation }: { citation: AssetCitation }) {
  const locator = citation.kind === 'video' ? formatTimestamp(citation.seconds) : t('第 {0} 行', { 0: citation.line });
  const title = `${citation.title} · ${locator}`;
  const label = <><span className="um-wb-citation-title">{citation.title}</span><span className="um-wb-citation-locator">{locator}</span></>;
  if (citation.kind === 'web') {
    const text = encodeURIComponent(citation.text.trim()).replaceAll('-', '%2D');
    const href = citation.href.split('#', 1)[0] + '#:~:text=' + text;
    return <Dialog>
      <DialogTrigger asChild><button type="button" title={title} className="um-wb-citation">{label}</button></DialogTrigger>
      <DialogContent>
        <DialogTitle className="pr-8">{citation.title}</DialogTitle>
        <DialogDescription>{locator}</DialogDescription>
        <blockquote data-cited-line={citation.line} className="max-h-[50dvh] overflow-auto whitespace-pre-wrap rounded bg-primary/10 p-3 text-sm">{citation.text}</blockquote>
        <a href={href} target="_blank" rel="noopener noreferrer" className="text-sm text-primary underline">{t('打开原网页')}</a>
      </DialogContent>
    </Dialog>;
  }
  return <Link className="um-wb-citation" to={citation.href} title={title}>{label}</Link>;
}
