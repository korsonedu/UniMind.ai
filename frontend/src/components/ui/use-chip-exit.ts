import { useEffect, useState, type CSSProperties } from 'react';
import { prefersReducedMotion } from '@/lib/motion';

export function useChipExit<T extends { id: string | number }>(items: readonly T[], scope: string | number) {
  const [removal, setRemoval] = useState<{ item: T; index: number; width: number; scope: string | number }>();
  const exiting = removal?.scope === scope && !items.some(item => item.id === removal.item.id) ? removal : undefined;
  useEffect(() => {
    if (!exiting) return;
    const timer = window.setTimeout(() => setRemoval(current => current === exiting ? undefined : current), 190);
    return () => window.clearTimeout(timer);
  }, [exiting]);

  const rows = items.map(item => ({ item, leaving: false, style: undefined as CSSProperties | undefined }));
  if (exiting) rows.splice(exiting.index, 0, {
    item: exiting.item, leaving: true, style: { '--um-chip-width': `${exiting.width}px` } as CSSProperties,
  });

  function remove(item: T, trigger: HTMLElement, action: () => void | Promise<boolean>) {
    const chip = trigger.closest('[data-motion-chip]');
    if (!chip || prefersReducedMotion()) { void action(); return; }
    const next = { item, index: items.indexOf(item), width: chip.getBoundingClientRect().width, scope };
    setRemoval(next);
    void Promise.resolve(action()).then(success => {
      if (success === false) setRemoval(current => current === next ? undefined : current);
    });
  }
  return { rows, remove };
}
