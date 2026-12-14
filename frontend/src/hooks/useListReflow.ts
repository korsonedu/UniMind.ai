import { useLayoutEffect, useRef, type RefObject } from 'react';
import { captureRectsByKey, playFlipFromSnapshot } from '@/lib/motion';

const rowKey = 'data-reflow-row';
const rowSelector = `[${rowKey}]`;

type ListSnapshot = { list: HTMLElement; bounds: DOMRect; rows: Map<string, DOMRect> };
export type ListReflowCarry = ListSnapshot & { removedRow: string };

export function useListReflow(listRef: RefObject<HTMLElement | null> | undefined, layoutKey: string,
  carryRef?: RefObject<ListReflowCarry | undefined>,
) {
  const previous = useRef<ListSnapshot>(undefined);

  function capture(removedRow?: string) {
    const list = listRef?.current;
    if (!list) return;
    const snapshot = { list, bounds: list.getBoundingClientRect(), rows: captureRectsByKey(list, rowSelector, rowKey) };
    previous.current = snapshot;
    if (removedRow && carryRef) carryRef.current = { ...snapshot, removedRow };
  }

  useLayoutEffect(() => {
    const list = listRef?.current;
    const local = previous.current;
    if (!list) {
      previous.current = undefined;
      return;
    }
    const bounds = list.getBoundingClientRect();
    const rows = captureRectsByKey(list, rowSelector, rowKey);
    previous.current = { list, bounds, rows };
    let before = local?.list === list ? local : undefined;
    const carried = carryRef?.current;
    if (carryRef && carried && carried.list !== list) {
      if (!rows.has(carried.removedRow)) before = carried;
      carryRef.current = undefined;
    }
    if (!before?.rows.size) return;

    // Account for scroll or the entire list moving between snapshots.
    const dx = bounds.left - before.bounds.left;
    const dy = bounds.top - before.bounds.top;
    const adjusted = new Map<string, DOMRect>();
    before.rows.forEach((rect, key) => {
      adjusted.set(key, new DOMRect(rect.x + dx, rect.y + dy, rect.width, rect.height));
    });
    playFlipFromSnapshot(list, rowSelector, rowKey, adjusted);
  }, [listRef, layoutKey, carryRef]);

  return capture;
}
