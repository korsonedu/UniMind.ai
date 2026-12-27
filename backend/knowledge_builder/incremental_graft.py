"""Attach new source evidence and expand existing knowledge blocks."""

from collections import Counter, defaultdict
from dataclasses import dataclass, replace
import re
import unicodedata

import numpy as np
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from ai_assistant.models import (
    Conversation, ConversationProject, LearningKnowledgeVersion, ProjectLearning,
    ProjectLearningEvent, ProjectLearningTask, ProjectSource,
)
from ai_assistant.services.ulr_config import ulr_enabled
from ai_engine.observability import observe_background
from users.workspaces.identity import learner_identity

from .archetypes import get_profile
from .block_internals import generate_block_internals, summarize_block
from .build_state import streaming_inputs
from .canonical_ir import load_and_validate_canonical_ir
from .exceptions import InvariantViolationError
from .graph_math import layers_for, normalize_embeddings
from .models import BlockEdge, KnowledgeTreeBuild, LearningBlock, TreeAtomPoint, TreeModule
from .llm_runtime import _call_with_transport_retry, _default_ask
from .scale import MAX_BLOCKS_HARD_CAP
from .source_corpus import SourceCorpus, source_preview
from .validators import validate_edges


MATCH_MIN_COSINE = 0.88
MATCH_MIN_LEXICAL = 0.30
MATCH_MIN_MARGIN = 0.06
_WORDS = re.compile(r"[a-z0-9]+|[\u3400-\u9fff]+")


@dataclass(frozen=True)
class GraftResult:
    """A portable tree snapshot and counts of the evidence/structure added.

    Modified blocks include changes to their block data or block-level links.
    """

    tree_ir: dict
    graft_diff: dict


def _cited_keys(atoms):
    return {key for atom in atoms for key in atom['evidence_chunk_keys']}


def ungrounded_sources(tree_ir, sources):
    """Select requested sources with no evidence attached to a published atom."""
    cited_keys = _cited_keys(tree_ir['atoms'])
    grounded_ids = {
        str(source['source_id']) for source in tree_ir['sources']
        if cited_keys.intersection(source['cite_keys'])
    }
    return [source for source in sources if str(source.pk) not in grounded_ids]


def _register_sources(sources, corpus, cited_keys):
    """Rebase snapshot-local S-numbers onto the existing registry by source ID."""
    by_id = {str(source["source_id"]): source for source in sources}
    next_alias = max((int(source["alias"][1:]) for source in sources), default=0) + 1
    pending = []
    for document in corpus.documents:
        if not document.chunks:
            continue
        source_id = str(document.source_id)
        if source_id not in by_id:
            source = document.to_ref_dict()
            source.update(alias=f"S{next_alias}", cite_keys=[])
            next_alias += 1
            sources.append(source)
            by_id[source_id] = source
        source = by_id[source_id]
        registered = set(source["cite_keys"])
        has_evidence = bool(registered & cited_keys)
        for chunk in document.chunks:
            key = f"{source['alias']}#C{chunk.chunk_index}"
            if not has_evidence or key not in registered:
                pending.append(replace(chunk, cite_key=key))
            if key not in registered:
                source["cite_keys"].append(key)
                registered.add(key)
    return pending


def _lexical_tokens(text):
    words = _WORDS.findall(unicodedata.normalize("NFKC", text).casefold())
    tokens = set()
    for word in words:
        if word.isascii() or len(word) == 1:
            tokens.add(word)
        else:
            tokens.update(word[index:index + 2] for index in range(len(word) - 1))
    return tokens


def _atom_text(atom):
    return " ".join([atom["name"], atom["goal_statement"], *atom["covered_concepts"]])


def _embed_texts(embed_fn, texts):
    if embed_fn is None:
        from .embedding_client import _default_batch_size, _request_batch

        size = _default_batch_size()
        vectors = np.concatenate([
            _request_batch(texts[start:start + size]) for start in range(0, len(texts), size)
        ])
    else:
        vectors = embed_fn(texts)
    matrix = normalize_embeddings(vectors)
    if len(matrix) != len(texts):
        raise InvariantViolationError("embedding response must match the number of texts")
    return matrix


