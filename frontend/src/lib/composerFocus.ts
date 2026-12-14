import type { MouseEvent } from 'react';

export function focusComposerInput(event: MouseEvent<HTMLElement>) {
  const target = event.target;
  if (!(target instanceof Element) || !event.currentTarget.contains(target)
    || target.closest('button, a, input, textarea, label, select, [role="button"], [contenteditable]')) return;
  event.currentTarget.querySelector<HTMLTextAreaElement>('textarea:not(:disabled)')?.focus({ preventScroll: true });
}
