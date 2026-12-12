import { createContext, useContext, type ComponentProps, type ReactNode } from 'react';

type TerminalAction = { label: string; submitted: boolean };
const TerminalContext = createContext<TerminalAction | undefined>(undefined);

// The enclosing lesson owns navigation once the final scene has been submitted.
export function StageSubmitScope({ action, children }: { action?: TerminalAction; children: ReactNode }) {
  return <TerminalContext.Provider value={action}>{children}</TerminalContext.Provider>;
}

export function StageSubmitButton({ children, ...props }: ComponentProps<'button'>) {
  const terminal = useContext(TerminalContext);
  if (terminal?.submitted) return null;
  return <button type="button" {...props}>{terminal?.label ?? children}</button>;
}