def _alignment(atoms, chunks, embed_fn):
    atom_texts = [_atom_text(atom) for atom in atoms]
    chunk_texts = ["\n".join([*chunk.heading_path, chunk.content]) for chunk in chunks]
    vectors = _embed_texts(embed_fn, atom_texts + chunk_texts)
    atom_vectors = vectors[:len(atoms)]
    cosines = np.clip(vectors[len(atoms):] @ atom_vectors.T, -1, 1)
    atom_tokens = [_lexical_tokens(text) for text in atom_texts]
    for chunk, text, cosine in zip(chunks, chunk_texts, cosines, strict=True):
        terms = _lexical_tokens(text)
        lexical = np.array([
            len(terms & tokens) / len(tokens) if tokens else 0.0
            for tokens in atom_tokens
        ])
        scores = 0.72 * cosine + 0.28 * lexical
        peers = np.argsort(-scores, kind="stable")
        index = int(peers[0])
        margin = scores[index] - scores[peers[1]] if len(peers) > 1 else 1.0
        matched = (
            cosine[index] >= MATCH_MIN_COSINE and lexical[index] >= MATCH_MIN_LEXICAL
            and margin >= MATCH_MIN_MARGIN
        )
        yield chunk, index, matched, [int(peer) for peer in peers[:8]]


def _attach_evidence(atom, chunk):
    keys = atom["evidence_chunk_keys"]
    if "evidence_roles" in atom:
        atom["evidence_roles"].append({"cite_key": chunk.cite_key, "role": "primary"})
    keys.append(chunk.cite_key)
    if chunk.heading_path:
        paths = atom.setdefault("section_paths", [])
        path = {"source_alias": chunk.cite_key.split("#", 1)[0], "heading_path": list(chunk.heading_path)}
        if path not in paths:
            paths.append(path)
    atom["source_support_count"] = len({key.split("#", 1)[0] for key in keys})
    atom["grounding_mode"] = "source_grounded"


def _place_chunks(reply, blocks, modules, unmatched):
    new_blocks = {}
    for row in reply["new_blocks"]:
        code = row["code"]
        if code in blocks or code in new_blocks or row["module_code"] not in modules:
            raise InvariantViolationError(f"graft: invalid new block {code}")
        new_blocks[code] = dict(row)
    if len(blocks) + len(new_blocks) > MAX_BLOCKS_HARD_CAP:
        raise InvariantViolationError(f"graft: knowledge block count exceeds {MAX_BLOCKS_HARD_CAP}")

    assignments = defaultdict(list)
    seen = set()
    for row in reply["assignments"]:
        cite_key, block_code = row["cite_key"], row["block_code"]
        if (cite_key not in unmatched or cite_key in seen
                or (block_code and block_code not in blocks and block_code not in new_blocks)):
            raise InvariantViolationError(f"graft: invalid or duplicate chunk placement {cite_key} -> {block_code}")
        seen.add(cite_key)
        if block_code:
            assignments[block_code].append(unmatched[cite_key])
    if seen != unmatched.keys():
        raise InvariantViolationError("graft: assignments must cover every unmatched chunk exactly once")
    if new_blocks.keys() - assignments.keys():
        raise InvariantViolationError("graft: every new block needs assigned source material")
    return assignments, new_blocks


def _new_block_edges(rows, old_blocks, new_blocks):
    new_edges = []
    predecessors = defaultdict(list)
    pairs = set()
    for row in rows:
        source, target = row["from_block"], row["to_block"]
        pair = frozenset((source, target))
        if ((source not in old_blocks and source not in new_blocks) or target not in new_blocks
                or source == target or pair in pairs):
            raise InvariantViolationError(f"graft: invalid or duplicate block prerequisite {source} -> {target}")
        pairs.add(pair)
        predecessors[target].append(source)
        new_edges.append({**row, "edge_kind": "unidirectional", "is_retained": True})
    return new_edges, predecessors


