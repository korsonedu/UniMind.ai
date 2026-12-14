import api from '@/lib/api';
import { hasInstanceLocalCodex } from '@/lib/llmConfig';
import type { BlockResourceItem, BlockResourcePayload, BlockResourcesResponse, BlockQuizMode, BlockAssessmentResponse } from '@/types/knowledgeBuilder';
import type { BuildArchetype, BuildSummary, KnowledgeTreeBuildDetail, IntakeRequestPayload, IntakeResponsePayload } from '@/types/knowledgeBuilder';
import type { KnowledgeBuildAnchors, LearnerSignal, LearnerSignalReport, LearningBlock } from '@/types/knowledgeBuilder';
import type { BuildRetention, GraphRechargeAnswerResult, GraphRechargePrepareResult } from '@/types/knowledgeBuilder';
import type { AssetTrack, BlockResourceUpdatePayload, BlockResourceVotePayload, TreeAutoDiscoverResponse, TreePublicAssetImportPayload, TreePublicAssetsResponse } from '@/types/knowledgeBuilder';
import type { AtomDifficultyInfo, AtomMicroLessonResponse, CreateTreeSourcePayload, EnsureBlockProjectResponse, LearnerLevel, MicroLessonStyle, SourceAlignmentItem, SourceCoverageSummary, TreeAtomPoint, TreeSourceAlignResponse, TreeSourceItem, TreeSourcesListResponse } from '@/types/knowledgeBuilder';

export const KNOWLEDGE_MICRO_LESSONS_ENABLED = false;

function localStructuredRequestConfig(timeout = 250_000) {
  // The synchronous endpoint can perform two structured model attempts.
  return hasInstanceLocalCodex() ? { timeout } : undefined;
}

export function inferAtomDifficultyTier(
  atom: Pick<TreeAtomPoint, 'goal_type' | 'cognitive_level' | 'granularity_minutes' | 'difficulty_tier' | 'difficulty_label'>
): AtomDifficultyInfo {
  if (atom.difficulty_tier === 'L3') {
    return { tier: 'L3', label: atom.difficulty_label || '硬核攻坚', shortLabel: '攻坚' };
  }
  if (atom.difficulty_tier === 'L1') {
    return { tier: 'L1', label: atom.difficulty_label || '基础速通', shortLabel: '基础' };
  }
  if (atom.difficulty_tier === 'L2') {
    return { tier: 'L2', label: atom.difficulty_label || '机制辨析', shortLabel: '辨析' };
  }
  const goalType = (atom.goal_type || '').trim();
  const cog = (atom.cognitive_level || '').trim();
  const mins = Number(atom.granularity_minutes || 4);
  if (
    goalType === '实操计算' ||
    goalType === '综合应用' ||
    cog === '评价' ||
    cog === '创造' ||
    (mins >= 6 && cog === '分析' && goalType !== '概念辨析')
  ) {
    return { tier: 'L3', label: '硬核攻坚', shortLabel: '攻坚' };
  }
  if ((cog === '记忆' || cog === '理解') && (!goalType || goalType === '概念辨析' || goalType === '概念')) {
    return { tier: 'L1', label: '基础速通', shortLabel: '基础' };
  }
  return { tier: 'L2', label: '机制辨析', shortLabel: '辨析' };
}

