import { t, useLocale } from '@/i18n';
import { useCallback, useEffect, useState, type Dispatch, type SetStateAction } from 'react';
import { toast } from 'sonner';
import api from '@/lib/api';
import { formatApiErrorToast } from '@/lib/apiError';
import { uploadWorkbenchSources } from '@/lib/workbenchApi';
import type { ConversationSession } from './useAgentConversation';

export interface ProjectSection { id: number; name: string; }
export interface ConversationProject { id: number; is_archived?: boolean; name: string; instructions: string; section_id: number | null; has_knowledge_graph?: boolean; }
export interface ConversationProjectControls {
  projects: ConversationProject[];
  sections: ProjectSection[];
  projectId: number | null;
  open: (id: number) => void;
  pending: boolean;
  uploadProgress: number | null;
  error: boolean;
  reload: () => void;
  create: (name: string, instructions: string, planning: boolean, files: File[], sectionId?: number, conversationId?: string, folder?: boolean) => Promise<boolean>;
  update: (id: number, name: string, instructions: string) => Promise<boolean>;
  archive: (id: number, archived: boolean) => Promise<boolean>;
  remove: (id: number) => Promise<boolean>;
  saveSection: (name: string, id?: number) => Promise<boolean>;
  removeSection: (id: number) => Promise<boolean>;
  moveProject: (id: number, sectionId: number | null) => Promise<boolean>;
}

export function useConversationProjects(enabled: boolean, projectId: number | null, setProjectId: Dispatch<SetStateAction<number | null>>, setSessions: Dispatch<SetStateAction<ConversationSession[]>>, openProject: (id: number, conversationId?: string, draft?: string) => Promise<void>, hasGraph?: boolean): ConversationProjectControls {
  useLocale();
  const [projects, setProjects] = useState<ConversationProject[]>([]);
  const [sections, setSections] = useState<ProjectSection[]>([]);
  const [pending, setPending] = useState(false);
  const [uploadProgress, setUploadProgress] = useState<number | null>(null);
  const [error, setError] = useState(false);
  const reload = useCallback(() => Promise.all([
    api.get<ConversationProject[]>('/ai/projects/'),
    api.get<ProjectSection[]>('/ai/project-sections/'),
  ]).then(([projectList, sectionList]) => {
    setProjects(projectList.data);
    setSections(sectionList.data);
    setError(false);
  }).catch(() => { setError(true); }), []);
  useEffect(() => { if (enabled) void reload(); }, [enabled, reload]);
  const current = projects.find(project => project.id === projectId);
  if (current && hasGraph !== undefined && !!current.has_knowledge_graph !== hasGraph) {
    setProjects(projects.map(row => row.id === current.id ? { ...row, has_knowledge_graph: hasGraph } : row));
  }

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

  const mutate = async (action: () => Promise<void>, errorMessage: string) => {
    if (pending) return false;
    setPending(true);
    try {
      await action();
      return true;
    } catch { toast.error(errorMessage); return false; }
    finally { setPending(false); }
  };
  const patchProject = (id: number, patch: Partial<Pick<ConversationProject, 'name' | 'instructions' | 'section_id' | 'is_archived'>>) => mutate(async () => {
    const { data } = await api.patch<ConversationProject>(`/ai/projects/${id}/`, patch);
    setProjects(previous => previous.map(project => project.id === id ? data : project));
    if ('is_archived' in patch) setSessions(rows => rows.map(row =>
      row.projectId === id ? { ...row, projectArchived: data.is_archived } : row));
  }, t('项目保存失败，请重试'));

  return {
    projects, sections, projectId, pending, uploadProgress, error, reload, open: id => { void openProject(id); },
    create: async (name, instructions, planning, files, sectionId, conversationId, folder) => {
      if (!name.trim()) return false;
      return mutate(async () => {
        const { data } = await api.post<ConversationProject>('/ai/projects/', {
          name: name.trim(), instructions: instructions.trim(), planning_enabled: planning, section_id: sectionId, conversation_id: conversationId,
        });
        setProjects(previous => [...previous, data]);
        if (files.length) await uploadFiles(data.id, files);
        if (folder) {
          try { await window.unimindDesktop?.projectFiles?.({ projectId: data.id, action: 'choose' }); }
          catch { toast.error(t('项目已创建，文件夹关联失败，可在项目设置中重试。')); }
        }
        await openProject(data.id, conversationId);
      }, t('项目保存失败，请重试'));
    },
    update: async (id, name, instructions) => {
      if (!name.trim()) return false;
      return patchProject(id, { name: name.trim(), instructions: instructions.trim() });
    },
    archive: (id, archived) => patchProject(id, { is_archived: archived }),
    moveProject: (id, sectionId) => patchProject(id, { section_id: sectionId }),
    remove: id => mutate(async () => {
      await api.delete(`/ai/projects/${id}/`);
      setProjects(previous => previous.filter(project => project.id !== id));
      setSessions(previous => previous.filter(session => session.projectId !== id));
      setProjectId(previous => previous === id ? null : previous);
      toast.success(t('项目及其中的对话已删除'));
    }, t('项目删除失败，请重试')),
    saveSection: (name, id) => mutate(async () => {
      const payload = { name: name.trim() };
      const { data } = id === undefined
        ? await api.post<ProjectSection>('/ai/project-sections/', payload)
        : await api.patch<ProjectSection>(`/ai/project-sections/${id}/`, payload);
      setSections(previous => id === undefined ? [...previous, data] : previous.map(section => section.id === id ? data : section));
    }, t('分区保存失败，请重试')),
    removeSection: id => mutate(async () => {
      await api.delete(`/ai/project-sections/${id}/`);
      setSections(previous => previous.filter(section => section.id !== id));
      setProjects(previous => previous.map(project => project.section_id === id ? { ...project, section_id: null } : project));
    }, t('分区删除失败，请重试')),
  };
}
