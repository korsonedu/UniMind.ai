import { t, useLocale } from '@/i18n';
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import axios from 'axios';
import { noteDraft, notesApi, type Note, type NoteDraft } from '@/lib/notes';
import { registerNoteSave, cacheNote, flushOfflineOutbox, offlineCacheSupported, queueNoteSave, removeQueuedNote } from '@/lib/offlineData';
import { isNativeOffline } from '@/lib/offlineSession';
import { useAuthStore } from '@/store/useAuthStore';
import { isNativePlatform } from '@/lib/serverConfig';

export function useNoteSave(onSaved: (note: Note) => void) {
  useLocale();
  const [documentKey, setDocumentKey] = useState(0);
  const [note, setNote] = useState<Note | null>(null);
  const [saving, setSaving] = useState(false);
  const [status, setStatus] = useState('');
  const [error, setError] = useState('');
  const current = useRef<Note | null>(null);
  const saved = useRef('');
  const [savedSignature, setSavedSignature] = useState('');
  const conflict = useRef(false);
  const pending = useRef<Promise<void> | null>(null);
  const onSavedRef = useRef(onSaved);
  useLayoutEffect(() => { onSavedRef.current = onSaved; }, [onSaved]);
  const dirty = saving || (!!note && JSON.stringify(noteDraft(note)) !== savedSignature);
  const load = useCallback((value: Note | null) => {
    current.current = value; saved.current = value ? JSON.stringify(noteDraft(value)) : '';
    setSavedSignature(saved.current);
    setDocumentKey(value => value + 1);
    conflict.current = false; setError(''); setStatus(value ? '已保存' : ''); setNote(value);
  }, []);
  const change = useCallback((patch: Partial<NoteDraft>) => {
    if (!current.current || current.current.deleted_at) return;
    const next = { ...current.current, ...patch };
    current.current = next; setNote(next); setStatus('未保存');
    if (!conflict.current) setError('');
  }, []);
  const syncSaved = useCallback((result: Note) => {
    if (!current.current || current.current.id !== result.id || current.current.version > result.version) return;
    const next = { ...current.current, version: result.version, updated_at: result.updated_at, backlinks: result.backlinks };
    current.current = next; setNote(next);
    if (JSON.stringify(noteDraft(next)) === saved.current && saved.current === JSON.stringify(noteDraft(result))) {
      setStatus('已保存');
    }
  }, []);
  const flush = useCallback(async () => {
    if (pending.current) return pending.current;
    const work = async () => {
      if (conflict.current) throw new Error('版本冲突，请先保留本地内容，再重新加载。');
      const userId = useAuthStore.getState().user?.id;
      if (userId && navigator.onLine && !isNativeOffline() && offlineCacheSupported()) {
        const result = await flushOfflineOutbox(userId);
        if (useAuthStore.getState().user?.id !== userId) return;
        result.notes.forEach(syncSaved);
      }
      let queued = false;
      let cacheFailed = false;
      const queueLocally = async (snapshot: Note, signature: string) => {
        if (!userId || !offlineCacheSupported()) return false;
        try {
          if (!await queueNoteSave(userId, snapshot.id, snapshot.version, noteDraft(snapshot), snapshot)) throw new Error('离线存储不可用');
        } catch {
          const message = '本地保存失败，内容仍保留在编辑器中，请勿关闭页面。请联网后重试或下载本地内容。';
          setError(message); setStatus('保存失败'); throw new Error(message);
        }
        queued = true;
        saved.current = signature; setSavedSignature(signature);
        setStatus('已保存到本地，等待同步'); setError('');
        onSavedRef.current({ ...snapshot, updated_at: new Date().toISOString() });
        return true;
      };
      while (current.current && !current.current.deleted_at && JSON.stringify(noteDraft(current.current)) !== saved.current) {
        const snapshot = current.current;
        const signature = JSON.stringify(noteDraft(snapshot));
        if ((queued || !navigator.onLine || isNativeOffline()) && await queueLocally(snapshot, signature)) continue;
        setStatus('保存中…');
        try {
          const result = await notesApi.save(snapshot);
          if (current.current?.id !== snapshot.id) return;
          if (useAuthStore.getState().user?.id !== userId) return;
          if (userId && offlineCacheSupported()) {
            await removeQueuedNote(userId, snapshot.id);
            await cacheNote(userId, result, true).catch(() => { cacheFailed = true; });
            if (current.current?.id !== snapshot.id || useAuthStore.getState().user?.id !== userId) return;
          }
          queued = false;
          saved.current = signature; setSavedSignature(signature);
          const next = { ...current.current, version: result.version, updated_at: result.updated_at, backlinks: result.backlinks };
          current.current = next; setNote(next); setError('');
          onSavedRef.current(result);
        } catch (cause) {
          const networkFailure = axios.isAxiosError(cause) && !cause.response;
          if (networkFailure && await queueLocally(snapshot, signature)) continue;
          conflict.current = axios.isAxiosError(cause) && cause.response?.status === 409;
          const message = conflict.current ? '其他页面已更新这篇笔记。本地内容已保留，请复制或下载后重新加载，避免覆盖。' : '保存失败，本地内容已保留。请检查网络后重试。';
          setError(message); setStatus('保存失败'); throw new Error(message);
        }
      }
      if (!queued) setStatus(cacheFailed ? '已保存到云端，本地缓存未更新' : '已保存');
    };
    setSaving(true);
    pending.current = work();
    try { await pending.current; } finally { pending.current = null; setSaving(false); }
  }, [syncSaved]);
  useLayoutEffect(() => dirty ? registerNoteSave(flush) : undefined, [dirty, flush]);
  useEffect(() => {
    if (!dirty || error) return;
    const timer = window.setTimeout(() => { void flush().catch(() => {}); }, 700);
    const saveOnHide = () => {
      if (document.visibilityState === 'hidden') void flush().catch(() => {});
    };
    if (isNativePlatform()) document.addEventListener('visibilitychange', saveOnHide);
    return () => {
      window.clearTimeout(timer);
      document.removeEventListener('visibilitychange', saveOnHide);
    };
  }, [note, dirty, error, flush]);
  useEffect(() => {
    const protect = (event: BeforeUnloadEvent) => {
      if (pending.current || (current.current && JSON.stringify(noteDraft(current.current)) !== saved.current)) { event.preventDefault(); event.returnValue = ''; }
    };
    window.addEventListener('beforeunload', protect);
    return () => window.removeEventListener('beforeunload', protect);
  }, []);
  return { note, documentKey, dirty, status, error: t(error), load, change, flush, syncSaved };
}