export function resolvePublicAssetLink(url: string, locator?: string): string | undefined {
  const internal = /^\/courses(?:\/|[?#]|$)/.test(url);
  if (!internal && !/^https:\/\//i.test(url)) return undefined;
  let link: URL;
  try {
    link = new URL(url, 'https://unimind.invalid');
  } catch {
    return undefined;
  }
  if (link.protocol !== 'https:' || (internal && !/^\/courses(?:\/|$)/.test(link.pathname))) return undefined;
  if (!locator?.trim()) return url;

  const host = link.hostname.toLowerCase();
  const bilibili = host === 'bilibili.com' || host.endsWith('.bilibili.com');
  const youtube = host === 'youtu.be' || host === 'youtube.com' || host.endsWith('.youtube.com');
  const episode = locator.match(/(?:\bP\s*|第\s*)(\d+)\s*(?:P|集|讲|章)?/i);
  const timestamp = locator.match(/(?:^|[^\d])(?:(\d+):)?(\d{1,2}):([0-5]\d)(?!\d)/);
  const anchor = locator.match(/#(.+)$/);
  if (bilibili && episode) link.searchParams.set('p', episode[1]);
  if ((bilibili || youtube) && timestamp) {
    const seconds = Number(timestamp[1] ?? 0) * 3600 + Number(timestamp[2]) * 60 + Number(timestamp[3]);
    link.searchParams.set('t', String(seconds));
  }
  if (anchor) link.hash = anchor[1];
  return internal ? `${link.pathname}${link.search}${link.hash}` : link.href;
}

export async function listKnowledgeBuilds(signal?: AbortSignal): Promise<BuildSummary[]> {
  const { data } = await api.get<BuildSummary[]>('/knowledge-builder/', { signal });
  return data;
}

export async function getKnowledgeBuildDetail(buildId: string, signal?: AbortSignal): Promise<KnowledgeTreeBuildDetail> {
  const { data } = await api.get<KnowledgeTreeBuildDetail>(`/knowledge-builder/${encodeURIComponent(buildId)}/`, { signal });
  return data;
}

export async function getBuildRetention(buildId: string, signal?: AbortSignal): Promise<BuildRetention> {
  const { data } = await api.get<BuildRetention>(`/knowledge-builder/${encodeURIComponent(buildId)}/retention/`, { signal });
  return data;
}

export async function prepareGraphRecharge(buildId: string, blockIds?: number[]): Promise<GraphRechargePrepareResult> {
  const { data } = await api.post<GraphRechargePrepareResult>(
    `/knowledge-builder/${encodeURIComponent(buildId)}/recharge/`,
    { action: 'prepare', block_ids: blockIds },
  );
  return data;
}

export async function completeGraphRecharge(
  buildId: string, blockId: number, answer: { passed: boolean } | { review_id: number; choice_index: number },
): Promise<GraphRechargeAnswerResult> {
  const { data } = await api.post<GraphRechargeAnswerResult>(
    `/knowledge-builder/${encodeURIComponent(buildId)}/recharge/`,
    { action: 'complete', block_id: blockId, ...answer },
  );
  return data;
}

export async function getKnowledgeBuildStatus(buildId: string, signal?: AbortSignal): Promise<BuildSummary> {
  const { data } = await api.get<BuildSummary>(`/knowledge-builder/${encodeURIComponent(buildId)}/status/`, { signal });
  return data;
}

export async function createKnowledgeBuild(payload: KnowledgeBuildAnchors & { subject: string; archetype?: BuildArchetype; requirements?: Record<string, unknown> }): Promise<BuildSummary> {
  const { data } = await api.post<BuildSummary>('/knowledge-builder/', payload);
  return data;
}

export async function resumeKnowledgeBuild(buildId: string): Promise<BuildSummary> {
  const { data } = await api.post<BuildSummary>(`/knowledge-builder/${encodeURIComponent(buildId)}/resume/`);
  return data;
}

export async function cancelKnowledgeBuild(buildId: string): Promise<BuildSummary> {
  const { data } = await api.post<BuildSummary>(`/knowledge-builder/${encodeURIComponent(buildId)}/cancel/`);
  return data;
}

export async function inquireKnowledgeRequirements(payload: IntakeRequestPayload): Promise<IntakeResponsePayload> {
  const config = localStructuredRequestConfig(490_000);
  const { data } = config
    ? await api.post<IntakeResponsePayload>('/knowledge-builder/intake/', payload, config)
    : await api.post<IntakeResponsePayload>('/knowledge-builder/intake/', payload);
  return data;
}

const blockPath = (buildId: string, blockId: number) => `/knowledge-builder/${encodeURIComponent(buildId)}/blocks/${blockId}`;

export async function prioritizeBlock(buildId: string, blockId: number): Promise<{ block: LearningBlock }> {
  const { data } = await api.post<{ block: LearningBlock }>(`${blockPath(buildId, blockId)}/prioritize/`);
  return data;
}

export async function reportLearnerSignal(buildId: string, payload: LearnerSignalReport): Promise<{ learner_signal: LearnerSignal }> {
  const { data } = await api.post<{ learner_signal: LearnerSignal }>(
    `/knowledge-builder/${encodeURIComponent(buildId)}/learner-signal/`,
    payload,
  );
  return data;
}

export async function adjustKnowledgeGraph(buildId: string, instruction: string, blockCode?: string): Promise<KnowledgeTreeBuildDetail> {
  const { data } = await api.post<KnowledgeTreeBuildDetail>(
    `/knowledge-builder/${encodeURIComponent(buildId)}/adjust/`,
    { instruction, ...(blockCode ? { block_code: blockCode } : {}) },
    { timeout: 180_000 },
  );
  return data;
}

export async function ensureBlockProject(
  buildId: string,
  blockId: number,
  payload?: { project_id?: number | null; atom_id?: number | null; assessment_only?: boolean }
): Promise<EnsureBlockProjectResponse> {
  const { data } = await api.post<EnsureBlockProjectResponse>(`${blockPath(buildId, blockId)}/resources/`, {
    action: 'ensure_project',
    ...(payload?.project_id ? { project_id: payload.project_id } : {}),
    ...(payload?.atom_id ? { atom_id: payload.atom_id } : {}),
    ...(payload?.assessment_only ? { assessment_only: true } : {}),
  });
  return data;
}

export async function getBlockResources(
  buildId: string,
  blockId: number,
  query?: string,
  options?: { includeCandidates?: boolean }
): Promise<BlockResourcesResponse> {
  const params: Record<string, string> = {};
  if (query !== undefined) params.query = query;
  if (options?.includeCandidates === false) params.include_candidates = '0';
  const { data } = await api.get<BlockResourcesResponse>(`${blockPath(buildId, blockId)}/resources/`, { params });
  return data;
}
export async function autoDiscoverBlockResources(
  buildId: string,
  blockId: number,
  atomId?: number | null
): Promise<{ mounted_count: number; resources: BlockResourceItem[] }> {
  const { data } = await api.post<{ mounted_count: number; resources: BlockResourceItem[] }>(
    `${blockPath(buildId, blockId)}/resources/`,
    { action: 'auto_discover', ...(atomId ? { atom_id: atomId } : {}) }
  );
  return data;
}
export async function listTreeSources(buildId: string, signal?: AbortSignal): Promise<TreeSourcesListResponse> {
  const { data } = await api.get<TreeSourcesListResponse>(`/knowledge-builder/${encodeURIComponent(buildId)}/sources/`, { signal });
  return data;
}
export async function createTreeSource(
  buildId: string,
  payload: CreateTreeSourcePayload
): Promise<{ source: TreeSourceItem; coverage: SourceCoverageSummary; alignment_result: { used_ai: boolean; created_count: number; coverage: SourceCoverageSummary } | null }> {
  const path = `/knowledge-builder/${encodeURIComponent(buildId)}/sources/`;
  const config = payload.auto_align ? localStructuredRequestConfig() : undefined;
  if (payload.file) {
    const form = new FormData();
    form.append('file', payload.file);
    form.append('source_kind', payload.source_kind);
    if (payload.title) form.append('title', payload.title);
    if (payload.is_primary !== undefined) form.append('is_primary', String(payload.is_primary));
    if (payload.auto_align !== undefined) form.append('auto_align', String(payload.auto_align));
    const { data } = await api.post(path, form, { ...config, headers: { 'Content-Type': 'multipart/form-data' } });
    return data;
  }
  const { file: _omit, ...jsonBody } = payload;
  void _omit;
  const { data } = await api.post(path, jsonBody, config);
  return data;
}
function treeSourcePath(buildId: string, sourceId: string): string {
  return `/knowledge-builder/${encodeURIComponent(buildId)}/sources/${encodeURIComponent(sourceId)}/`;
}
export async function deleteTreeSource(buildId: string, sourceId: string): Promise<void> {
  await api.delete(treeSourcePath(buildId, sourceId));
}
export async function alignTreeSource(buildId: string, sourceId: string): Promise<TreeSourceAlignResponse> {
  const { data } = await api.post<TreeSourceAlignResponse>(
    `${treeSourcePath(buildId, sourceId)}align/`,
    {},
    localStructuredRequestConfig(),
  );
  return data;
}
export async function updateSourceAlignment(
  buildId: string,
  sourceId: string,
  alignmentId: number,
  isVerified: boolean
): Promise<SourceAlignmentItem> {
  const { data } = await api.patch<SourceAlignmentItem>(
    `${treeSourcePath(buildId, sourceId)}alignments/${alignmentId}/`,
    { is_verified: isVerified }
  );
  return data;
}
export async function deleteSourceAlignment(buildId: string, sourceId: string, alignmentId: number): Promise<void> {
  await api.delete(`${treeSourcePath(buildId, sourceId)}alignments/${alignmentId}/`);
}

export function zenMicroLessonStyle(tree: KnowledgeTreeBuildDetail | undefined): MicroLessonStyle {
  return tree?.requirements.streaming_cold_start === true ? 'balanced' : 'intuition';
}

export function atomMicroLessonMutationKey(userId: number | undefined, buildId: string | undefined, atomId: number | undefined, level?: LearnerLevel, style: MicroLessonStyle = 'balanced') {
  return ['generate-knowledge-atom-micro-lesson', userId, buildId, atomId, level, style] as const;
}

export function atomMicroLessonQueryKey(userId: number | undefined, buildId: string | undefined, atomId: number | undefined, level?: LearnerLevel, style: MicroLessonStyle = 'balanced') {
  return ['knowledge-atom-micro-lesson', userId, buildId, atomId, level, style] as const;
}

export function readyAtomMicroLesson(lesson: AtomMicroLessonResponse | undefined) {
  if (!lesson?.exists || lesson.status === 'generating' || lesson.status === 'failed') return undefined;
  return lesson.hook_summary?.trim() || lesson.narration_script?.trim() || lesson.visuals?.length
    || atomMicroLessonStages(lesson) ? lesson : undefined;
}

export function atomMicroLessonStages(lesson: AtomMicroLessonResponse | undefined) {
  if (!lesson?.exists || lesson.status === 'generating' || lesson.status === 'failed') return undefined;
  if (lesson.schema_version !== 'v2' && lesson.schema_version !== 2) return undefined;
  return Array.isArray(lesson.stages) && lesson.stages.length ? lesson.stages : undefined;
}

export function hasAtomMicroLessonScaffold(lesson: AtomMicroLessonResponse | undefined) {
  const firstStage = atomMicroLessonStages(lesson)?.[0];
  if (lesson?.teaching_plan && lesson.learner_level === 'novice') {
    return !!firstStage && firstStage.kind !== 'custom_sandbox';
  }
  return !!firstStage && [
    'diagram_anatomy', 'step_trace', 'slot_builder', 'balance_sim', 'asset_sort', 'faded_derivation', 'feynman_skeleton',
  ].includes(firstStage.kind);
}

export function atomMicroLessonQuickCheck(lesson: AtomMicroLessonResponse | undefined) {
  const check = lesson?.quick_check;
  if (!check?.question?.trim() || !Array.isArray(check.options) || check.options.length < 2) return undefined;
  return check.options.some(option => option.key === check.answer) ? check : undefined;
}

export async function getAtomMicroLesson(
  buildId: string,
  atomId: number,
  signal?: AbortSignal,
  learnerLevel?: LearnerLevel,
  style: MicroLessonStyle = 'balanced',
  pollGeneration = false,
): Promise<AtomMicroLessonResponse> {
  const { data } = await api.get<AtomMicroLessonResponse>(
    `/knowledge-builder/${encodeURIComponent(buildId)}/atoms/${atomId}/micro-lesson/`,
    { signal, params: { learner_level: learnerLevel, style, ...(pollGeneration && { poll_generation: true }) } }
  );
  return data;
}
export async function generateAtomMicroLesson(
  buildId: string,
  atomId: number,
  payload?: { regenerate?: boolean; restart?: boolean; style?: MicroLessonStyle; learner_level?: LearnerLevel }
): Promise<AtomMicroLessonResponse> {
  const { data } = await api.post<AtomMicroLessonResponse>(
    `/knowledge-builder/${encodeURIComponent(buildId)}/atoms/${atomId}/micro-lesson/`,
    {
      regenerate: payload?.regenerate ?? false,
      ...(payload?.restart && { restart: true }),
      style: payload?.style ?? 'balanced',
      learner_level: payload?.learner_level,
    },
    localStructuredRequestConfig() ?? { timeout: 75_000 },
  );
  return data;
}
export async function getTreePublicAssets(buildId: string, signal?: AbortSignal): Promise<TreePublicAssetsResponse> {
  const { data } = await api.get<TreePublicAssetsResponse>(`/knowledge-builder/${encodeURIComponent(buildId)}/public-assets/`, { signal });
  return data;
}
export async function autoDiscoverTreePublicAssets(buildId: string): Promise<TreeAutoDiscoverResponse> {
  const { data } = await api.post<TreeAutoDiscoverResponse>(`/knowledge-builder/${encodeURIComponent(buildId)}/public-assets/`, { action: 'auto_discover' });
  return data;
}
export async function importTreePublicAsset(buildId: string, payload: TreePublicAssetImportPayload): Promise<{ mounted_count: number; asset_track: AssetTrack; resources: BlockResourceItem[] }> {
  const { data } = await api.post<{ mounted_count: number; asset_track: AssetTrack; resources: BlockResourceItem[] }>(`/knowledge-builder/${encodeURIComponent(buildId)}/public-assets/`, payload);
  return data;
}
export async function updateBlockResource(buildId: string, blockId: number, payload: BlockResourceUpdatePayload): Promise<BlockResourceItem> {
  const { data } = await api.patch<BlockResourceItem>(`${blockPath(buildId, blockId)}/resources/`, payload);
  return data;
}
export async function attachBlockResource(buildId: string, blockId: number, payload: BlockResourcePayload): Promise<BlockResourceItem> {
  const { data } = await api.post<BlockResourceItem>(`${blockPath(buildId, blockId)}/resources/`, payload);
  return data;
}
export async function voteBlockResource(buildId: string, blockId: number, resourceId: number, vote: 1 | -1 | 0, dismiss?: boolean): Promise<BlockResourceItem> {
  const payload: BlockResourceVotePayload = { action: 'vote', resource_id: resourceId, vote, ...(dismiss ? { dismiss: true } : {}) };
  const { data } = await api.post<BlockResourceItem>(`${blockPath(buildId, blockId)}/resources/`, payload);
  return data;
}
export async function deleteBlockResource(buildId: string, blockId: number, resourceId: number): Promise<void> {
  await api.delete(`${blockPath(buildId, blockId)}/resources/`, { data: { resource_id: resourceId } });
}
export async function blockAssessment(buildId: string, blockId: number, payload: { project_id: number; action: 'read' | 'generate'; mode?: BlockQuizMode; retest?: boolean }): Promise<BlockAssessmentResponse> {
  const { data } = await api.post<BlockAssessmentResponse>(`${blockPath(buildId, blockId)}/quiz/`, payload);
  return data;
}
export async function attachBlockResourceToProject(buildId: string, blockId: number, projectId: number, resourceId: number): Promise<{ notice: string }> {
  const { data } = await api.post(`${blockPath(buildId, blockId)}/resources/`, { action: 'attach_project', project_id: projectId, resource_id: resourceId });
  return data;
}
