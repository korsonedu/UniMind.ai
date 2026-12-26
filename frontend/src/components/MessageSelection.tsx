import { useLayoutEffect, useRef, useState, type PointerEvent } from 'react';
import { createPortal } from 'react-dom';
import { Copy } from '@phosphor-icons/react';
import { t } from '@/i18n';

export function MessageSelection({ bubble, onClose, onCopy }: {
  bubble: HTMLElement; onClose: (value: false) => void; onCopy: (text: string) => void;
}) {
  const [ends, setEnds] = useState<DOMRect[]>([]);
  const offset = useRef({ x: 0, y: 0 });

  useLayoutEffect(() => {
    const body = bubble.querySelector('.prose');
    const selection = window.getSelection();
    if (!body || !selection) return;
    const walker = document.createTreeWalker(body, NodeFilter.SHOW_TEXT);
    const first = walker.nextNode();
    if (!first) return onClose(false);
    let last = first;
    while (walker.nextNode()) last = walker.currentNode;
    selection.setBaseAndExtent(first, 0, last, last.textContent!.length);
    const update = () => {
      if (selection.isCollapsed || !body.contains(selection.anchorNode) || !body.contains(selection.focusNode)) {
        onClose(false);
        return;
      }
      const rects = Array.from(selection.getRangeAt(0).getClientRects()).filter(r => r.width && r.height);
      const origin = bubble.getBoundingClientRect();
      if (rects.length) setEnds([rects[0], rects[rects.length - 1]].map(r =>
        new DOMRect(r.x - origin.x, r.y - origin.y, r.width, r.height)));
    };
    update();
    document.addEventListener('selectionchange', update);
    body.addEventListener('scroll', update, true);
    window.addEventListener('resize', update);
    return () => {
      document.removeEventListener('selectionchange', update);
      body.removeEventListener('scroll', update, true);
      window.removeEventListener('resize', update);
    };
  }, [bubble, onClose]);

  const drag = (event: PointerEvent, start: boolean) => {
    if (!event.currentTarget.hasPointerCapture(event.pointerId)) return;
    const x = event.clientX + offset.current.x;
    const y = event.clientY + offset.current.y;
    const caret = document.caretPositionFromPoint?.(x, y);
    const fallback = caret ? null : document.caretRangeFromPoint?.(x, y);
    const node = caret?.offsetNode ?? fallback?.startContainer;
    const index = caret?.offset ?? fallback?.startOffset;
    const selection = window.getSelection();
    if (!node || typeof index !== 'number' || !bubble.querySelector('.prose')?.contains(node) || !selection?.rangeCount) return;
    const range = selection.getRangeAt(0).cloneRange();
    if (start) range.setStart(node, index);
    else range.setEnd(node, index);
    if (!range.collapsed) selection.setBaseAndExtent(range.startContainer, range.startOffset, range.endContainer, range.endOffset);
  };

  return <>
    {createPortal(ends.map((rect, i) => {
      const x = i ? rect.right : rect.left;
      const y = rect.top + rect.height / 2;
      return <span key={i} aria-hidden className="um-selection-grip" data-edge={i ? 'end' : 'start'}
        style={{ left: x, top: i ? rect.bottom : rect.top }}
        onPointerDown={event => {
          event.preventDefault();
          const origin = bubble.getBoundingClientRect();
          offset.current = { x: origin.left + x - event.clientX, y: origin.top + y - event.clientY };
          event.currentTarget.setPointerCapture(event.pointerId);
          event.currentTarget.style.pointerEvents = 'none';
        }}
        onLostPointerCapture={event => { event.currentTarget.style.pointerEvents = ''; }}
        onPointerMove={event => drag(event, !i)} />;
    }), bubble)}
    <button type="button" className="um-motion-control flex min-h-11 items-center gap-1 self-center px-3 text-[13px] text-primary" onMouseDown={event => event.preventDefault()}
      onClick={() => onCopy(window.getSelection()?.toString() ?? '')}><Copy size={15} />{t('复制所选')}</button>
  </>;
}
