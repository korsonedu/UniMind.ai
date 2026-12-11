import type { CanvasItem, CanvasPointer } from '../types';
import './SlotStripCanvas.css';

export function SlotStripCanvas({
  items, pointers = [], highlights = [], activeIds, lockedIds = [], onToggle, ariaLabel = '格子图',
}: {
  items: readonly CanvasItem[];
  pointers?: readonly CanvasPointer[];
  highlights?: readonly string[];
  activeIds?: readonly string[];
  lockedIds?: readonly string[];
  onToggle?: (id: string) => void;
  ariaLabel?: string;
}) {
  return <div className="stage-slot-strip" role="group" aria-label={ariaLabel} data-pointers={pointers.length > 0}>
    {items.map((item, index) => {
      const highlighted = highlights.includes(item.id);
      const occupied = activeIds ? activeIds.includes(item.id) : item.occupied;
      const state = item.tone ?? (highlighted || occupied ? 'focus' : undefined);
      const labels = pointers.filter(pointer => pointer.item_id === item.id);
      const cellProps = { className: 'stage-slot-cell', 'data-state': state, 'data-occupied': occupied };
      return <div className="stage-slot-item" key={item.id}>
        {labels.length > 0 && <span className="stage-slot-pointers">
          {labels.map((pointer, pointerIndex) => <span key={pointerIndex}>
            <span aria-hidden="true">↓ </span>{pointer.label}
          </span>)}
        </span>}
        {onToggle ? <button {...cellProps} type="button" onClick={() => onToggle(item.id)}
          aria-pressed={occupied ?? highlighted} disabled={lockedIds.includes(item.id)}>{item.label}</button>
          : <span {...cellProps}>{item.label}</span>}
        <span className="stage-slot-index">[{index}]</span>
      </div>;
    })}
  </div>;
}
