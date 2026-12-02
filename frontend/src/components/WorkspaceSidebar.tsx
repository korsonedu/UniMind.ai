import { useContext, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
import { WorkspaceSidebarHostContext } from './WorkspaceContext';

// eslint-disable-next-line react-refresh/only-export-components -- The portal and its consumer hook share this module.
export function useWorkspaceSidebarHost() {
  return useContext(WorkspaceSidebarHostContext);
}

export function WorkspaceSidebar({ children }: { children: ReactNode }) {
  const ctx = useWorkspaceSidebarHost();
  return ctx?.enabled && ctx.host ? createPortal(children, ctx.host) : null;
}
