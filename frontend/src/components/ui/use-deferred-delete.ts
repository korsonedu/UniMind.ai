import { useEffect, useRef, useState } from 'react';

export const DELETE_UNDO_MS = 5000;
export type DeleteState = { id: string; label: string; scope: string | number; committing: boolean };

export function useDeferredDelete(scope: string | number) {
  const [state, setState] = useState<DeleteState>();
  const timer = useRef<number>(undefined);
  if (state && state.scope !== scope) setState(undefined);
  useEffect(() => () => {
    window.clearTimeout(timer.current);
    timer.current = undefined;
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
