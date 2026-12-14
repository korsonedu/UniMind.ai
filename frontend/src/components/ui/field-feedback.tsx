import { useId, useState } from 'react';
import { t } from '@/i18n';
import { Collapse } from './collapse';

type Errors = Record<string, string>;

export function useFieldFeedback() {
  const id = useId();
  const [errors, setErrors] = useState<Errors>({});

  function show(form: HTMLFormElement, next: Errors) {
    setErrors(next);
    const first = Array.from(form.elements).find(element => next[element.getAttribute('name') ?? '']);
    if (first instanceof HTMLElement) first.focus();
  }

  function validate(form: HTMLFormElement, custom: Errors = {}) {
    const next = { ...custom };
    for (const element of Array.from(form.elements)) {
      if (!(element instanceof HTMLInputElement || element instanceof HTMLTextAreaElement || element instanceof HTMLSelectElement)
        || !element.name || !element.willValidate || next[element.name]) continue;
      if (element.required && !element.value.trim()) next[element.name] = t('请填写此字段。');
      else if (!element.validity.valid) next[element.name] = element.validationMessage;
    }
    show(form, next);
    return Object.keys(next).length === 0;
  }

  function field(name: string, describedBy?: string) {
    const messageId = `${id}-${name}-error`;
    const message = errors[name];
    return {
      props: {
        name,
        'aria-invalid': !!message || undefined,
        'aria-describedby': [describedBy, message && messageId].filter(Boolean).join(' ') || undefined,
        onInput: () => {
          if (!message) return;
          setErrors(current => {
            const next = { ...current };
            delete next[name];
            return next;
          });
        },
      },
      error: <FieldError id={messageId} message={message} />,
    };
  }
  return { validate, show, field, clear: () => setErrors({}) };
}

function FieldError({ id, message }: { id: string; message?: string }) {
  const [last, setLast] = useState(message);
  if (message && message !== last) setLast(message);
  return <Collapse open={!!message}>
    <span id={id} className="um-field-error" role={message ? 'alert' : undefined}>{message || last}</span>
  </Collapse>;
}
