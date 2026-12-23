import * as React from 'react';
import { MOTION_SPRING, prefersReducedMotion } from '@/lib/motion';
import { cn } from '@/lib/utils';

export interface SegmentedOption<T extends string> {
  value: T;
  label: React.ReactNode;
  disabled?: boolean;
}

export interface SegmentedControlProps<T extends string> {
  options: readonly SegmentedOption<T>[];
  value: T;
  onChange: (value: T) => void;
  ariaLabel: string;
  /** Supports both role="group" (aria-pressed) and role="radiogroup" (role="radio") */
  roleMode?: 'group' | 'radiogroup';
  className?: string;
  buttonClassName?: string;
}

export function SegmentedControl<T extends string>({
  options,
  value,
  onChange,
  ariaLabel,
  roleMode = 'group',
  className,
  buttonClassName,
}: SegmentedControlProps<T>) {
  return (
    <div
      role={roleMode}
      aria-label={ariaLabel}
      className={cn('um-segmented', className)}
    >
      <SegmentedHighlight />
      {options.map((opt) => {
        const active = opt.value === value;
        const a11yProps =
          roleMode === 'radiogroup'
            ? { role: 'radio' as const, 'aria-checked': active }
            : { 'aria-pressed': active };
        return (
          <button
            key={opt.value}
            type="button"
            disabled={opt.disabled}
            data-active={active ? 'true' : 'false'}
            data-segment-selected={active || undefined}
            onClick={() => onChange(opt.value)}
            className={cn(
              'relative z-10 px-3 py-1.5 rounded-lg text-xs font-medium whitespace-nowrap transition-colors duration-150 cursor-pointer disabled:opacity-50',
              active
                ? 'text-foreground'
                : 'text-muted-foreground hover:text-foreground',
              buttonClassName,
            )}
            {...a11yProps}
          >
            {opt.label}
          </button>
        );
      })}
    </div>
  );
}

export function SegmentedHighlight({ vertical = false }: { vertical?: boolean }) {
  const ref = React.useRef<HTMLSpanElement>(null);
  const ready = React.useRef(false);
  React.useLayoutEffect(() => {
    const thumb = ref.current;
    const rail = thumb?.parentElement;
    if (!thumb || !rail) return;
    const sync = (animate: boolean) => {
      const active = vertical
        ? rail.querySelector<HTMLElement>('li[data-active="true"]:not([inert] *)')
          ?? rail.querySelector<HTMLElement>('[data-current="true"]:not([inert] *)')
        : rail.querySelector<HTMLElement>(':scope > [data-segment-selected="true"]');
      if (!active) { thumb.style.opacity = '0'; return; }
      const bounds = rail.getBoundingClientRect();
      const item = active.getBoundingClientRect();
      if (!item.width || (vertical && !item.height)) return;
      const width = `${item.width}px`;
      const height = vertical ? `${item.height}px` : '';
      let x = item.left - bounds.left - rail.clientLeft + rail.scrollLeft;
      let y = item.top - bounds.top - rail.clientTop + rail.scrollTop;
      if (vertical && active.offsetParent === rail) {
        // Row FLIP transforms should not move the indicator's destination.
        x = active.offsetLeft;
        y = active.offsetTop;
      }
      const transform = vertical ? `translate(${x}px, ${y}px)` : `translateX(${x}px)`;
      if (thumb.style.width === width && thumb.style.height === height && thumb.style.transform === transform && thumb.style.opacity === '1') return;
      const duration = !vertical && document.documentElement.classList.contains('um-phone-ui') ? '210ms' : '340ms';
      thumb.style.transition = animate && ready.current && !prefersReducedMotion()
        ? `transform ${duration} ${MOTION_SPRING}, width ${duration} ${MOTION_SPRING}, height ${duration} ${MOTION_SPRING}` : 'none';
      thumb.style.width = width;
      thumb.style.height = height;
      thumb.style.transform = transform;
      thumb.style.opacity = '1';
      ready.current = true;
    };
    sync(false);
    const selection = new MutationObserver(() => sync(true));
    selection.observe(rail, { subtree: true, attributes: true, childList: vertical,
      attributeFilter: vertical ? ['data-active', 'data-current', 'inert'] : ['data-segment-selected'] });
    const size = typeof ResizeObserver === 'undefined' ? undefined : new ResizeObserver(() => sync(vertical));
    size?.observe(rail);
    Array.from(rail.children).filter(child => child !== thumb).forEach(child => size?.observe(child));
    return () => { selection.disconnect(); size?.disconnect(); };
  }, [vertical]);
  return <span ref={ref} className={vertical ? 'um-agent-selection-thumb' : 'um-segmented-thumb'} aria-hidden="true" style={{ opacity: 0 }} />;
}
