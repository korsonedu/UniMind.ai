import { useState } from 'react';
import { MarkdownContent } from '@/components/MarkdownContent';
import { getLocale, t } from '@/i18n';
import { notebookPath, type Note, type Notebook } from '@/lib/notes';

const archiveKinds = ['防坑口诀', '顿悟比喻', '视频救场'] as const;
const visibleKinds = [...archiveKinds, '认知卡片'];
const pageSize = 16;
export type ArchiveKindFilter = '' | typeof archiveKinds[number];

interface AutoCaptureArchiveProps {
  notes: Note[];
  kind: ArchiveKindFilter;
  onKindChange: (kind: ArchiveKindFilter) => void;
  onOpen: (id: number) => void;
  notebooks?: Notebook[];
  loading?: boolean;
  unavailable?: boolean;
  filtered?: boolean;
  compact?: boolean;
  disabled?: boolean;
}

export default function AutoCaptureArchive({
  notes, kind, onKindChange, onOpen, notebooks, loading, unavailable, filtered, compact, disabled,
}: AutoCaptureArchiveProps) {
  const [limit, setLimit] = useState(pageSize);
  const selectKind = (value: ArchiveKindFilter) => {
    setLimit(pageSize);
    onKindChange(value);
  };

  return <section className="notes-archive-view" aria-label={t('自动防坑档案')} aria-busy={loading || undefined} data-compact={compact || undefined}>
    <div className="notes-archive-filters" role="group" aria-label={t('按档案类型筛选')}>
      {(['', ...archiveKinds] as const).map(value => (
        <button key={value} type="button" aria-pressed={kind === value} onClick={() => selectKind(value)}>{t(value || '全部')}</button>
      ))}
    </div>
    {loading ? <p className="notes-empty" role="status">{t('加载中…')}</p> : !unavailable && <>
      {notes.length ? <div className="notes-archive-grid">
        {notes.slice(0, limit).map(note => {
          const label = visibleKinds.find(value => note.tags.includes(value));
          return <article key={note.id} className="notes-archive-card" data-kind={label}>
            {label && <span className="notes-archive-card-type">{t(label)}</span>}
            <h3><button type="button" className="notes-archive-card-open" disabled={disabled} onClick={() => onOpen(note.id)}>{note.title || t('未命名笔记')}</button></h3>
            <MarkdownContent className="notes-archive-card-content" content={note.content || t('还没有正文')} />
            <div className="notes-archive-card-meta">
              <time dateTime={note.updated_at}>{new Date(note.updated_at).toLocaleDateString(getLocale())}</time>
              {notebooks && note.notebook !== null && <span>{notebookPath(note.notebook, notebooks)}</span>}
            </div>
          </article>;
        })}
      </div> : <p className="notes-empty">{t(kind || filtered ? '暂无匹配的自动沉淀记录。' : '暂无自动沉淀记录。')}</p>}
      {notes.length > limit && <button type="button" className="notes-archive-more" onClick={() => setLimit(value => value + pageSize)}>{t('加载更多')}</button>}
    </>}
  </section>;
}
