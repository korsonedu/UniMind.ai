import type { ReactNode } from 'react';
import { BookOpen, FileText, Globe } from '@phosphor-icons/react';
import type { ProjectSourceSummary } from '@/types/workbench';

export type ProjectAttachment = Pick<ProjectSourceSummary, 'id' | 'title' | 'source_type'> & { source_url?: string };

export function sourceIcon(source: ProjectAttachment) {
  if (source.source_type === 'course') return BookOpen;
  return source.source_type === 'web_url' || source.source_type === 'external_video' ? Globe : FileText;
}

export function ProjectSourceChip({ source, muted, children }: {
  source: ProjectAttachment; muted?: boolean; children?: ReactNode;
}) {
  const Icon = sourceIcon(source);
  return <span className={`inline-flex max-w-full items-center gap-1 whitespace-nowrap rounded-md bg-[var(--um-color-selected)] px-2 py-1 text-xs ${muted ? 'text-[var(--um-color-text-muted)]' : 'text-[var(--um-color-accent)]'}`}
    title={source.source_url || source.title}>
    <Icon size={14} className="shrink-0" aria-hidden="true" />
    <span className="max-w-56 truncate">{source.title || source.source_url}</span>
    {children}
  </span>;
}
