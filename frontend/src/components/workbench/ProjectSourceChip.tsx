import type { ReactNode } from 'react';
import { BookOpen, FileText, Globe } from '@phosphor-icons/react';
import type { ProjectSourceSummary } from '@/types/workbench';

export type ProjectAttachment = Pick<ProjectSourceSummary, 'id' | 'title' | 'source_type'> & { source_url?: string };

export function ProjectSourceIcon({ type, size }: { type: ProjectAttachment['source_type']; size: number }) {
  const Icon = type === 'course' ? BookOpen : type === 'web_url' || type === 'external_video' ? Globe : FileText;
  return <Icon size={size} className="shrink-0" aria-hidden="true" />;
}

export function ProjectSourceChip({ source, muted, children }: {
  source: ProjectAttachment; muted?: boolean; children?: ReactNode;
}) {
  return <span className={`inline-flex max-w-full items-center gap-1 whitespace-nowrap rounded-md bg-[var(--um-color-selected)] px-2 py-1 text-xs ${muted ? 'text-[var(--um-color-text-muted)]' : 'text-[var(--um-color-accent)]'}`}
    title={source.source_url || source.title}>
    <ProjectSourceIcon type={source.source_type} size={14} />
    <span className="max-w-56 truncate">{source.title || source.source_url}</span>
    {children}
  </span>;
}
