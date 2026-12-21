import * as React from 'react';
import { Check, CircleNotch, WarningCircle } from '@phosphor-icons/react';
import { MOTION_SPRING, prefersReducedMotion } from '@/lib/motion';
import { cn } from '@/lib/utils';
import { Button, type ButtonProps } from './button';

export type MorphButtonStatus = 'idle' | 'loading' | 'success' | 'error';

export interface MorphButtonProps extends Omit<ButtonProps, 'children'> {
  status: MorphButtonStatus;
  idleLabel: React.ReactNode;
  loadingLabel?: React.ReactNode;
  successLabel?: React.ReactNode;
  errorLabel?: React.ReactNode;
  /** Measure & smoothly transition width when label length changes (flat, no metallic sheen) */
  animateWidth?: boolean;
}

export const MorphButton = React.forwardRef<HTMLButtonElement, MorphButtonProps>(
  (
    {
      status,
      idleLabel,
      loadingLabel = '处理中…',
      successLabel = '已完成',
      errorLabel = '重试',
      animateWidth = true,
      className,
      disabled,
      variant = 'default',
      ...props
    },
    forwardedRef,
  ) => {
    const innerRef = React.useRef<HTMLButtonElement | null>(null);
    const prevWidthRef = React.useRef<number | null>(null);

    const setRef = React.useCallback(
      (node: HTMLButtonElement | null) => {
        innerRef.current = node;
        if (typeof forwardedRef === 'function') forwardedRef(node);
        else if (forwardedRef) forwardedRef.current = node;
      },
      [forwardedRef],
    );

    React.useLayoutEffect(() => {
      const btn = innerRef.current;
      if (!btn || !animateWidth || prefersReducedMotion() || typeof btn.animate !== 'function') {
        if (btn) prevWidthRef.current = btn.getBoundingClientRect().width;
        return;
      }
      const nextWidth = btn.getBoundingClientRect().width;
      const prevWidth = prevWidthRef.current;
      prevWidthRef.current = nextWidth;

      if (prevWidth && nextWidth && Math.abs(prevWidth - nextWidth) > 1) {
        btn.animate(
          [{ width: `${prevWidth}px` }, { width: `${nextWidth}px` }],
          { duration: 280, easing: MOTION_SPRING },
        );
      }
    }, [status, idleLabel, loadingLabel, successLabel, errorLabel, animateWidth]);

    const statusStyle =
      status === 'success'
        ? 'border-transparent bg-[hsl(var(--unimind-green)/0.14)] text-foreground hover:bg-[hsl(var(--unimind-green)/0.18)] disabled:opacity-100 [&_svg]:text-[hsl(var(--unimind-green))]'
        : status === 'error'
          ? 'bg-[var(--um-del-bg)] text-[var(--um-del-fg)] border border-[hsl(var(--unimind-red)/0.35)] hover:bg-[var(--um-del-bg-hover)]'
          : undefined;

    const content =
      status === 'loading' ? (
        <>
          <CircleNotch size={14} weight="bold" className="animate-spin shrink-0" aria-hidden="true" />
          {loadingLabel != null && <span>{loadingLabel}</span>}
        </>
      ) : status === 'success' ? (
        <>
          <Check size={14} weight="bold" className="shrink-0" aria-hidden="true" />
          {successLabel != null && <span>{successLabel}</span>}
        </>
      ) : status === 'error' ? (
        <>
          <WarningCircle size={14} weight="bold" className="shrink-0" aria-hidden="true" />
          {errorLabel != null && <span>{errorLabel}</span>}
        </>
      ) : (
        idleLabel
      );

    return (
      <Button
        ref={setRef}
        variant={variant}
        disabled={disabled || status === 'loading'}
        aria-busy={status === 'loading' || undefined}
        data-morph-status={status}
        className={cn('overflow-hidden whitespace-nowrap', statusStyle, className)}
        {...props}
      >
        <span key={status} className="um-morph-label">
          {content}
        </span>
      </Button>
    );
  },
);
MorphButton.displayName = 'MorphButton';
