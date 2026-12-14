import { useId, useState, type ReactNode } from 'react';
import { CaretRight } from '@phosphor-icons/react';
import * as Collapsible from '@radix-ui/react-collapsible';

export function Collapse({ open, id, children }: { open: boolean; id?: string; children: ReactNode }) {
  return <Collapsible.Root open={open} className="um-collapse-root">
    <Collapsible.Content id={id} className="um-collapse" aria-hidden={!open} inert={!open} forceMount>
      <div className="um-collapse-content">{children}</div>
    </Collapsible.Content>
  </Collapsible.Root>;
}

export function Disclosure({ label, labelId, className, defaultOpen = false, children }: {
  label: ReactNode; labelId?: string; className?: string; defaultOpen?: boolean; children: ReactNode;
}) {
  const [open, setOpen] = useState(defaultOpen);
  const id = useId();
  return <div className={className}>
    <button id={labelId} type="button" className="um-disclosure-trigger" aria-expanded={open} aria-controls={id}
      onClick={() => setOpen(!open)}>
      <CaretRight size={13} className="um-disclosure-chevron" aria-hidden="true" />{label}
    </button>
    <Collapse id={id} open={open}><div>{children}</div></Collapse>
  </div>;
}
