import type { NoteFileRequest, NoteFileReply } from './noteFiles';
import { create } from 'zustand';

export interface DesktopLoginState {
  status: 'idle' | 'opening' | 'waiting' | 'completing' | 'authenticated' | 'error';
  error?: string;
  expiresAt?: number;
}

export interface FloatingContext {
  text?: string;
  image?: string;
  quote?: string;
  quickContext?: {
    source: 'desktop_selection' | 'desktop_deep_link';
    selected_text?: string;
    page_title?: string;
    page_url?: string;
  };
}

export interface DesktopState {
  version: string;
  platform: string;
  preferences: { language?: '' | 'zh-CN' | 'en'; notifications: boolean; launchAtLogin?: boolean; quickEntry?: boolean; startupPage?: '/xiaoyu' | '/courses' | '/notes'; notifyChat?: boolean; notifyLearning?: boolean; floatingAssistant?: boolean; floatingCaptureScreen?: boolean; floatingPasteClipboard?: boolean; floatingSelectionBar?: boolean };
  downloads: { courseId: number; title: string; status: 'downloading' | 'paused' | 'ready' | 'failed'; receivedBytes: number; totalBytes: number; expiresAt?: number; error?: string }[];
  storage?: { usedBytes: number };
  learningSync?: { pending: number; rejected: number; error?: string };
  offlineSession?: { userId: number; expiresAt: number } | null;
  auth?: DesktopLoginState;
  update: { status: 'unconfigured' | 'idle' | 'checking' | 'available' | 'downloading' | 'downloaded' | 'error'; version?: string; error?: string };
}
interface DesktopBridge {
  isFloatingWindow?: boolean;
  getState(): Promise<DesktopState>;
  getCodexStatus?(): Promise<{ available: boolean; loggedIn: boolean; version?: string; localProxyUrl?: string; error?: string }>;
  setCodexBridgeEnabled?(enabled: boolean): Promise<{ enabled: boolean; localProxyUrl?: string; token?: string }>;
  runCodexChatCompletion?(payload: unknown): Promise<unknown>;
  runCodexTask?(payload: { prompt: string; schema?: Record<string, unknown> }): Promise<string>;
  startLogin?(): Promise<DesktopState>;
  cancelLogin?(): Promise<DesktopState>;
  syncIdentity(): Promise<DesktopState>;
  logout(): Promise<DesktopState>;
  updatePreferences(value: Partial<DesktopState['preferences']>): Promise<DesktopState>;
  notify(value: { title: string; body: string; route: string; kind?: 'chat' | 'learning' }): Promise<void>;
  downloadCourse(courseId: number): Promise<DesktopState>;
  pauseDownload?(courseId: number): Promise<DesktopState>;
  removeDownload(courseId: number): Promise<DesktopState>;
  openOfflineLibrary(): Promise<void>;
  openOfflineCourse(courseId: number): Promise<void>;
  noteFiles?(request: NoteFileRequest): Promise<NoteFileReply>;
  modelKey?(input: { userId: number; scope: string; key?: string; sealed?: string }): Promise<string>;
  readOfflineData?(): Promise<unknown | null>;
  writeOfflineData?(value: unknown): Promise<DesktopState>;
  clearOfflineData?(): Promise<DesktopState>;
  projectFiles?: ProjectFilesBridge;
  linkDroppedProjectFolder?(projectId: number, file: File, folderId: string | null): Promise<ProjectFolderSnapshot>;
  checkForUpdates(): Promise<DesktopState>;
  installUpdate(): Promise<void>;
  openFloatingInMain?(conversationId?: string): Promise<void>;
  onFloatingContext?(callback: (value: FloatingContext) => void): () => void;
  onNavigate(callback: (route: string, noteText?: string) => void): () => void;
  onStateChanged(callback: (state: DesktopState) => void): () => void;
  onResume?(callback: (event: { reason: 'resume' | 'renderer-recovered' }) => void): () => void;
}
export interface ProjectFolderEntry {
  path: string;
  kind: 'file' | 'directory';
  key?: string;
  revision?: string;
  media?: boolean;
}
export interface ProjectFolderSnapshot {
  id: string;
  name: string;
  entries: ProjectFolderEntry[];
  unavailable?: boolean;
}
interface ProjectFilesBridge {
  (input: { projectId: number; action: 'list' | 'choose' | 'preview' }): Promise<ProjectFolderSnapshot | null>;
  (input: { projectId: number; action: 'unlink' | 'reveal' | 'open'; folderId: string; path?: string }): Promise<null>;
  (input: { projectId: number; action: 'execute'; folderId: string; operationId: string }): Promise<{ path: string } | null>;
  (input: { projectId: number; action: 'apply'; folderId: string }): Promise<ProjectFolderSnapshot>;
  (input: { projectId: number; action: 'readForSync'; folderId: string; path: string; revision: string }): Promise<Uint8Array>;
}
declare global { interface Window { unimindDesktop?: DesktopBridge } }
export const useDesktopStore = create<{ state: DesktopState | null; error: string | null }>(() => ({ state: null, error: null }));
export function notifyDesktop(value: { title: string; body: string; route: string; kind?: 'chat' | 'learning' }) {
  void window.unimindDesktop?.notify(value).catch(() => { /* System notifications are best effort. */ });
}
