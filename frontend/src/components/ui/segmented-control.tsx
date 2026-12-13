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
  const containerRef = React.useRef<HTMLDivElement | null>(null);
  const thumbRef = React.useRef<HTMLDivElement | null>(null);
  const btnRefs = React.useRef<Map<string, HTMLButtonElement>>(new Map());
  const mountedRef = React.useRef(false);

  const syncThumb = React.useCallback((instant: boolean) => {
    const container = containerRef.current;
    const thumb = thumbRef.current;
    const activeBtn = btnRefs.current.get(value);
    if (!container || !thumb || !activeBtn) return;

    const cr = container.getBoundingClientRect();
    const tr = activeBtn.getBoundingClientRect();
    if (tr.width === 0) return;

    const left = tr.left - cr.left - container.clientLeft;
    const noAnim = instant || prefersReducedMotion();
    thumb.style.transition = noAnim
      ? 'none'
      : `transform 340ms ${MOTION_SPRING}, width 340ms ${MOTION_SPRING}`;
    thumb.style.width = `${tr.width}px`;
    thumb.style.transform = `translateX(${left}px)`;
    thumb.style.opacity = '1';
  }, [value]);

  React.useLayoutEffect(() => {
    syncThumb(!mountedRef.current);
    mountedRef.current = true;
  }, [syncThumb, options.length]);

  React.useEffect(() => {
    const container = containerRef.current;
    if (!container || typeof ResizeObserver === 'undefined') return;
    const ro = new ResizeObserver(() => syncThumb(true));
    ro.observe(container);
    return () => ro.disconnect();
  }, [syncThumb]);

  return (
    <div
      ref={containerRef}
      role={roleMode}
      aria-label={ariaLabel}
      className={cn('um-segmented', className)}
    >
      <div
        ref={thumbRef}
        aria-hidden="true"
        className="um-segmented-thumb"
        style={{ opacity: 0 }}
      />
      {options.map((opt) => {
        const active = opt.value === value;
        const a11yProps =
          roleMode === 'radiogroup'
            ? { role: 'radio' as const, 'aria-checked': active }
            : { 'aria-pressed': active };
        return (
          <button
            key={opt.value}
            ref={(el) => {
              if (el) btnRefs.current.set(opt.value, el);
              else btnRefs.current.delete(opt.value);
            }}
            type="button"
            disabled={opt.disabled}
            data-active={active ? 'true' : 'false'}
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
