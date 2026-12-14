import { useEffect, useRef, useState } from 'react';
import { t } from '@/i18n';
import { InlineUndoBar } from './inline-undo-bar';

export const DELETE_UNDO_MS = 5000;
type DeleteState = { id: string; label: string; scope: string | number; committing: boolean };

export function useDeferredDelete(scope: string | number) {
  const [state, setState] = useState<DeleteState>();
  const timer = useRef<number>(undefined);
  useEffect(() => {
    setState(current => current?.scope === scope ? current : undefined);
    return () => {
      window.clearTimeout(timer.current);
      timer.current = undefined;
    };
  }, [scope]);

  const pending = state?.scope === scope ? state : undefined;
  function schedule(id: string, label: string, commit: () => Promise<unknown>) {
    if (pending || timer.current !== undefined) return;
    const next = { id, label, scope, committing: false };
    setState(next);
    timer.current = window.setTimeout(async () => {
      timer.current = undefined;
      const committing = { ...next, committing: true };
      setState(current => current === next ? committing : current);
      try {
        await commit();
      } finally {
        setState(current => current === committing ? undefined : current);
      }
    }, DELETE_UNDO_MS);
  }
  function undo() {
    if (timer.current === undefined) return;
    window.clearTimeout(timer.current);
    timer.current = undefined;
    setState(undefined);
  }
  return { pending, schedule, undo };
}

export function DeferredDelete({ state, onUndo }: { state: DeleteState; onUndo: () => void }) {
  return state.committing
    ? <span className="um-wb-muted" role="status">{t('删除中…')}</span>
    : <InlineUndoBar message={t('可撤销删除「{0}」', { 0: state.label })} undoLabel={t('撤销')}
      durationMs={DELETE_UNDO_MS} onUndo={onUndo} />;
}
