import { activeWorkspace, navigateToWorkspace } from '@/lib/activeWorkspace';
import { useQuery } from '@tanstack/react-query';
import axios from 'axios';
import api from '@/lib/api';
import { useAuthStore } from '@/store/useAuthStore';

export interface WorkspaceCourse {
  id: number; title: string; module: string; duration: string; filename: string;
  status: 'published' | 'draft' | 'processing' | 'failed';
  processing_status?: 'pending' | 'processing' | 'completed' | 'failed'; error_message?: string;
  transcript: string; knowledge: { name: string; children: string[] }[];
}
export interface WorkspaceInvite {
  role?: 'student' | 'teacher';
  id: number; code: string; name: string; courses: number[]; expires_at: string;
  service_ends_at: string; max_uses: number; used_count: number; active: boolean; enabled?: boolean; state_label?: string;
}
export interface WorkspaceMember {
  role?: 'student' | 'teacher';
  state?: 'disabled' | 'expired' | 'active' | 'paused';
  id: number; name: string; joined_at: string; service_ends_at: string;
  courses: number[]; active: boolean;
}
export interface JoinedWorkspace {
  id: number; name: string; description: string; role: 'admin' | 'student' | 'teacher'; is_current: boolean;
  joined_at: string; service_ends_at: string; service_active: boolean;
}
export interface WorkspaceSnapshot {
  available: boolean; demo?: boolean; role: 'admin' | 'student' | 'teacher' | null;
  enterprise?: { can_create: boolean; service_ends_at: string; max_students: number } | null;
  workspace: { id?: number; name: string; description: string; joined_at: string; service_ends_at: string; service_active?: boolean } | null;
  workspaces?: JoinedWorkspace[];
  departures?: { id: number; name: string; expires_on: string }[];
  courses: WorkspaceCourse[]; members: WorkspaceMember[]; invites: WorkspaceInvite[];
  usage: { label: string; used: number; limit: number | null; unit: string }[];
}
export interface InvitePreview { role?: 'student' | 'teacher'; name: string; service: string; courses: string[]; service_ends_at: string }
export const workspacePath = '/users/workspace/';
export const emptyWorkspace: WorkspaceSnapshot = { available: false, role: null, workspace: null, courses: [], members: [], invites: [], usage: [] };
export async function syncWorkspace(data: WorkspaceSnapshot) {
  const id = data.workspace?.id ?? null;
  await api.post(`${workspacePath}select/`, { workspace_id: id });
  navigateToWorkspace(id, '/xiaoyu');
}
export function useWorkspace() {
  const userId = useAuthStore(state => state.user?.id);
  return useQuery({ queryKey: ['workspace', userId], enabled: userId !== undefined, retry: false,
    refetchInterval: query => query.state.data?.courses.some(course => course.status === 'processing' ||
      course.processing_status === 'pending' || course.processing_status === 'processing') ? 5000 : false,
    queryFn: async (): Promise<WorkspaceSnapshot> => {
      try {
        const data: WorkspaceSnapshot = (await api.get(workspacePath)).data;
        if (!data.workspaces?.length && data.workspace?.id && data.role) {
          data.workspaces = [{ ...data.workspace, id: data.workspace.id, role: data.role,
            is_current: activeWorkspace() === String(data.workspace.id), service_active: data.workspace.service_active !== false }];
        }
        return data;
      }
      catch (error) {
        if (axios.isAxiosError(error) && [404, 410].includes(error.response?.status || 0)) return emptyWorkspace;
        throw error;
      }
    },
  });
}
export const serviceDate = (date: string) => date?.startsWith('9999-12-31') ? '长期有效' : date ? new Intl.DateTimeFormat('zh-CN', { year: 'numeric', month: 'long', day: 'numeric' }).format(new Date(date)) : '未设置';
