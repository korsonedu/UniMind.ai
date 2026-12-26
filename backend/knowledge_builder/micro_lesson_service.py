"""Check access to sources used by historical learning evidence."""
from django.db.models import F, Q

from .models import BlockStepAtom, KnowledgeTreeBuild, SourceAlignment, TreeAtomPoint
from .source_alignment import alignment_chunk, build_alignments


def cached_citations_visible(citations: list[dict], alignments: list[SourceAlignment]) -> bool:
    current_evidence = {
        (row.pk, str(row.project_source_id), row.source_chunk_id) for row in alignments
        if row.source_chunk_id is None or alignment_chunk(row) is not None
    }
    return isinstance(citations, list) and all(
        isinstance(citation, dict)
        and (citation.get('alignment_id'), str(citation.get('source_id')), citation.get('source_chunk_id')) in current_evidence
        for citation in citations
    )


def collect_atom_alignments(build: KnowledgeTreeBuild, atom: TreeAtomPoint) -> list[SourceAlignment]:
    """Include still-visible block citations even when direct atom alignments exist."""
    assigned_block = BlockStepAtom.objects.filter(atom=atom, step__block__build=build).values('step__block_id')
    return list(build_alignments(build).filter(
        Q(atom=atom) | Q(atom__isnull=True, block_id__in=assigned_block),
        Q(source_chunk__isnull=True) | Q(source_chunk__source_id=F('project_source_id')),
    ))
