import { Capacitor, registerPlugin } from '@capacitor/core';
import { activeWorkspace } from './activeWorkspace';
import { getServerOrigin } from './serverConfig';
import { isNativeOffline } from './offlineSession';
import { cacheNote, loadOfflineCache, queueNoteSave } from './offlineData';
import { noteDraft, notesApi, type Note } from './notes';
import { useAuthStore } from '@/store/useAuthStore';

export type FolderAction = 'location' | 'choose' | 'reset';
export type NoteFileRequest = {
  action: FolderAction | 'open' | 'list' | 'read' | 'write';
  userId: number; scope: string; directory?: string; name?: string; text?: string; previous?: string;
};
export type NoteFileReply = {
  copied?: string[]; files?: Record<string, string>; text?: string; directory?: string; path?: string; isDefault?: boolean;
};
const android = registerPlugin<{ run(request: NoteFileRequest): Promise<NoteFileReply> }>('NoteFiles');

export function supportsNoteFiles() {
  return activeWorkspace() === 'personal' && (!!window.unimindDesktop?.noteFiles ||
    (Capacitor.getPlatform() === 'android' && Capacitor.isPluginAvailable('NoteFiles')));
}

async function hash(text: string) {
  const bytes = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(text));
  return Array.from(new Uint8Array(bytes), byte => byte.toString(16).padStart(2, '0')).join('');
}

async function directory(userId: number) {
  const origin = getServerOrigin();
  const scope = 'UniMind-' + userId + '-' + (await hash(origin)).slice(0, 12);
  const active = () => getServerOrigin() === origin && useAuthStore.getState().user?.id === userId && supportsNoteFiles();
  const run = async (request: Omit<NoteFileRequest, 'scope' | 'userId'>): Promise<NoteFileReply> => {
    if (!active()) throw new Error('账号已切换');
    const args = { ...request, userId, scope };
    return window.unimindDesktop?.noteFiles ? window.unimindDesktop.noteFiles(args) : android.run(args);
  };
  return { run, scope, active };
}

async function storageKey(scope: string, folder: NoteFileReply) {
  return folder.isDefault ? scope : scope + ':' + await hash(folder.directory!);
}

export async function noteFolder(userId: number, action: FolderAction) {
  const { run, active, scope } = await directory(userId);
  const old = action === 'location' ? null : await run({ action: 'location' });
  const result = await run({ action });
  if (!active() || !result?.path) throw new Error('无法读取存储位置');
  if (old && old.directory !== result.directory) {
    // Keep the last common revision for copies, including files edited before the first scan.
    const from = await storageKey(scope, old);
    const to = await storageKey(scope, result);
    for (const name of result.copied ?? []) {
      const suffix = ':note:' + /\[(\d+)\]\.md$/.exec(name)?.[1];
      const base = localStorage.getItem(from + suffix);
      if (base) localStorage.setItem(to + suffix, base);
      else localStorage.removeItem(to + suffix);
    }
    window.dispatchEvent(new Event('unimind:note-folder-changed'));
  }
  return { path: result.path, isDefault: !!result.isDefault };
}

export async function openNoteFolder(userId: number) {
  const { run } = await directory(userId);
  await run({ action: 'open' });
}

function markdown(note: Note) {
  return '# ' + note.title + '\n\n' + note.content;
}

function fileName(note: Note) {
  const title = [...note.title.replace(/[\\/:*?"<>|\x00-\x1f]/g, '_').trim()].slice(0, 48).join('');
  return (title || 'Note') + ' [' + note.id + '].md';
}

function fromFile(note: Note, text: string) {
  const normalized = text.replace(/^\uFEFF/, '').replace(/\r\n?/g, '\n');
  const heading = /^# ([^\n]*)(?:\n\n?|$)/.exec(normalized);
  return { ...note, title: heading ? heading[1].trim() : note.title, content: normalized.slice(heading?.[0].length ?? 0) };
}

type Base = { app: string; disk: string; version: number };
export type ScanState = { problem?: string };
export type SeenFiles = Map<number, { note: Note; stamp: string; problem?: string }>;
type Observer = {
  current(note: Note): boolean;
  changed(note: Note): void;
  seen: SeenFiles;
};

// A scan only considers notes loaded for this account. Never import unrelated files.
export async function scanNoteFiles(userId: number, notes: Note[], observer: Observer): Promise<ScanState> {
  const { run, scope, active } = await directory(userId);
  const { files, directory: dir, isDefault } = await run({ action: 'list' });
  if (!dir || !files) throw new Error('无法读取存储位置');
  const partition = await storageKey(scope, { directory: dir, isDefault });
  const names = new Map<number, string>();
  for (const name of Object.keys(files)) {
    const id = Number(/\[(\d+)\]\.md$/.exec(name)?.[1]);
    if (id) names.set(id, names.has(id) ? '' : name);
  }
  const cache = await loadOfflineCache(userId);
  let problem = '';
  for (const row of notes) {
    if (!active()) break;
    if (!row.id || row.deleted_at || !observer.current(row)) continue;
    const pending = cache?.outbox.find(entry => entry.noteId === row.id);
    const note = pending ? { ...row, ...pending.draft, version: pending.baseVersion } : row;
    const name = names.get(note.id) ?? fileName(note);
    if (!name) { problem = '存在同一篇笔记的多个文件，已保留各版本。'; continue; }
    const stamp = files[name] && partition + ':' + files[name];
    const seen = observer.seen.get(note.id);
    if (stamp && seen?.stamp === stamp && seen.note === row) {
      if (seen.problem) problem = seen.problem;
      continue;
    }
    try {
      const key = partition + ':note:' + note.id;
      const base: Base | null = JSON.parse(localStorage.getItem(key) || 'null');
      if (base && base.version > note.version) continue;
      const text = markdown(note);
      const app = await hash(text);
      const previous = stamp ? (await run({ action: 'read', directory: dir, name })).text : undefined;
      if (stamp && previous === undefined) throw new Error('文件不可读');
      const disk = previous === undefined ? undefined : await hash(previous);
      if (!active() || !observer.current(row)) continue;
      let next: Base = { app, disk: app, version: note.version };
      if (disk === app || (base && disk === base.disk && app === base.app)) {
        next.disk = disk;
        observer.seen.set(note.id, { note: row, stamp });
      } else if (previous === undefined || disk === base?.disk) {
        await run({ action: 'write', directory: dir, name, text, previous });
      } else if (base && app === base.app && previous.trim()) {
        const edited = fromFile(note, previous);
        let saved: Note;
        if (pending || isNativeOffline() || !navigator.onLine) {
          if (!await queueNoteSave(userId, note.id, note.version, noteDraft(edited), edited)) throw new Error('无法写入本地');
          saved = edited;
        } else {
          saved = await notesApi.save(edited);
          if (!active()) break;
          await cacheNote(userId, saved);
        }
        if (!active()) break;
        next = { app: await hash(markdown(saved)), disk: disk!, version: saved.version };
        if (observer.current(row)) observer.changed(saved);
      } else {
        problem = '《' + note.title + '》本地文件与应用内容有冲突，已保留两个版本。';
        observer.seen.set(note.id, { note: row, stamp, problem });
        continue;
      }
      if (base?.version !== next.version || base.app !== next.app || base.disk !== next.disk) {
        localStorage.setItem(key, JSON.stringify(next));
      }
    } catch {
      problem = '《' + note.title + '》暂未同步，已保留原内容。';
      // A lost response must not trigger a write on every poll. Recheck on focus or edit.
      if (stamp) observer.seen.set(note.id, { note: row, stamp, problem });
    }
  }
  return { problem };
}
