import * as React from 'react';
import { CaretDown } from '@phosphor-icons/react';
import { MOTION_SPRING, prefersReducedMotion } from '@/lib/motion';
import { cn } from '@/lib/utils';

export interface SharedAccordionItem {
  id: string;
  trigger: React.ReactNode;
  content: React.ReactNode;
}

export interface SharedAccordionProps {
  items: SharedAccordionItem[];
  defaultOpenId?: string | null;
  openId?: string | null;
  onOpenChange?: (nextId: string | null) => void;
  className?: string;
  itemClassName?: string;
  triggerClassName?: string;
  contentClassName?: string;
}

export const SharedAccordion: React.FC<SharedAccordionProps> = ({
  items,
  defaultOpenId = null,
  openId: controlledOpenId,
  onOpenChange,
  className,
  itemClassName,
  triggerClassName,
  contentClassName,
}) => {
  const [uncontrolledId, setUncontrolledId] = React.useState<string | null>(defaultOpenId);
  const openId = controlledOpenId !== undefined ? controlledOpenId : uncontrolledId;

  const wrapRef = React.useRef<HTMLDivElement | null>(null);
  const bgRef = React.useRef<HTMLDivElement | null>(null);
  const rowRefs = React.useRef<Map<string, HTMLDivElement>>(new Map());
  const rafRef = React.useRef<number | null>(null);
  const mountedRef = React.useRef(false);

  const syncBackdrop = React.useCallback((instant: boolean) => {
    const wrap = wrapRef.current;
    const bg = bgRef.current;
    if (!wrap || !bg) return;

    const activeRow = openId ? rowRefs.current.get(openId) : null;
    if (!activeRow) {
      bg.style.opacity = '0';
      return;
    }

    const cr = wrap.getBoundingClientRect();
    const tr = activeRow.getBoundingClientRect();
    if (tr.height === 0) return;

    const noAnim = instant || prefersReducedMotion();
    bg.style.opacity = '1';
    bg.style.transition = noAnim
      ? 'none'
      : `transform 300ms ${MOTION_SPRING}, height 120ms linear, opacity 180ms ease`;
    bg.style.height = `${tr.height}px`;
    bg.style.transform = `translateY(${tr.top - cr.top - wrap.clientTop}px)`;
  }, [openId]);

  React.useLayoutEffect(() => {
    if (!mountedRef.current || prefersReducedMotion()) {
      syncBackdrop(true);
      mountedRef.current = true;
      return;
    }

    if (rafRef.current !== null) cancelAnimationFrame(rafRef.current);
    const start = performance.now();
    const track = (now: number) => {
      syncBackdrop(false);
      if (now - start < 360) {
        rafRef.current = requestAnimationFrame(track);
      } else {
        rafRef.current = null;
      }
    };
    rafRef.current = requestAnimationFrame(track);

    return () => {
      if (rafRef.current !== null) {
        cancelAnimationFrame(rafRef.current);
        rafRef.current = null;
      }
    };
  }, [openId, syncBackdrop]);

  React.useEffect(() => {
    const wrap = wrapRef.current;
    if (!wrap || typeof ResizeObserver === 'undefined') return;
    const ro = new ResizeObserver(() => syncBackdrop(true));
    ro.observe(wrap);
    return () => ro.disconnect();
  }, [syncBackdrop]);

  const toggle = (id: string) => {
    const next = openId === id ? null : id;
    if (controlledOpenId === undefined) setUncontrolledId(next);
    onOpenChange?.(next);
  };

  return (
    <div ref={wrapRef} className={cn('um-shared-accordion space-y-1', className)}>
      <div
        ref={bgRef}
        aria-hidden="true"
        className="um-shared-accordion-bg"
        style={{ opacity: 0 }}
      />
      {items.map((item) => {
        const isOpen = openId === item.id;
        return (
          <div
            key={item.id}
            ref={(el) => {
              if (el) rowRefs.current.set(item.id, el);
              else rowRefs.current.delete(item.id);
            }}
            data-open={isOpen ? 'true' : 'false'}
            className={cn('relative z-10 rounded-xl', itemClassName)}
          >
            <button
              type="button"
              aria-expanded={isOpen}
              onClick={() => toggle(item.id)}
              className={cn(
                'w-full px-3.5 py-2.5 flex items-center justify-between gap-3 text-left cursor-pointer',
                triggerClassName,
              )}
            >
              <span className="flex-1 min-w-0">{item.trigger}</span>
              <CaretDown
                size={15}
                weight="bold"
                aria-hidden="true"
                className={cn(
                  'shrink-0 text-muted-foreground transition-transform duration-300',
                  isOpen && 'rotate-180 text-foreground',
                )}
              />
            </button>
            <div className="um-grid-collapse" data-open={isOpen ? 'true' : 'false'}>
              <div>
                <div className={cn('px-3.5 pb-3 text-sm text-muted-foreground', contentClassName)}>
                  {item.content}
                </div>
              </div>
            </div>
          </div>
        );
      })}
    </div>
  );
};
