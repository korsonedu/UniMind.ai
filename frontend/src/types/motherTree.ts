import type { BuildArchetype, BuildSummary, KnowledgeBuildAnchors } from '@/types/knowledgeBuilder';

export type MotherTreeTrackPreference = 'auto' | 'fast' | 'full';
export type { MotherTreeBuildTrack, MotherTreeGroundingMode } from '@/types/knowledgeBuilder';

export type ProjectMotherTreeSummary = BuildSummary;

export interface CreateMotherTreePayload extends KnowledgeBuildAnchors {
  subject?: string;
  project_id?: string | number;
  source_ids?: string[];
  build_track?: MotherTreeTrackPreference;
  archetype?: BuildArchetype;
  requirements?: Record<string, unknown>;
}

export interface GraftMotherTreePayload {
  source_ids: string[];
}

export interface GraftMotherTreeResponse {
  build_id: string;
  status: 'COMPLETED';
  matched_atoms_count: number;
  grafted_atoms_count: number;
  grafted_blocks_count: number;
  updated_source_ids: string[];
}
