import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { openNoteFolder, scanNoteFiles, supportsNoteFiles, type ScanState, type SeenFiles } from '@/lib/noteFiles';
import type { Note } from '@/lib/notes';

export function useNoteFiles(userId: number | undefined, items: Note[], selected: Note | null, dirty: boolean, onChange: (value: Note) => void) {
  const [state, setState] = useState<ScanState>({});
  const [revision, setRevision] = useState(0);
  const enabled = !!userId && supportsNoteFiles();
  const rows = useRef(new Map<number, Note>());
  const changed = useRef(onChange);
  const trigger = useRef<() => void>(() => {});
  useLayoutEffect(() => {
    changed.current = onChange;
    const next = new Map(items.map(item => [item.id, item]));
    if (selected) {
      if (dirty) next.delete(selected.id);
      else next.set(selected.id, selected);
    }
    rows.current = next;
    if (!dirty) trigger.current();
  }, [items, selected, dirty, onChange]);
  useEffect(() => {
    if (!enabled) return;
    let active = true;
    let running = false;
    const seen: SeenFiles = new Map();
    let checked = false;
    const scan = async () => {
      if (!active || running || document.hidden || (checked && !rows.current.size)) return;
      running = true;
      try {
        const result = await scanNoteFiles(userId, [...rows.current.values()], {
          current: row => active && rows.current.get(row.id) === row,
          changed: note => changed.current(note),
          seen,
        });
        checked = true;
        if (active) setState(old => old.problem === result.problem ? old : result);
      } catch {
        if (active) setState({ problem: '本地笔记目录暂不可用。' });
      } finally { running = false; }
    };
    const resume = () => { seen.clear(); void scan(); };
    const moved = () => setRevision(n => n + 1);
    window.addEventListener('unimind:note-folder-changed', moved);
    trigger.current = scan;
    void scan();
    const timer = window.setInterval(scan, 4000);
    window.addEventListener('focus', resume);
    document.addEventListener('visibilitychange', resume);
    return () => {
      active = false;
      trigger.current = () => {};
      window.removeEventListener('unimind:note-folder-changed', moved);
      window.clearInterval(timer);
      window.removeEventListener('focus', resume);
      document.removeEventListener('visibilitychange', resume);
    };
  }, [enabled, userId, revision]);
  const open = async () => {
    if (!enabled) return;
    try { await openNoteFolder(userId); }
    catch { setState({ problem: '无法打开本地目录，请在文件管理器中查看。' }); }
  };
  return { enabled, open, ...state };
}