def _reanchor_interfaces(interfaces, plans):
    positions = {
        code: step["step_index"]
        for plan in plans.values()
        for step in plan["steps"]
        for code in step["core_atoms"] + step["extension_atoms"]
    }
    for row in interfaces:
        row["target_step_index"] = positions[row["to_atom"]]


def _graft_edge_validator(atoms, edges, existing_codes, profile):
    outside_atoms = [atom for atom in atoms if atom['code'] not in existing_codes]
    outside_edges = [edge for edge in edges if not {edge['from_atom'], edge['to_atom']} <= existing_codes]
    # Canonical graph validation counts strong prerequisites across all blocks.
    canonical_profile = replace(profile, max_contrast_ratio=1.0)

    def validate(local_atoms, local_edges):
        return validate_edges([*outside_edges, *local_edges], [*outside_atoms, *local_atoms],
                              canonical_profile, strict_rules=True)

    return validate


def _graft_result(tree, *, added_evidence=0, added_atoms=0, added_blocks=(), adjusted_blocks=()):
    return GraftResult(
        tree.to_dict(),
        {
            "added_evidence_count": added_evidence,
            "added_atom_count": added_atoms,
            "added_blocks": sorted(added_blocks),
            "modified_blocks": sorted(set(adjusted_blocks) - set(added_blocks)),
        },
    )


