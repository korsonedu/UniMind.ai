import type { KeyboardEvent } from 'react';

export function clearSearchOnEscape(event: KeyboardEvent<HTMLInputElement>, value: string, onClear: () => void) {
  if (event.key !== 'Escape' || !value || event.nativeEvent.isComposing) return false;
  event.preventDefault();
  event.stopPropagation();
  onClear();
  return true;
}
