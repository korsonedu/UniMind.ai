import * as React from 'react';
import { ArrowCounterClockwise, Trash } from '@phosphor-icons/react';
import { cn } from '@/lib/utils';

export interface InlineUndoBarProps {
  message: React.ReactNode;
  undoLabel?: string;
  dismissLabel?: string;
  durationMs?: number;
  onUndo: () => void;
  pending?: boolean;
  onDismiss?: () => void;
  className?: string;
}

export const InlineUndoBar: React.FC<InlineUndoBarProps> = ({
  message,
  undoLabel = '撤销',
  dismissLabel = '立即清除',
  durationMs = 4500,
  onUndo,
  pending = false,
  onDismiss,
  className,
}) => {
  const messageId = React.useId();
  return (
    <div
      className={cn('um-inline-undo', className)}
      style={{ '--um-undo-duration': `${durationMs}ms` } as React.CSSProperties}
    >
      <div className="um-inline-undo-progress" aria-hidden="true" />
      <span id={messageId} className="sr-only" role="status">{message}</span>
      <button type="button" aria-describedby={messageId} disabled={pending} onClick={onUndo} className="um-inline-undo-action">
        <ArrowCounterClockwise size={14} aria-hidden="true" />
        {undoLabel}
      </button>
      {onDismiss && (
        <button type="button" onClick={onDismiss} aria-label={dismissLabel} title={dismissLabel} className="um-inline-undo-dismiss">
          <Trash size={14} aria-hidden="true" />
        </button>
      )}
    </div>
  );
};