def plan_and_apply_incremental_graft(
    existing_tree_ir, new_corpus: SourceCorpus, *, ask_fn=None, embed_fn=None, requirements=None,
) -> GraftResult:
    """Attach matching evidence, then plan and generate only blocks with unmatched material."""
    original = load_and_validate_canonical_ir(existing_tree_ir)
    tree = original.to_dict()
    pending = _register_sources(tree["sources"], new_corpus, _cited_keys(tree['atoms']))
    if not pending:
        return _graft_result(original)

    atoms, blocks, edges = tree["atoms"], tree["blocks"], tree["atom_edges"]
    atoms_by_code = {atom["code"]: atom for atom in atoms}
    existing_blocks = {block["code"]: block for block in blocks}
    modules = {module["code"]: module for module in tree["modules"]}
    membership = {atom: block["code"] for block in blocks for atom in block["atom_codes"]}
    block_modules = {
        code: block.get("module_code", atoms_by_code[block["atom_codes"][0]]["module_code"])
        for code, block in existing_blocks.items()
    }
    profile = get_profile(tree["archetype"])
    call = ask_fn or _default_ask
    context = {"subject": tree["subject"], "requirements": requirements or {}, "profile": profile.as_dict()}
    added_evidence = 0
    unmatched = {}
    chunk_summaries = []
    for chunk, index, matched, peers in _alignment(atoms, pending, embed_fn):
        if matched:
            _attach_evidence(atoms[index], chunk)
            added_evidence += 1
            continue
        unmatched[chunk.cite_key] = chunk
        candidates = [atoms[peer] for peer in peers]
        chunk_summaries.append({
            "cite_key": chunk.cite_key, "source_title": chunk.source_title,
            "heading_path": chunk.heading_path, "summary": chunk.content[:600],
            "nearby_atoms": [
                {"code": atom["code"], "name": atom["name"], "module_code": atom["module_code"],
                 "block_code": membership[atom["code"]]}
                for atom in candidates
            ],
        })
    if not unmatched:
        return _graft_result(load_and_validate_canonical_ir(tree), added_evidence=added_evidence)

    reply = call("incremental_graft", {
        **context, "chunks": chunk_summaries, "modules": tree["modules"],
        "existing_blocks": [
            {"code": code, "short_title": block["short_title"], "core_question": block["core_question"],
             "module_code": block_modules[code]}
            for code, block in existing_blocks.items()
        ],
        "remaining_blocks": MAX_BLOCKS_HARD_CAP - len(blocks),
    }, "knowledge_tree_block")
    assignments, new_blocks = _place_chunks(reply, existing_blocks, modules, unmatched)
    new_edges, predecessors = _new_block_edges(reply["block_edges"], existing_blocks, new_blocks)
    by_code = {**existing_blocks, **new_blocks}
    block_edges = tree["block_edges"]
    block_edges.extend(new_edges)
    retained = {index for index, edge in enumerate(block_edges) if edge["is_retained"]}
    layers, _ = layers_for(list(by_code), block_edges, retained)
    plans, interfaces = tree["plans"], tree["interfaces"]
    next_order = max(atom["order"] for atom in atoms) + 1
    added_atoms = 0
    if tree["track"] == "canonical":
        profile = replace(profile, max_contrast_ratio=1.0)

    def call_internals(name, payload):
        return _call_with_transport_retry(call, name, payload)

    def predecessor_summary(code):
        block = by_code[code]
        return summarize_block(block, plans[code], [atoms_by_code[atom] for atom in block["atom_codes"]])

    for code in sorted((code for code in by_code if code in assignments), key=layers.__getitem__):
        block = by_code[code]
        if code in new_blocks:
            block["is_entry_block"] = not predecessors[code]
            block_modules[code] = block["module_code"]
            blocks.append(block)
        module = modules[block_modules[code]]
        existing_codes = set(block.get("atom_codes", []))
        local_edges = [edge for edge in edges if {edge["from_atom"], edge["to_atom"]} <= existing_codes]
        result = generate_block_internals(
            call_internals, context, {**block, "module_code": module["code"]}, module["path"],
            [predecessor_summary(parent) for parent in predecessors[code]],
            assignments[code], profile,
            existing_atoms=[atoms_by_code[atom] for atom in block.get("atom_codes", [])],
            existing_atom_edges=local_edges,
            validate_global_edges=_graft_edge_validator(atoms, edges, existing_codes, profile),
        )
        block["atom_codes"] = [atom["code"] for atom in result["atoms"]]
        for atom in result["atoms"]:
            if atom["code"] in existing_codes:
                continue
            atom["order"] = next_order
            next_order += 1
            atoms.append(atom)
            atoms_by_code[atom["code"]] = atom
            added_atoms += 1
            added_evidence += len(atom["evidence_chunk_keys"])
        edges.extend(
            edge for edge in result["atom_edges"]
            if not {edge["from_atom"], edge["to_atom"]} <= existing_codes
        )
        plans[code] = result["plan"]
        interfaces.extend(result["interfaces"])
    _reanchor_interfaces(interfaces, plans)
    result = load_and_validate_canonical_ir(tree)
    before = {block["code"]: block for block in original.blocks}
    modified = {
        block["code"] for block in result.blocks
        if block["code"] in before and block != before[block["code"]]
    }
    modified.update(edge["from_block"] for edge in new_edges if edge["from_block"] in existing_blocks)
    return _graft_result(
        result, added_evidence=added_evidence, added_atoms=added_atoms,
        added_blocks=new_blocks, adjusted_blocks=modified,
    )


def _check_adjustable(build, user):
    if (build.created_by_id != user.pk
            or build.status not in (KnowledgeTreeBuild.Status.STREAMING, KnowledgeTreeBuild.Status.COMPLETED)):
        raise ValidationError('当前图谱无法调整。')
    if build.requires_ulr and not ulr_enabled():
        raise ValidationError('当前图谱需要恢复 ULR 后才能调整。')


