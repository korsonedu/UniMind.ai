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
