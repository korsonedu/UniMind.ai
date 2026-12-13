import * as React from 'react';
import { Trash } from '@phosphor-icons/react';
import { cn } from '@/lib/utils';

export interface InlineUndoBarProps {
  message: React.ReactNode;
  undoLabel?: string;
  dismissLabel?: string;
  durationMs?: number;
  onUndo: () => void;
  onDismiss?: () => void;
  className?: string;
}

export const InlineUndoBar: React.FC<InlineUndoBarProps> = ({
  message,
  undoLabel = '撤销',
  dismissLabel = '立即清除',
  durationMs = 4500,
  onUndo,
  onDismiss,
  className,
}) => {
  return (
    <div
      role="status"
      aria-live="polite"
      className={cn('um-inline-undo', className)}
      style={{ '--um-undo-duration': `${durationMs}ms` } as React.CSSProperties}
    >
      <span className="text-xs font-medium truncate">{message}</span>
      <div className="flex items-center gap-1.5 shrink-0">
        <button
          type="button"
          onClick={onUndo}
          className="um-inline-undo-action"
        >
          {undoLabel}
        </button>
        {onDismiss && (
          <button
            type="button"
            onClick={onDismiss}
            aria-label={dismissLabel}
            title={dismissLabel}
            className="um-inline-undo-dismiss"
          >
            <Trash size={14} weight="bold" aria-hidden="true" />
          </button>
        )}
      </div>
      <div aria-hidden="true" className="um-inline-undo-progress" />
    </div>
  );
};
