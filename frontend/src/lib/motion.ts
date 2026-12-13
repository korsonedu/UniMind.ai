export const MOTION_SPRING = 'cubic-bezier(0.22, 1, 0.36, 1)';
export const MOTION_BOUNCE = 'cubic-bezier(0.34, 1.35, 0.64, 1)';

/**
 * Dual-gated reduced-motion check matching index.css:
 * respects both OS `prefers-reduced-motion: reduce` and UniMind's
 * `html[data-reduce-motion='true']` preference.
 */
export function prefersReducedMotion(): boolean {
  if (typeof window === 'undefined' || typeof document === 'undefined') return true;
  if (document.documentElement.dataset.reduceMotion === 'true') return true;
  if (typeof window.matchMedia === 'function') {
    return window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  }
  return false;
}

/**
 * Capture element rects before a synchronous DOM mutation, then smoothly
 * animate deltas back to zero using the Web Animations API.
 * Gracefully degrades to no-op in reduced-motion or jsdom environments.
 */
export function flipElements(
  elements: Iterable<Element | null | undefined>,
  mutate: () => void,
  options?: {
    duration?: number;
    easing?: string;
    includeScale?: boolean;
  },
): void {
  const list = Array.from(elements).filter((el): el is Element => Boolean(el));
  if (prefersReducedMotion() || list.length === 0) {
    mutate();
    return;
  }

  const first = new Map<Element, DOMRect>();
  for (const el of list) {
    first.set(el, el.getBoundingClientRect());
  }

  mutate();

  const duration = options?.duration ?? 380;
  const easing = options?.easing ?? MOTION_SPRING;
  const includeScale = options?.includeScale ?? false;

  for (const el of list) {
    if (typeof (el as HTMLElement).animate !== 'function') continue;
    const f = first.get(el);
    const l = el.getBoundingClientRect();
    if (!f || (f.width === 0 && f.height === 0) || (l.width === 0 && l.height === 0)) continue;

    const dx = f.left - l.left;
    const dy = f.top - l.top;
    const sx = includeScale ? f.width / l.width : 1;
    const sy = includeScale ? f.height / l.height : 1;

    if (
      Math.abs(dx) < 0.5 &&
      Math.abs(dy) < 0.5 &&
      Math.abs(sx - 1) < 0.01 &&
      Math.abs(sy - 1) < 0.01
    ) {
      continue;
    }

    (el as HTMLElement).animate(
      [
        {
          transformOrigin: 'top left',
          transform: `translate(${dx}px, ${dy}px) scale(${sx}, ${sy})`,
        },
        {
          transformOrigin: 'top left',
          transform: 'translate(0, 0) scale(1, 1)',
        },
      ],
      { duration, easing, fill: 'none' },
    );
  }
}

/**
 * Capture a snapshot of element positions keyed by an identifier, useful when
 * React commits DOM updates asynchronously between render and useLayoutEffect.
 */
export function captureRectsByKey(
  container: Element | null,
  selector: string,
  keyAttr: string,
): Map<string, DOMRect> {
  const map = new Map<string, DOMRect>();
  if (!container || prefersReducedMotion()) return map;
  const nodes = container.querySelectorAll(selector);
  nodes.forEach((node) => {
    const key = node.getAttribute(keyAttr);
    if (key) map.set(key, node.getBoundingClientRect());
  });
  return map;
}

/**
 * Play FLIP animations against a previously captured rect snapshot.
 */
export function playFlipFromSnapshot(
  container: Element | null,
  selector: string,
  keyAttr: string,
  prevRects: Map<string, DOMRect>,
  options?: { duration?: number; easing?: string },
): void {
  if (!container || prevRects.size === 0 || prefersReducedMotion()) return;
  const duration = options?.duration ?? 380;
  const easing = options?.easing ?? MOTION_SPRING;

  container.querySelectorAll(selector).forEach((node) => {
    if (typeof (node as HTMLElement).animate !== 'function') return;
    const key = node.getAttribute(keyAttr);
    if (!key) return;
    const prev = prevRects.get(key);
    if (!prev) return;
    const next = node.getBoundingClientRect();
    const dx = prev.left - next.left;
    const dy = prev.top - next.top;
    if (Math.abs(dx) < 0.5 && Math.abs(dy) < 0.5) return;
    (node as HTMLElement).animate(
      [
        { transform: `translate(${dx}px, ${dy}px)` },
        { transform: 'translate(0, 0)' },
      ],
      { duration, easing, fill: 'none' },
    );
  });
}

/**
 * Launch a small completion dot along a quadratic Bezier arc from source to target
 * inside a positioned container (e.g., completed task -> segmented progress ring).
 */
export function launchDotArc(
  fromEl: Element | null,
  toEl: Element | null,
  container: HTMLElement | null,
  options?: { color?: string; duration?: number },
): void {
  if (!fromEl || !toEl || !container || prefersReducedMotion()) return;
  const cr = container.getBoundingClientRect();
  const fr = fromEl.getBoundingClientRect();
  const tr = toEl.getBoundingClientRect();
  if (fr.width === 0 || tr.width === 0) return;

  const startX = fr.left - cr.left + fr.width / 2;
  const startY = fr.top - cr.top + fr.height / 2;
  const endX = tr.left - cr.left + tr.width / 2;
  const endY = tr.top - cr.top + tr.height / 2;
  const midX = (startX + endX) / 2 - 20;
  const midY = Math.min(startY, endY) - 24;

  const dot = document.createElement('span');
  const color = options?.color ?? 'hsl(var(--unimind-green))';
  dot.setAttribute('aria-hidden', 'true');
  dot.style.cssText = [
    'position:absolute',
    'left:0',
    'top:0',
    'width:9px',
    'height:9px',
    'border-radius:9999px',
    `background:${color}`,
    'pointer-events:none',
    'z-index:40',
  ].join(';');

  container.appendChild(dot);

  if (typeof dot.animate !== 'function') {
    dot.remove();
    return;
  }

  const steps = 16;
  const frames: Keyframe[] = [];
  for (let i = 0; i <= steps; i++) {
    const t = i / steps;
    const x = (1 - t) * (1 - t) * startX + 2 * (1 - t) * t * midX + t * t * endX;
    const y = (1 - t) * (1 - t) * startY + 2 * (1 - t) * t * midY + t * t * endY;
    const scale = i < steps ? 1 - t * 0.25 : 0.35;
    frames.push({
      transform: `translate(${x - 4.5}px, ${y - 4.5}px) scale(${scale})`,
      opacity: i === steps ? 0 : 1,
    });
  }

  const anim = dot.animate(frames, {
    duration: options?.duration ?? 440,
    easing: 'cubic-bezier(0.25, 0.8, 0.25, 1)',
  });
  anim.onfinish = () => dot.remove();
  anim.oncancel = () => dot.remove();
}
