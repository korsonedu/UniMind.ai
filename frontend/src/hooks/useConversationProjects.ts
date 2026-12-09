import { t, useLocale } from '@/i18n';
import { useCallback, useEffect, useState, type Dispatch, type SetStateAction } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { toast } from 'sonner';
import api from '@/lib/api';
import { learningKey } from '@/lib/projectLearning';
import { isPersonalWorkspace } from '@/lib/workbenchMode';
import { useAuthStore } from '@/store/useAuthStore';
import type { ConversationSession } from './useAgentConversation';

export interface ConversationProject { id: number; name: string; instructions: string; }
export interface ConversationProjectControls {
  projects: ConversationProject[];
  projectId: number | null;
  open: (id: number) => void;
  pending: boolean;
  error: boolean;
  reload: () => void;
  create: (name: string, instructions: string, planning: boolean) => Promise<boolean>;
  update: (id: number, name: string, instructions: string) => Promise<boolean>;
  remove: (id: number) => Promise<boolean>;
}

export function useConversationProjects(enabled: boolean, projectId: number | null, setProjectId: Dispatch<SetStateAction<number | null>>, setSessions: Dispatch<SetStateAction<ConversationSession[]>>, openProject: (id: number, conversationId?: string, draft?: string) => Promise<void>): ConversationProjectControls {
  useLocale();
  const queryClient = useQueryClient();
  const userId = useAuthStore(state => state.user?.id);
  const [projects, setProjects] = useState<ConversationProject[]>([]);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState(false);
  const reload = useCallback(() => {

    return api.get<ConversationProject[]>('/ai/projects/').then((response) => {
      setProjects(response.data);
      setError(false);
    })
      .catch(() => { setError(true); });
  }, []);
  useEffect(() => { if (enabled) void reload(); }, [enabled, reload]);

  const save = async (name: string, instructions: string, id?: number, planning = false) => {
    if (pending || !name.trim()) return false;
    setPending(true);
    try {
      const response = id === undefined
        ? await api.post<ConversationProject>('/ai/projects/', { name: name.trim(), instructions: instructions.trim(), planning_enabled: planning })
        : await api.patch<ConversationProject>(`/ai/projects/${id}/`, { name: name.trim(), instructions: instructions.trim() });
      setProjects(previous => id === undefined ? [...previous, response.data] : previous.map(project => project.id === id ? response.data : project));
      if (id === undefined) await openProject(response.data.id, undefined, isPersonalWorkspace() ? undefined : instructions.trim());
      else if (isPersonalWorkspace()) void queryClient.invalidateQueries({ queryKey: learningKey(userId, id) });
      return true;
    } catch { toast.error(t('项目保存失败，请重试')); return false; }
    finally { setPending(false); }
  };
  return {
    projects, projectId, pending, error, reload, open: id => { void openProject(id); },
    create: (name, instructions, planning) => save(name, instructions, undefined, planning), update: (id, name, instructions) => save(name, instructions, id),
    remove: async id => {
      if (pending) return false;
      setPending(true);
      try {
        await api.delete(`/ai/projects/${id}/`);
        setProjects(previous => previous.filter(project => project.id !== id));
        setSessions(previous => previous.filter(session => session.projectId !== id));
        setProjectId(previous => previous === id ? null : previous);
        toast.success(t('项目及其中的对话已删除'));
        return true;
      } catch { toast.error(t('项目删除失败，请重试')); return false; }
      finally { setPending(false); }
    },
  };
}
