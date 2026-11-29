import api from '@/lib/api';
import type {
  CreateMotherTreePayload, GraftMotherTreePayload, GraftMotherTreeResponse, ProjectMotherTreeSummary,
} from '@/types/motherTree';

const motherTreesPath = '/knowledge-builder/';
const motherTreePath = (buildId: string) => `${motherTreesPath}${encodeURIComponent(buildId)}/`;

function requireProjectSources(tree: ProjectMotherTreeSummary): ProjectMotherTreeSummary {
  if (!Array.isArray(tree?.source_ids)) throw new Error('知识母树接口缺少资料列表。');
  return tree;
}

export async function listMotherTrees(projectId: string | number, signal?: AbortSignal): Promise<ProjectMotherTreeSummary[]> {
  const { data } = await api.get<ProjectMotherTreeSummary[]>(motherTreesPath, { params: { project: projectId }, signal });
  if (!Array.isArray(data)) throw new Error('知识母树列表格式无效。');
  return data.map(requireProjectSources);
}

export async function createMotherTree(payload: CreateMotherTreePayload, signal?: AbortSignal): Promise<ProjectMotherTreeSummary> {
  const { data } = await api.post<ProjectMotherTreeSummary>(motherTreesPath, payload, { signal });
  return requireProjectSources(data);
}

export async function getMotherTreeStatus(buildId: string, signal?: AbortSignal): Promise<ProjectMotherTreeSummary> {
  const { data } = await api.get<ProjectMotherTreeSummary>(`${motherTreePath(buildId)}status/`, { signal });
  return requireProjectSources(data);
}

export async function resumeMotherTree(buildId: string, signal?: AbortSignal): Promise<ProjectMotherTreeSummary> {
  const { data } = await api.post<ProjectMotherTreeSummary>(`${motherTreePath(buildId)}resume/`, undefined, { signal });
  return requireProjectSources(data);
}

export async function graftMotherTree(buildId: string, payload: GraftMotherTreePayload, signal?: AbortSignal): Promise<GraftMotherTreeResponse> {
  const { data } = await api.post<GraftMotherTreeResponse>(`${motherTreePath(buildId)}graft/`, payload, { signal, timeout: 180_000 });
  return data;
}
