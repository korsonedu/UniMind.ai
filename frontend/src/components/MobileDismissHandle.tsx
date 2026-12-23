import { useLayoutEffect, useRef, type PointerEvent } from 'react';
import { flushSync } from 'react-dom';
import { MOTION_SPRING, prefersReducedMotion } from '@/lib/motion';
import { usePhoneUi } from '@/lib/phoneUi';

const surfaceSelector = '.um-source-reader, [role="dialog"], #um-right-panel';

function revealLayer(surface: HTMLElement) {
  return surface.id === 'um-right-panel' ? surface.parentElement : surface.closest<HTMLElement>('#sidebar-panel-project-sources');
}

export function slideOut(handle: HTMLElement, onDismiss: () => void, edge = true, from = '') {
  const surface = handle.closest<HTMLElement>(surfaceSelector);
  if (!surface || prefersReducedMotion()) return onDismiss();
  const layer = revealLayer(surface);
  if (layer?.hasAttribute('data-revealed')) return;
  layer?.setAttribute('data-revealed', '');
  const to = edge ? 'calc(100% + 32px) 0' : '0 calc(100% + 32px)';
  const animation = surface.animate([{ translate: from || '0 0' }, { translate: to }],
    { duration: from ? 150 : 260, easing: MOTION_SPRING, fill: 'forwards' });
  animation.onfinish = () => {
    animation.cancel();
    layer?.removeAttribute('data-revealed');
    if (!handle.isConnected) return;
    // Commit the closed state without replaying the panel's default exit.
    surface.style.transition = 'none';
    surface.style.animation = 'none';
    flushSync(onDismiss);
    surface.getBoundingClientRect();
    surface.style.transition = '';
    surface.style.animation = '';
  };
}

export function MobileDismissHandle({ edge = false, onDismiss }: { edge?: boolean; onDismiss: () => void }) {
  const drag = useRef<{ id: number; start: number; surface: HTMLElement; layer: HTMLElement | null } | null>(null);
  const phone = usePhoneUi();
  useLayoutEffect(() => () => {
    if (drag.current) {
      drag.current.surface.style.translate = '';
      drag.current.layer?.style.removeProperty('--um-reveal');
    }
    drag.current = null;
  }, [phone]);
  if (!phone) return null;

  const position = (event: PointerEvent) => edge ? event.clientX : event.clientY;
  const translate = (distance: number) => edge ? `${distance}px 0` : `0 ${distance}px`;
  function track(event: PointerEvent<HTMLDivElement>) {
    const current = drag.current;
    if (!current || current.id !== event.pointerId) return;
    const { surface, start, layer } = current;
    const distance = Math.max(0, position(event) - start);
    const reduced = prefersReducedMotion();
    const size = edge ? surface.offsetWidth : surface.offsetHeight;
    if (event.type === 'pointermove') {
      if (!reduced) {
        surface.style.translate = translate(distance);
        layer?.style.setProperty('--um-reveal', String(Math.min(1, distance / size)));
      }
      return;
    }
    drag.current = null;
    layer?.style.removeProperty('--um-reveal');
    const close = event.type === 'pointerup' && distance >= Math.min(112, size * .3);
    const from = surface.style.translate;
    surface.style.translate = '';
    if (!from || reduced) {
      if (close) onDismiss();
      return;
    }
    if (close) slideOut(event.currentTarget, onDismiss, edge, from);
    else surface.animate([{ translate: from }, { translate: translate(0) }], { duration: 190, easing: MOTION_SPRING });
  }

  return <div aria-hidden="true" className={edge ? 'um-back-edge' : 'um-sheet-grip'}
    onPointerDown={event => {
      if (!event.isPrimary || event.button !== 0 || drag.current) return;
      const handle = event.currentTarget;
      const surface = handle.closest<HTMLElement>(surfaceSelector);
      if (!surface) return;
      handle.setPointerCapture(event.pointerId);
      drag.current = { id: event.pointerId, start: position(event), surface, layer: revealLayer(surface) };
    }}
    onPointerMove={track} onPointerUp={track} onPointerCancel={track} onLostPointerCapture={track} />;
}
