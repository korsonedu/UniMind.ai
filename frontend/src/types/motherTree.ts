import type { BuildStats, BuildSummary } from '@/types/knowledgeBuilder';

export type MotherTreeTrackPreference = 'auto' | 'fast' | 'full';
export type MotherTreeBuildTrack = 'fast' | 'full' | 'ungrounded' | 'canonical';
export type MotherTreeGroundingMode = 'source_grounded' | 'ungrounded' | 'canonical_import';

export interface ProjectMotherTreeSummary extends Pick<BuildSummary,
  'id' | 'subject' | 'status' | 'current_stage' | 'error_message' | 'created_at' | 'completed_at' | 'can_resume'
> {
  build_track: MotherTreeBuildTrack;
  grounding_mode: MotherTreeGroundingMode;
  source_ids: string[];
  stats: Pick<BuildStats, 'atom_count' | 'block_count' | 'layer_count'>;
}

export interface CreateMotherTreePayload {
  subject: string;
  project_id: string | number;
  source_ids: string[];
  build_track?: MotherTreeTrackPreference;
  requirements?: Record<string, unknown>;
}

export interface GraftMotherTreePayload {
  source_ids: string[];
}

export interface MotherTreeGraftResult {
  build_id: string;
  status: string;
  matched_atoms_count?: number;
  grafted_atoms_count?: number;
  grafted_blocks_count?: number;
  updated_source_ids?: string[];
}
