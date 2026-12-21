import { createContext, useContext, useEffect } from 'react';

export interface WorkspaceToolbarHost {
  host: HTMLDivElement | null;
  enabled: boolean;
}

export const WorkspaceToolbarHostContext = createContext<WorkspaceToolbarHost | null>(null);

export interface WorkspaceSidebarHost {
  host: HTMLDivElement | null;
  searchHost?: HTMLSpanElement | null;
  enabled: boolean;
  collapsed: boolean;
  toggle: () => void;
  expand: () => void;
}

export const WorkspaceSidebarHostContext = createContext<WorkspaceSidebarHost | null>(null);
export const WorkspaceFocusContext = createContext<{
  active: boolean;
  setActive: (active: boolean) => void;
  navigationOpen: boolean;
  setNavigationOpen: (open: boolean) => void;
}>({ active: false, setActive: () => {}, navigationOpen: false, setNavigationOpen: () => {} });
export const RightSidebarLayoutContext = createContext<{ fullscreen: boolean; exitFullscreen: () => void }>({ fullscreen: false, exitFullscreen: () => {} });
export const WorkspaceActiveContext = createContext(true);
export const NotesSidebarContext = createContext<{ open: boolean; openNote: (id: number) => void; close: () => void; setAvailable: (available: boolean) => void }>({ open: false, openNote: () => {}, close: () => {}, setAvailable: () => {} });

export type WorkbenchSidebarView = 'project-sources' | 'studio';
export type SidebarView = 'home' | 'chat' | 'outline' | 'materials' | 'notes' | 'saved-courses' | 'learning-path' | WorkbenchSidebarView;
export interface SidebarRecentItem { key: string; view: 'chat' | 'notes'; title: string; courseId?: number; conversationId?: string; noteId?: number }
export const CourseSidebarContext = createContext<{
  host: HTMLDivElement | null;
  view: SidebarView;
  visible: boolean;
  recordRecent: (item: SidebarRecentItem) => void;
  setAvailable: (available: boolean) => void;
}>({ host: null, view: 'home', visible: false, recordRecent: () => {}, setAvailable: () => {} });

export const ProjectChatSidebarContext = createContext<{
  host: HTMLDivElement | null;
  visible: boolean;
  open: () => void;
  close: () => void;
  setAvailable: (available: boolean) => void;
}>({ host: null, visible: false, open: () => {}, close: () => {}, setAvailable: () => {} });

export const LearningPathSidebarContext = createContext<{
  host: HTMLDivElement | null;
  visible: boolean;
  open: () => void;
  openNotes: () => void;
  close: () => void;
  setAvailable: (available: boolean) => void;
}>({ host: null, visible: false, open: () => {}, openNotes: () => {}, close: () => {}, setAvailable: () => {} });

export const WorkbenchSidebarContext = createContext<{
  host: HTMLDivElement | null;
  view: WorkbenchSidebarView | 'home' | null;
  toolboxOpenRequest: number;
  open: (view: WorkbenchSidebarView) => void;
  close: () => void;
}>({ host: null, view: null, toolboxOpenRequest: 0, open: () => {}, close: () => {} });

export function useNotesSidebarAvailability(available: boolean) {
  const { setAvailable } = useContext(NotesSidebarContext);
  useEffect(() => {
    setAvailable(available);
    return () => setAvailable(false);
  }, [available, setAvailable]);
}