def _protected_blocks(build, user, blocks, edges, *, lock=False):
    by_id = {block.pk: block.code for block in blocks.values()}
    protected_ids = set(Conversation.objects.filter(
        user=user, knowledge_block_id__in=by_id,
    ).values_list('knowledge_block_id', flat=True))

    versions = {
        version.pk: {node['id']: node.get('builder_block_ids', []) for node in version.snapshot['nodes']}
        for version in LearningKnowledgeVersion.objects.filter(
            knowledge_map__user=user, snapshot__builder__build_id=str(build.pk),
        )
    }
    states = ProjectLearning.objects.filter(
        project__user=user, plan__knowledge_path__version_id__in=versions,
    ).order_by('pk')
    if lock:
        states = states.select_for_update(of=('self',), no_key=True)
    for state in states:
        version_nodes = versions[state.plan['knowledge_path']['version_id']]
        progressed = set(ProjectLearningEvent.objects.filter(
            project_id=state.project_id, kind='progress',
        ).values_list('content__stage', flat=True))
        progressed.add(state.current_stage)
        for stage in state.plan.get('stages', []):
            if state.status == 'completed' or stage['id'] in progressed:
                for node_id in stage.get('knowledge_nodes', []):
                    protected_ids.update(version_nodes.get(node_id, []))
    protected_ids.update(ProjectLearningEvent.objects.filter(
        project__user=user, kind__in=('block_prepare', 'block_assessment'), content__block_id__in=by_id,
    ).values_list('content__block_id', flat=True))
    by_stage = {f'kb_stage_{pk}': pk for pk in by_id}
    protected_ids.update(by_stage[stage] for stage in ProjectLearningEvent.objects.filter(
        project__user=user, kind='progress', content__stage__in=by_stage,
    ).values_list('content__stage', flat=True))
    for version_id, node_id in ProjectLearningTask.objects.filter(
        project__user=user, knowledge_version_id__in=versions,
    ).values_list('knowledge_version_id', 'node_id').distinct():
        protected_ids.update(versions[version_id].get(node_id, []))

    # Earlier stages keep their definitions as well as their IDs.
    protected = {by_id[pk] for pk in protected_ids if pk in by_id}
    protected.update(block.code for block in blocks.values()
                     if block.is_entry_block or block.materialization_status == LearningBlock.MaterializationStatus.GENERATING)
    parents = defaultdict(set)
    for source, target in edges:
        parents[target].add(source)
    for code in tuple(protected):
        protected.update(_reachable(code, parents))
    return protected


def _reachable(code, edges):
    visited = set()
    pending = list(edges[code])
    while pending:
        current = pending.pop()
        if current not in visited:
            visited.add(current)
            pending.extend(edges[current] - visited)
    return visited


