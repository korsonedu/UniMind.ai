import { spaceStorageKey } from './activeWorkspace';

export const recentVisit = (time?: number) => !!time && Date.now() - time < 30 * 60 * 1000;

/** Desktop recovery stores identities and drafts; restoring never submits a chat. */
export interface PendingChatRequest {
  key: string;
  id: string;
  text: string;
  userMessageId?: string;
  serverMessageId?: number;
  resume?: boolean;
}
export interface SavedConversation {
  projectId?: number | null;
  updatedAt?: number;
  draft?: string;
  draftRevision?: string;
  scrollTop?: number;
  coursePosition?: number | null;
  pending?: PendingChatRequest;
}
export interface SavedConversations {
  lastConversationId?: string;
  conversations: Record<string, SavedConversation>;
}
const prefix = 'unimind:chat-recovery:';
export function recoveryScope(userId: number, botId: number) { return spaceStorageKey(`${prefix}${userId}:${botId}`); }
export function readRecovery(scope: string | null): SavedConversations {
  try {
    const value = scope && localStorage.getItem(scope);
    const saved = value ? JSON.parse(value) : null;
    if (saved && typeof saved.conversations === 'object' && saved.conversations) return saved;
  } catch { /* Unavailable storage must not prevent chatting. */ }
  return { conversations: {} };
}
export function saveRecovery(scope: string | null, id: string, patch: SavedConversation, remember = false) {
  if (!scope) return;
  try {
    const saved = readRecovery(scope);
    saved.conversations[id] = { ...saved.conversations[id], ...patch, updatedAt: Date.now() };
    if (remember) saved.lastConversationId = id;
    localStorage.setItem(scope, JSON.stringify(saved));
  } catch { /* Best effort when the device has no storage capacity. */ }
}
// File previews and temporary references belong only to the current browser tab.
export function tabDraft<T>(key: string, fallback: T): T {
  try {
    const value = key && sessionStorage.getItem(key);
    if (value) return JSON.parse(value);
  } catch { /* Storage may be unavailable. */ }
  return fallback;
}
export function saveTabDraft(key: string, value?: unknown) {
  if (!key) return;
  try {
    sessionStorage.removeItem(key);
    if (value) sessionStorage.setItem(key, JSON.stringify(value));
  } catch { /* Keep the in-memory draft when the tab quota is full. */ }
}
export function deleteRecovery(scope: string | null, id: string) {
  if (!scope) return;
  try {
    const saved = readRecovery(scope);
    delete saved.conversations[id];
    for (const suffix of ['', ':notes', ':edit']) saveTabDraft(scope + ':' + id + suffix);
    if (saved.lastConversationId === id) delete saved.lastConversationId;
    localStorage.setItem(scope, JSON.stringify(saved));
  } catch { /* Best effort. */ }
}
export function clearConversationRecovery(userId: number) {
  try {
    for (const storage of [localStorage, sessionStorage]) {
      for (const key of Object.keys(storage)) {
        if (key.startsWith(prefix + userId + ':')) storage.removeItem(key);
      }
    }
  } catch { /* Best effort. */ }
}
