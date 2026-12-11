import { createContext, useContext, useRef, type ReactNode } from 'react';
import * as Dialog from '@radix-ui/react-dialog';
import { t } from '@/i18n';
import type { InlineTerm } from './types';
import './InlineTerms.css';

type TermOpenHandler = (term: string) => void | (() => void);
const TermOpenContext = createContext<TermOpenHandler | undefined>(undefined);

export function InlineTermScope({ onOpen, children }: { onOpen?: TermOpenHandler; children: ReactNode }) {
  return <TermOpenContext.Provider value={onOpen}>{children}</TermOpenContext.Provider>;
}

function TermCard({ term }: { term: InlineTerm }) {
  const onOpen = useContext(TermOpenContext);
  const trigger = useRef<HTMLButtonElement>(null);
  const afterClose = useRef<(() => void) | undefined>(undefined);
  return <Dialog.Root onOpenChange={open => {
    if (open) {
      afterClose.current = onOpen?.(term.term) ?? undefined;
    } else {
      afterClose.current?.();
      afterClose.current = undefined;
    }
  }}>
    <Dialog.Trigger ref={trigger} className="stage-inline-term" type="button">{term.term}</Dialog.Trigger>
    <Dialog.Portal>
      <Dialog.Overlay className="stage-term-overlay" />
      <Dialog.Content className="stage-term-card" onCloseAutoFocus={event => {
        // A track switch can hide the original trigger while the card stays open.
        if (trigger.current?.closest('[hidden]')) {
          event.preventDefault();
          trigger.current.closest<HTMLElement>('.lesson-stages')?.focus({ preventScroll: true });
        }
      }}>
        <header className="stage-term-card-header">
          <Dialog.Title>{term.term}</Dialog.Title>
          <Dialog.Close aria-label={t('关闭术语卡')} type="button">×</Dialog.Close>
        </header>
        <Dialog.Description>{term.definition}</Dialog.Description>
        {(term.good_example || term.bad_example) && <div className="stage-term-examples">
          {term.good_example && <section className="stage-term-example good">
            <h3>{t('✅ 正例')}</h3>
            <p>{term.good_example}</p>
          </section>}
          {term.bad_example && <section className="stage-term-example bad">
            <h3>{t('❌ 反例')}</h3>
            <p>{term.bad_example}</p>
          </section>}
        </div>}
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>;
}

export function InlineTerms({ text = '', terms = [], showUnmatched = false }: {
  text?: string;
  terms?: InlineTerm[];
  showUnmatched?: boolean;
}) {
  const uniqueTerms = [...new Map(terms.filter(term => term.term.trim()).map(term => [term.term, term])).values()];
  const matches = uniqueTerms
    .map(term => ({ term, start: text.indexOf(term.term) }))
    .filter(match => match.start >= 0)
    .sort((a, b) => a.start - b.start || b.term.term.length - a.term.term.length);
  const content: ReactNode[] = [];
  const linked = new Set<string>();
  let end = 0;
  for (const { term, start } of matches) {
    if (start < end) continue;
    content.push(text.slice(end, start), <TermCard key={term.term} term={term} />);
    linked.add(term.term);
    end = start + term.term.length;
  }
  const unmatched = showUnmatched ? uniqueTerms.filter(term => !linked.has(term.term)) : [];
  return <>{content}{text.slice(end)}{unmatched.length > 0 && <span className="stage-inline-glossary">
    {unmatched.map(term => <TermCard key={term.term} term={term} />)}
  </span>}</>;
}