def _adjustment_plan(reply, blocks, edges, protected, module_codes):
    if reply.get('source_refs'):
        raise ValidationError('需要按本轮指定的资料生成新版。')
    removed = set(reply['remove_codes'])
    if removed - blocks.keys() or removed & protected:
        raise ValidationError('要替换的学习块已变化或正在使用，请调整其他分支。')
    additions = reply['new_blocks']
    if any(not row[field].strip() or '\0' in row[field] for row in additions for field in ('short_title', 'core_question')):
        raise ValidationError('新增学习块需要有效的标题和学习问题。')
    surviving = blocks.keys() - removed
    rename_rows = reply['rename_blocks']
    titles = {row['code']: row['short_title'].strip() for row in rename_rows}
    if (len(titles) != len(rename_rows) or titles.keys() - surviving
            or any(not title or '\0' in title for title in titles.values())):
        raise ValidationError('改名方案引用了无效的学习块或标题。')
    titles = {code: title for code, title in titles.items() if title != blocks[code].short_title}
    if len(surviving) + len(additions) > 20:
        raise ValidationError('调整后的图谱超过 20 个学习块。')
    next_number = max(int(code[1:]) for code in blocks.keys() | set(module_codes) if re.fullmatch(r'B[0-9]+', code))
    new_blocks = {
        row['ref']: (f'B{next_number + offset:02d}', row)
        for offset, row in enumerate(additions, 1)
    }
    if len(new_blocks) != len(additions):
        raise ValidationError('新增学习块的编号重复，请重试。')
    codes = {**{code: code for code in surviving}, **{ref: code for ref, (code, _) in new_blocks.items()}}
    retained = {(source, target) for source, target in edges if source in surviving and target in surviving}
    intended = set(retained)
    for code, row in new_blocks.values():
        if row['ref'] in row['after'] + row['before'] or not set(row['after'] + row['before']) <= codes.keys():
            raise ValidationError('新增学习块引用了无效的前置或后续学习块。')
        if protected.intersection(row['before']):
            raise ValidationError('已开始学习的块及其前置安排会保留。')
        intended.update((codes[parent], code) for parent in row['after'])
        intended.update((code, codes[child]) for child in row['before'])

    # A deleted branch may have survivors downstream. Reconnect those survivors
    # at the edges of the removed section, unless the new branch already does so.
    previous_children, intended_children = defaultdict(set), defaultdict(set)
    for source, target in edges:
        previous_children[source].add(target)
    for source, target in intended:
        intended_children[source].add(target)
    for source in sorted(surviving):
        pending = list(previous_children[source] & removed)
        visited = set(pending)
        while pending:
            for target in sorted(previous_children[pending.pop()] - visited):
                visited.add(target)
                if target in removed:
                    pending.append(target)
                elif target not in _reachable(source, intended_children):
                    intended.add((source, target))
                    intended_children[source].add(target)

    links = reply['links']
    changes = {(row['from_block'], row['to_block']): row['present'] for row in links}
    if len(changes) != len(links) or any(
        source == target or source not in codes or target not in codes for source, target in changes
    ):
        raise ValidationError('连线方案有重复或无效的学习块。')
    for (source, target), present in changes.items():
        edge = (codes[source], codes[target])
        if present == (edge in intended):
            continue
        if target in protected:
            raise ValidationError('这条前置关系关联现有学习进度或在途生成，需要通过新版更新。')
        if present:
            intended.add(edge)
            intended_children[edge[0]].add(edge[1])
        else:
            intended.discard(edge)
            intended_children[edge[0]].discard(edge[1])
    new_edges, removed_edges = intended - retained, retained - intended
    if not (removed or additions or titles or new_edges or removed_edges):
        raise ValidationError('生成的方案没有任何改动。')
    rows = [{'from_block': source, 'to_block': target, 'edge_kind': 'unidirectional'}
            for source, target in sorted(intended)]
    try:
        layers, _ = layers_for(sorted(codes.values()), rows, set(range(len(rows))))
    except InvariantViolationError as exc:
        raise ValidationError('调整结果的前置关系形成了环。') from exc
    entries = {code for code in surviving if blocks[code].is_entry_block}
    reachable = entries.union(*(_reachable(code, intended_children) for code in entries))
    if set(layers) != reachable:
        raise ValidationError('调整结果中有学习块无法从入口到达。')
    return removed, list(new_blocks.values()), titles, layers, new_edges, removed_edges


def _adjustment_sources(build, user):
    from .source_alignment import accessible_sources

    candidates = Q(pk__in=build.sources.values('pk'))
    if build.project_id and learner_identity(user) is None:
        candidates |= Q(project_id=build.project_id)
    return accessible_sources(build).filter(candidates).order_by('-created_at', 'pk')


def _rebuild_graph(build, reply, instruction, sources, user):
    from .pipeline import create_build

    refs = reply['source_refs']
    if any(not 1 <= ref <= len(sources) for ref in refs):
        raise ValidationError('重建方案引用了无法使用的资料，请重试。')
    selected = [sources[ref - 1] for ref in refs]
    current = {source.pk: source for source in _adjustment_sources(build, user).filter(
        pk__in=[source.pk for source in selected],
    ).order_by('created_at', 'pk').select_for_update(of=('self',))}
    if any(source.pk not in current for source in selected):
        raise ValidationError('重建所需的资料已变更，请重新提交。')
    if any(source.status != ProjectSource.Status.READY for source in current.values()):
        raise ValidationError('重建所需的资料还未解析就绪，请等待解析完成或重试失败的资料。')
    if any(current[source.pk].updated_at != source.updated_at for source in selected):
        raise ValidationError('重建所需的资料已变更，请重新提交。')
    if build.derived_builds.filter(
        created_by=user, project_id=build.project_id,
        status__in=(KnowledgeTreeBuild.Status.PENDING, KnowledgeTreeBuild.Status.RUNNING, KnowledgeTreeBuild.Status.STREAMING),
        requirements__graph_revision=instruction,
    ).exists():
        raise ValidationError('这张图谱正在重建，请在图谱列表查看生成进度。')

    subject = reply['subject'].strip() or build.subject
    if '\0' in subject:
        raise ValidationError('图谱主题包含无效字符。')
    requirements, learner_signal = streaming_inputs(
        {**build.requirements, 'graph_revision': instruction, 'graph_revision_block_count': reply['block_count']},
        build.requirements,
    )
    rebuilt = create_build(
        subject, created_by=user, project=build.project, sources=[current[source.pk] for source in selected],
        requirements=requirements, learner_signal=learner_signal,
    )
    rebuilt.parent_build = build
    rebuilt.save(update_fields=['parent_build'])
    return rebuilt


