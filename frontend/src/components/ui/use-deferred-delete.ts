import { toast } from 'sonner';
import { t } from '@/i18n';
import { currentAuthEpoch } from '@/store/useAuthStore';
import { activeWorkspace } from '@/lib/activeWorkspace';
import { getServerOrigin } from '@/lib/serverConfig';
import { useLayoutEffect, useRef, useState, type RefObject } from 'react';
import { useListReflow } from '@/hooks/useListReflow';

export const DELETE_UNDO_MS = 5000;
export type DeleteState = { id: string; label: string; scope: string | number; committing: boolean };

export function useDeferredDelete(scope: string | number, listRef?: RefObject<HTMLUListElement | null>, rows?: readonly string[]) {
  const [state, setState] = useState<DeleteState>();
  const timer = useRef<number>(undefined);
  if (state && state.scope !== scope) setState(undefined);
  const detach = useRef<() => void>(undefined);
  useLayoutEffect(() => () => {
    detach.current?.();
    detach.current = undefined;
    timer.current = undefined;
  }, [scope]);

  const pending = state?.scope === scope ? state : undefined;
  const capture = useListReflow(listRef, JSON.stringify([scope, pending?.id, rows]));
  function schedule(id: string, label: string, commit: () => Promise<unknown>) {
    if (pending || timer.current !== undefined) return;
    capture();
    const next = { id, label, scope, committing: false };
    setState(next);
    const epoch = currentAuthEpoch(), workspace = activeWorkspace(), origin = getServerOrigin();
    const sameIdentity = () => epoch === currentAuthEpoch() && workspace === activeWorkspace() && origin === getServerOrigin();
    const until = Date.now() + DELETE_UNDO_MS;
    let detached = false;
    let notice: string | number | undefined;
    const handle = window.setTimeout(async () => {
      if (notice !== undefined) toast.dismiss(notice);
      if (!detached) {
        timer.current = undefined;
        detach.current = undefined;
        capture();
      }
      if (!sameIdentity()) { if (!detached) setState(undefined); return; }
      const committing = { ...next, committing: true };
      setState(current => current === next ? committing : current);
      try {
        await commit();
      } finally {
        setState(current => current === committing ? undefined : current);
      }
    }, DELETE_UNDO_MS);
    timer.current = handle;
    detach.current = () => {
      detached = true;
      const remaining = until - Date.now();
      if (remaining > 0 && sameIdentity()) notice = toast(t('即将删除') + ' ' + label, {
        duration: remaining,
        action: { label: t('撤销'), onClick: () => window.clearTimeout(handle) },
      });
    };
  }
  function undo() {
    if (timer.current === undefined) return;
    capture();
    window.clearTimeout(timer.current);
    detach.current = undefined;
    timer.current = undefined;
    setState(undefined);
  }
  return { pending, schedule, undo };
}
