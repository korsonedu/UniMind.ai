import { useState } from 'react';
import { Collapse } from './collapse';

export function FieldError({ id, message }: { id: string; message?: string }) {
  const [last, setLast] = useState(message);
  if (message && message !== last) setLast(message);
  return <Collapse open={!!message}>
    <span id={id} className="um-field-error" role={message ? 'alert' : undefined}>{message || last}</span>
  </Collapse>;
}
