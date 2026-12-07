import type { SourceAlignmentItem } from '@/types/knowledgeBuilder';

export function uniqueBlockSourceAlignments(alignments: readonly SourceAlignmentItem[]): SourceAlignmentItem[] {
  const bySlice = new Map<string | number, SourceAlignmentItem>();
  for (const alignment of alignments) {
    const key = alignment.source_chunk_id == null
      ? alignment.id
      : `${alignment.project_source_id}:${alignment.source_chunk_id}`;
    if (!bySlice.has(key)) bySlice.set(key, alignment);
  }
  return [...bySlice.values()];
}

export function getBlockStudySourceScope(
  alignments: readonly SourceAlignmentItem[], atomId: number | undefined, includeBlockFallback: boolean,
) {
  const focused = atomId === undefined ? alignments : alignments.filter(item => item.atom === null || item.atom === atomId);
  const blockFallback = includeBlockFallback && focused.length === 0 && alignments.length > 0;
  return { alignments: uniqueBlockSourceAlignments(blockFallback ? alignments : focused), blockFallback };
}
