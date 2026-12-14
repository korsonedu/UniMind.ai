import * as React from 'react';
import { cn } from '@/lib/utils';

interface ProgressProps extends React.HTMLAttributes<HTMLDivElement> {
  value?: number;
  max?: number;
}

export function Progress({ value, max = 100, className, ...props }: ProgressProps) {
  const total = max > 0 ? max : 100;
  const current = value === undefined ? undefined : Math.min(total, Math.max(0, value));
  return (
    <div
      className={cn('um-progress relative h-2 w-full overflow-hidden rounded-full bg-primary/20', className)}
      role="progressbar"
      aria-valuemin={0}
      aria-valuemax={total}
      aria-valuenow={current}
      data-indeterminate={current === undefined || undefined}
      {...props}
    >
      <div
        className="um-progress-indicator h-full w-full bg-primary"
        style={current === undefined ? undefined : { transform: `translateX(${(current / total - 1) * 100}%)` }}
      />
    </div>
  );
}
