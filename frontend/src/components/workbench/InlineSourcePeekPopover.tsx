import { useEffect, useId, useRef, type RefObject } from 'react';
import { createPortal } from 'react-dom';
import * as Popover from '@radix-ui/react-popover';
import { InlineSourcePeekContent, type InlineSourcePeekContentProps } from './InlineSourcePeekContent';
import './workbench.css';

type InlineSourcePeekPopoverProps = Omit<InlineSourcePeekContentProps, 'titleId'> & {
  triggerRef: RefObject<HTMLElement | null>;
  onClose: () => void;
  id?: string;
};

export function InlineSourcePeekPopover({ triggerRef, onClose, onExpand, id, ...content }: InlineSourcePeekPopoverProps) {
  const titleId = useId();
  const panelRef = useRef<HTMLDivElement>(null);
  const expanding = useRef(false);

  useEffect(() => {
    const trigger = triggerRef.current;
    if (!trigger) return;
    const doc = trigger.ownerDocument;
    const parentDialog = trigger.closest('[role="dialog"][data-state="open"]');

    function dismissOutside(event: Event) {
      const target = event.target;
      if (!(target instanceof Node) || trigger?.contains(target) || panelRef.current?.contains(target)) return;
      // A press on the parent dialog's overlay should dismiss only the peek.
      if (parentDialog && !parentDialog.contains(target)) event.stopPropagation();
      onClose();
    }

    doc.addEventListener('pointerdown', dismissOutside, true);
    doc.addEventListener('click', dismissOutside, true);
    return () => {
      doc.removeEventListener('pointerdown', dismissOutside, true);
      doc.removeEventListener('click', dismissOutside, true);
    };
  }, [onClose, triggerRef]);

  return <Popover.Root open onOpenChange={next => { if (!next) onClose(); }}>
    <Popover.Anchor virtualRef={triggerRef} />
    {createPortal(
      <div className="um-inline-source-peek-portal">
        <Popover.Content
          ref={panelRef}
          id={id}
          className="um-native-agent um-inline-source-peek"
          aria-labelledby={titleId}
          align="start"
          sideOffset={8}
          collisionPadding={12}
          onOpenAutoFocus={event => {
            event.preventDefault();
            panelRef.current?.focus({ preventScroll: true });
          }}
          onCloseAutoFocus={event => {
            event.preventDefault();
            const trigger = triggerRef.current;
            if (!expanding.current && trigger && trigger.ownerDocument.activeElement === trigger.ownerDocument.body) {
              trigger.focus({ preventScroll: true });
            }
          }}
          onFocusOutside={event => event.preventDefault()}
          onPointerDownOutside={event => event.preventDefault()}
        >
          <InlineSourcePeekContent {...content} titleId={titleId} onExpand={onExpand && (anchor => {
            expanding.current = true;
            onClose();
            onExpand(anchor);
          })} />
        </Popover.Content>
      </div>,
      document.body,
    )}
  </Popover.Root>;
}
