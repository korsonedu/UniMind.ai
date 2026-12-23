import { flushSync } from 'react-dom';
import { MOTION_SPRING, prefersReducedMotion } from '@/lib/motion';

export const surfaceSelector = '.um-source-reader, [role="dialog"], #um-right-panel';

export function revealLayer(surface: HTMLElement) {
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
