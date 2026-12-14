import { useRef, useState, type DragEvent } from 'react';

export function useFileDrop(onFiles: (files: File[], items: DataTransferItem[]) => void, disabled: boolean) {
  const depth = useRef(0);
  const [dragging, setDragging] = useState(false);

  return {
    'data-file-drag-active': dragging && !disabled || undefined,
    onDragEnter(event: DragEvent<HTMLElement>) {
      if (!event.dataTransfer.types.includes('Files')) return;
      event.preventDefault();
      depth.current += 1;
      setDragging(!disabled);
    },
    onDragOver(event: DragEvent<HTMLElement>) {
      if (!event.dataTransfer.types.includes('Files')) return;
      event.preventDefault();
      event.dataTransfer.dropEffect = disabled ? 'none' : 'copy';
    },
    onDragLeave() {
      depth.current = Math.max(0, depth.current - 1);
      if (!depth.current) setDragging(false);
    },
    onDrop(event: DragEvent<HTMLElement>) {
      depth.current = 0;
      setDragging(false);
      if (!event.dataTransfer.files.length) return;
      event.preventDefault();
      if (!disabled) onFiles(Array.from(event.dataTransfer.files), Array.from(event.dataTransfer.items ?? []).filter(item => item.kind === 'file'));
    },
  };
}
