import { t, useLocale } from '@/i18n';
import { useCallback, useEffect, useState, type Dispatch, type SetStateAction } from 'react';
import { toast } from 'sonner';
import api from '@/lib/api';
import { formatApiErrorToast } from '@/lib/apiError';
import { uploadWorkbenchSources } from '@/lib/workbenchApi';
import type { ConversationSession } from './useAgentConversation';

export interface ConversationProject { id: number; name: string; instructions: string; }
export interface ConversationProjectControls {
  projects: ConversationProject[];
  projectId: number | null;
  open: (id: number) => void;
  pending: boolean;
  uploadProgress: number | null;
  error: boolean;
  reload: () => void;
  create: (name: string, instructions: string, planning: boolean, files: File[]) => Promise<boolean>;
  update: (id: number, name: string, instructions: string) => Promise<boolean>;
  remove: (id: number) => Promise<boolean>;
}

export function useConversationProjects(enabled: boolean, projectId: number | null, setProjectId: Dispatch<SetStateAction<number | null>>, setSessions: Dispatch<SetStateAction<ConversationSession[]>>, openProject: (id: number, conversationId?: string, draft?: string) => Promise<void>): ConversationProjectControls {
  useLocale();
  const [projects, setProjects] = useState<ConversationProject[]>([]);
  const [pending, setPending] = useState(false);
  const [uploadProgress, setUploadProgress] = useState<number | null>(null);
  const [error, setError] = useState(false);
  const reload = useCallback(() => {

    return api.get<ConversationProject[]>('/ai/projects/').then((response) => {
      setProjects(response.data);
      setError(false);
    })
      .catch(() => { setError(true); });
  }, []);
  useEffect(() => { if (enabled) void reload(); }, [enabled, reload]);

  const uploadFiles = async (id: number, files: File[]) => {
    setUploadProgress(0);
    try {
      const sources = await uploadWorkbenchSources(id, files, setUploadProgress);
      const failed = sources.find(source => source.status === 'failed');
      if (failed) toast.error(t('项目已创建，部分资料处理失败，请在「资料源」中查看。'), { description: failed.error_message });
    } catch (error) {
      toast.error(t('项目已创建，资料上传失败，请在「资料源」中重新上传。'), { description: formatApiErrorToast(error) });
    } finally {
      setUploadProgress(null);
    }
  };

  const save = async (name: string, instructions: string, id?: number, planning = false, files?: File[]) => {
    if (pending || !name.trim()) return false;
    setPending(true);
    try {
      const response = id === undefined
        ? await api.post<ConversationProject>('/ai/projects/', { name: name.trim(), instructions: instructions.trim(), planning_enabled: planning })
        : await api.patch<ConversationProject>(`/ai/projects/${id}/`, { name: name.trim(), instructions: instructions.trim() });
      setProjects(previous => id === undefined ? [...previous, response.data] : previous.map(project => project.id === id ? response.data : project));
      if (id === undefined) {
        if (files?.length) await uploadFiles(response.data.id, files);
        await openProject(response.data.id, undefined, instructions.trim());
      }
      return true;
    } catch { toast.error(t('项目保存失败，请重试')); return false; }
    finally { setPending(false); }
  };
  return {
    projects, projectId, pending, uploadProgress, error, reload, open: id => { void openProject(id); },
    create: (name, instructions, planning, files) => save(name, instructions, undefined, planning, files),
    update: (id, name, instructions) => save(name, instructions, id),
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
