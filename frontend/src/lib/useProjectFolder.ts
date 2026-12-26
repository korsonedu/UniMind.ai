import { useCallback, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { t } from '@/i18n';
import api from './api';
import { queryKeys } from './queryKeys';
import { useAuthStore } from '@/store/useAuthStore';
import type { ProjectSourceList } from '@/types/workbench';

const flights = new Map<string, Promise<void>>();

export function useProjectFolder(projectId: number, enabled = true) {
  const client = useQueryClient();
  const userId = useAuthStore(state => state.user?.id);
  const bridge = enabled ? window.unimindDesktop?.projectFiles : undefined;
  const linkDroppedFolder = bridge && window.unimindDesktop?.linkDroppedProjectFolder;
  const key = ['project-local-folder', userId, projectId];
  const { data: snapshot, error, refetch } = useQuery({
    queryKey: key, queryFn: () => bridge!({ projectId, action: 'list' }),
    enabled: Boolean(bridge && userId), retry: false, staleTime: Infinity,
  });
  const [syncing, setSyncing] = useState(false);
  const sync = useCallback(async (selected?: string) => {
    if (!bridge || !userId) return;
    const flightKey = `${userId}:${projectId}`;
    setSyncing(true);
    try {
      let flight = flights.get(flightKey);
      if (flight && selected) {
        await flight;
        flight = undefined;
      }
      if (!flight) {
        flight = (async () => {
          const snapshot = (await refetch({ throwOnError: true })).data;
          if (!snapshot) return;
          if (snapshot.unavailable) throw new Error(t('无法读取关联文件夹。'));
          const url = `/ai/projects/${projectId}/local-folder/`;
          const { data } = await api.get<ProjectSourceList>(`/ai/projects/${projectId}/sources/`);
          const prefix = `local:${snapshot.id}:`;
          const current = new Map(data.sources.filter(source => source.external_key.startsWith(prefix))
            .map(source => [source.external_key.slice(prefix.length), source]));
          const files = new Set<string>();
          try {
            for (const entry of snapshot.entries) {
              if (useAuthStore.getState().user?.id !== userId) return;
              if (!entry.key) continue;
              files.add(entry.key);
              if (!entry.revision) continue;
              if (selected ? entry.key !== selected : entry.media) continue;
              const previous = current.get(entry.key)?.metadata.local_revision;
              if (previous === entry.revision) continue;
              const bytes = await bridge({ projectId, action: 'readForSync', folderId: snapshot.id, path: entry.path, revision: entry.revision });
              const form = new FormData();
              form.set('action', 'upsert');
              if (entry.media) form.set('selected', '1');
              form.set('folder_id', snapshot.id);
              form.set('file_key', entry.key);
              form.set('revision', entry.revision);
              if (typeof previous === 'string') form.set('previous_revision', previous);
              form.set('file', new Blob([new Uint8Array(bytes).buffer]), entry.path.split('/').at(-1)!);
              if (useAuthStore.getState().user?.id !== userId) return;
              await api.post(url, form, { timeout: 30 * 60_000 });
            }
            if (selected) return;
            for (const [key, source] of current) {
              if (useAuthStore.getState().user?.id !== userId) return;
              if (files.has(key)) continue;
              await api.post(url, { action: 'remove', folder_id: snapshot.id, file_key: key, revision: source.metadata.local_revision });
            }
          } finally {
            await client.invalidateQueries({ queryKey: queryKeys.workbench.sources(projectId) });
          }
        })().finally(() => { flights.delete(flightKey); });
        flights.set(flightKey, flight);
      }
      await flight;
    } finally { setSyncing(false); }
  }, [bridge, projectId, client, userId, refetch]);

  return {
    enabled: Boolean(bridge && userId), snapshot, error, syncing, sync, refresh: refetch,
    canDrop: Boolean(linkDroppedFolder && userId),
    choose: async (dropped?: { file: File; folderId: string | null }) => {
      const next = dropped
        ? await linkDroppedFolder?.(projectId, dropped.file, dropped.folderId)
        : await bridge?.({ projectId, action: 'choose' });
      if (next) {
        await flights.get(`${userId}:${projectId}`)?.catch(() => {});
        client.setQueryData(key, next);
      }
      return next;
    },
    apply: async (folderId: string) => {
      if (!bridge) return;
      await flights.get(String(userId) + ':' + projectId)?.catch(() => {});
      client.setQueryData(key, await bridge({ projectId, action: 'apply', folderId }));
    },
    unlink: async () => {
      if (!snapshot || !bridge) return;
      await bridge({ projectId, action: 'unlink', folderId: snapshot.id });
      client.setQueryData(key, null);
      await client.invalidateQueries({ queryKey: queryKeys.workbench.sources(projectId) });
    },
    reveal: async (path: string) => {
      if (bridge && snapshot) await bridge({ projectId, action: 'reveal', folderId: snapshot.id, path });
    },
  };
}
