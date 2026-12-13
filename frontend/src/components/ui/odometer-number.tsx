import * as React from 'react';
import { cn } from '@/lib/utils';

export interface OdometerNumberProps {
  value: number | string;
  className?: string;
  /** Accessible text read by screen readers instead of stacked digit strips */
  ariaLabel?: string;
}

const DIGITS = ['0', '1', '2', '3', '4', '5', '6', '7', '8', '9'] as const;

export const OdometerNumber: React.FC<OdometerNumberProps> = ({
  value,
  className,
  ariaLabel,
}) => {
  const formatted = String(value);

  return (
    <span
      className={cn('um-odo', className)}
      aria-label={ariaLabel ?? formatted}
    >
      <span className="sr-only">{formatted}</span>
      <span aria-hidden="true" className="inline-flex items-baseline">
        {formatted.split('').map((ch, idx) => {
          if (!/\d/.test(ch)) {
            return (
              <span key={`lit-${idx}`} className="inline-block">
                {ch}
              </span>
            );
          }
          const digit = Number(ch);
          return (
            <span key={`col-${idx}`} className="um-odo-col">
              <span
                className="um-odo-strip"
                style={{ transform: `translateY(-${digit * 1.18}em)` }}
              >
                {DIGITS.map((d) => (
                  <span key={d}>{d}</span>
                ))}
              </span>
            </span>
          );
        })}
      </span>
    </span>
  );
};