def adjust_knowledge_graph(build, instruction, *, user, block_code=None, ask_fn=None):
    """Interpret the request, then edit the live graph or create a replacement build."""
    from .streaming_queue import INTERFACE_DRAFTS
    from .tasks import dispatch_next_skeleton_blocks

    _check_adjustable(build, user)
    editable = build.requirements.get('streaming_cold_start') is True
    block_rows = build.blocks.all()
    blocks = {block.code: block for block in (block_rows if editable else block_rows[:20])}
    edges = list(build.block_edges.filter(is_retained=True).values_list('from_block__code', 'to_block__code')) if editable else []
    protected = _protected_blocks(build, user, blocks, edges) if editable else set(blocks)
    if block_code is not None and not build.blocks.filter(code=block_code).exists():
        raise ValidationError('要调整的学习块已变化，请根据最新图谱重新调整。')
    candidates = _adjustment_sources(build, user)
    sources = list(candidates.only('pk', 'title', 'status', 'is_selected', 'created_at', 'updated_at'))
    linked = set(build.sources.values_list('pk', flat=True))
    context = {
        'subject': build.subject,
        'instruction': instruction,
        'can_edit_in_place': editable,
        'focused_block': block_code,
        'blocks': [{'code': code, 'short_title': block.short_title, 'core_question': block.core_question[:250],
                    'locked': code in protected,
                    'materialized': block.materialization_status == LearningBlock.MaterializationStatus.READY}
                   for code, block in blocks.items()],
        'edges': edges,
        'sources': [{'ref': ref, 'title': source.title, 'status': source.status, 'selected': source.is_selected,
                     'linked': source.pk in linked, 'uploaded_after_build': source.created_at > build.created_at}
                    for ref, source in enumerate(sources, 1)],
        'source_preview': source_preview(candidates.filter(
            Q(is_selected=True) | Q(pk__in=linked), status=ProjectSource.Status.READY,
        )),
    }

    def ask(context):
        return (ask_fn or _default_ask)('adjust_streaming_graph', context, 'knowledge_tree_dispatch')

    module_codes = list(build.modules.values_list('code', flat=True)) if editable else []
    with observe_background('ulr' if ulr_enabled() else 'legacy', f'build:{build.pk}:adjust'):
        reply = ask(context)
        if reply['action'] == 'edit':
            try:
                if not editable:
                    raise ValidationError('当前图谱需要用新版本落实调整。')
                _adjustment_plan(reply, blocks, edges, protected, module_codes)
            except ValidationError as exc:
                reply = ask({**context, 'validation_error': exc.messages[0]})

    with transaction.atomic():
        if build.project_id and not ConversationProject.objects.select_for_update(no_key=True).filter(
            pk=build.project_id, user=user,
        ).exists():
            raise ValidationError('项目已变更，请重新打开图谱。')
        locked = KnowledgeTreeBuild.objects.select_for_update().get(pk=build.pk)
        _check_adjustable(locked, user)
        if locked.version != build.version or locked.project_id != build.project_id:
            raise ValidationError('图谱已更新，请根据最新图谱重新调整。')
        if reply['action'] == 'rebuild':
            return _rebuild_graph(locked, reply, instruction, sources, user)
        if reply['action'] == 'clarify':
            raise ValidationError(reply['question'].strip() or '请补充你希望图谱怎样变化。')
        if not editable:
            raise ValidationError('这次未能生成可应用的调整，请重试。')
        blocks = {block.code: block for block in locked.blocks.all()}
        protected = _protected_blocks(locked, user, blocks, edges, lock=True)
        removed, additions, titles, layers, new_edges, removed_edges = _adjustment_plan(
            reply, blocks, edges, protected, locked.modules.values_list('code', flat=True),
        )
        dropped = [blocks.pop(code) for code in removed]
        dropped_ids = [block.pk for block in dropped]
        TreeAtomPoint.objects.filter(block_assignment__step__block_id__in=dropped_ids).delete()
        locked.blocks.filter(pk__in=dropped_ids).delete()
        locked.modules.filter(code__in=removed, atoms__isnull=True, children__isnull=True).delete()

        order = max(block.order for block in blocks.values()) + 1
        for index, (code, data) in enumerate(additions, order):
            title, question = data['short_title'].strip(), data['core_question'].strip()
            TreeModule.objects.create(build=locked, code=code, title=title, path=title, order=index)
            blocks[code] = LearningBlock.objects.create(
                build=locked, code=code, short_title=title, narrative_summary=question,
                core_question=question, layer=layers[code], order=index,
                materialization_status=LearningBlock.MaterializationStatus.SKELETON,
            )
        changed = [block for code, block in blocks.items() if block.layer != layers[code] or code in titles]
        for block in changed:
            block.layer = layers[block.code]
            if block.code in titles:
                TreeModule.objects.filter(build=locked, code=block.code, title=block.short_title,
                                          path=block.short_title).update(title=titles[block.code], path=titles[block.code])
                block.short_title = titles[block.code]
        LearningBlock.objects.bulk_update(changed, ['layer', 'short_title'])
        for source, target in removed_edges:
            locked.block_edges.filter(from_block=blocks[source], to_block=blocks[target]).delete()
        BlockEdge.objects.bulk_create([
            BlockEdge(build=locked, from_block=blocks[source], to_block=blocks[target], edge_kind='unidirectional')
            for source, target in sorted(new_edges)
        ], update_conflicts=True, update_fields=('edge_kind', 'is_retained'),
            unique_fields=('build', 'from_block', 'to_block'))
        if removed and INTERFACE_DRAFTS in locked.checkpoint:
            locked.checkpoint[INTERFACE_DRAFTS] = {
                code: [draft for draft in drafts if draft['from_block'] not in removed]
                for code, drafts in locked.checkpoint[INTERFACE_DRAFTS].items() if code not in removed
            }
        locked.priority_block_codes = [code for code in locked.priority_block_codes if code not in removed]
        locked.planned_blocks = len(blocks)
        ready = LearningBlock.MaterializationStatus.READY
        locked.completed_blocks = sum(block.materialization_status == ready for block in blocks.values())
        graph_changed = bool(removed or additions or new_edges or removed_edges)
        if graph_changed:
            locked.status = KnowledgeTreeBuild.Status.STREAMING
            locked.current_stage = 'streaming_blocks'
            locked.completed_at = None
            locked.last_progress_at = timezone.now()
        if graph_changed:
            locked.checkpoint.pop('teaching_version', None)
        else:
            locked.checkpoint.setdefault('teaching_version', locked.version)
        locked.version += 1
        locked.save(update_fields=[
            'checkpoint', 'priority_block_codes', 'planned_blocks', 'completed_blocks', 'status', 'current_stage', 'completed_at',
            'last_progress_at', 'version', 'updated_at',
        ])
        if locked.project_id and (new_edges or removed_edges
                                  or any(block.materialization_status == ready for block in dropped)
                                  or any(blocks[code].materialization_status == ready for code in titles)):
            from ai_assistant.services.state.knowledge.knowledge_build_path import sync_streaming_project_path
            sync_streaming_project_path(locked)
        if graph_changed:
            transaction.on_commit(lambda: dispatch_next_skeleton_blocks(str(locked.pk)))
    return locked
