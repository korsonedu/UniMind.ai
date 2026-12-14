import { useEffect, useRef, type ReactNode } from 'react';
import { CaretRight, File, Folder } from '@phosphor-icons/react';
import type { ProjectFolderEntry } from '@/lib/desktop';

export function ProjectTreeFolder({ title, children, initiallyOpen = true, locate, reflowKey }: {
  title: string; children: ReactNode; initiallyOpen?: boolean; locate?: string; reflowKey?: string;
}) {
  const details = useRef<HTMLDetailsElement>(null);
  useEffect(() => { if (locate && details.current) details.current.open = true; }, [locate]);
  return <li className="um-wb-file-folder">
    <details open={initiallyOpen} ref={details}>
      <summary data-reflow-row={reflowKey}><CaretRight size={12} aria-hidden /><Folder size={16} aria-hidden /><span title={title}>{title}</span></summary>
      <ul>{children}</ul>
    </details>
  </li>;
}

export function ProjectFileTree({ name, entries, renderFile, locate }: {
  name: string;
  entries: ProjectFolderEntry[];
  renderFile: (entry: ProjectFolderEntry, title: string) => ReactNode;
  locate?: string;
}) {
  const byParent = new Map<string, ProjectFolderEntry[]>();
  for (const entry of entries) {
    const parent = entry.path.slice(0, Math.max(0, entry.path.lastIndexOf('/')));
    const children = byParent.get(parent) ?? [];
    children.push(entry);
    byParent.set(parent, children);
  }
  const nodes = (parent: string): (ReactNode[] | undefined) => byParent.get(parent)?.sort((a, b) =>
    a.kind.localeCompare(b.kind) || a.path.localeCompare(b.path, undefined, { numeric: true })
  ).map(entry => {
    const title = entry.path.split('/').at(-1)!;
    return entry.kind === 'directory'
      ? <ProjectTreeFolder key={entry.path} title={title} initiallyOpen={false}
        locate={locate?.startsWith(entry.path + '/') ? locate : undefined}>{nodes(entry.path)}</ProjectTreeFolder>
      : renderFile(entry, title);
  });
  return <ProjectTreeFolder title={name} locate={locate}>{nodes('')}</ProjectTreeFolder>;
}

export function ProjectTreeFileLabel({ title }: { title: string }) {
  return <><File size={15} aria-hidden /><span>{title}</span></>;
}
