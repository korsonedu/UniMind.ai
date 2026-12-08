"""Portable mother-tree IR v1 for generated builds and curated imports.

Provide ``version=1``, ``subject``, ``modules``, ``atoms``, ``blocks`` and one
``plans`` entry per block. ``atom_edges`` and ``block_edges`` carry the bottom
and top graphs. Use stable string codes for node identities and references.
Each plan has 1-based ordered steps with disjoint core and extension atoms.
Step lines connect members of one step. Blocks can also carry contrast lines
in their optional ``intra_lines`` field, including lines across steps.

``sources`` registers source IDs, aliases and their ``S<number>#C<index>``
keys. ``interfaces`` connect atoms across retained block edges and anchor
each handoff to a target step. Historical cross-block strong atom edges also
have an interface per strong edge. Source-grounded atoms require evidence.
"""

import json
from collections import Counter, defaultdict
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field, replace
from math import isfinite
import re

from .archetypes import PROFILES
from .exceptions import InvariantViolationError
from .graph_math import _path, derive_step_anchored_interfaces, layers_for
from .scale import MAX_BLOCKS_HARD_CAP
from .source_corpus import CITE_KEY_PATTERN
from .validators import COGNITIVE_LEVELS, GOAL_TYPES, validate_atoms, validate_edges, validate_grounded_citations, validate_steps


IR_VERSION = 1
DEFAULT_ARCHETYPE = 'institution_mechanism_theory'
KIND_TO_GOAL = {
    '概念': '概念辨析', '制度分类': '概念辨析', '理论': '机制分析',
    '模型': '公式推导', '公式计算': '实操计算', '比较辨析': '对比区分',
}
GOAL_TO_KIND = {
    **{goal: kind for kind, goal in KIND_TO_GOAL.items()},
    '概念辨析': '概念', '综合应用': '模型', '操作方法': '模型', '排错诊断': '模型',
}


@dataclass
class MotherTreeResult:
    """Materialized IR. ``to_dict`` is suitable for checkpoints and JSON export."""

    subject: str
    track: str
    archetype: str
    modules: list[dict]
    atoms: list[dict]
    atom_edges: list[dict]
    blocks: list[dict]
    block_edges: list[dict]
    plans: dict[str, dict]
    interfaces: list[dict]
    stats: dict = field(default_factory=dict)
    sources: list[dict] = field(default_factory=list)
    version: int = IR_VERSION

    def to_dict(self) -> dict:
        return asdict(self)


def _fail(message):
    raise InvariantViolationError(f'canonical IR: {message}')


def _check(errors):
    if errors:
        _fail('; '.join(errors))


def _text(value, field_name):
    if not isinstance(value, str) or not value.strip():
        _fail(f'{field_name} must contain nonempty text')
    return value


def _mapping(value, field_name):
    if not isinstance(value, Mapping):
        _fail(f'{field_name} must be an object')
    return dict(value)


def _rows(value, field_name):
    if not isinstance(value, list):
        _fail(f'{field_name} must be an array')
    return [_mapping(row, f'{field_name}[{i}]') for i, row in enumerate(value)]


def _strings(value, field_name):
    if not isinstance(value, list):
        _fail(f'{field_name} must be an array of strings')
    return [_text(item, field_name) for item in value]


def _indexed(rows, field_name):
    result = {}
    for row in rows:
        code = _text(row.get('code'), f'{field_name}.code')
        if code != code.strip() or code in result:
            _fail(f'{field_name} has a malformed or duplicate code {code!r}')
        result[code] = row
    if not result:
        _fail(f'{field_name} must have at least one item')
    return result


def _set_order(row, order):
    value = row.setdefault('order', order)
    if type(value) is not int or value < 0:
        _fail(f'{row["code"]}.order must be a nonnegative integer')


def normalize_modules(modules):
    """Resolve the composition tree independently of all prerequisite edges."""
    index = _indexed(_rows(modules, 'modules'), 'modules')
    for order, (code, row) in enumerate(index.items()):
        _text(row.get('title'), f'{code}.title')
        parent = row.get('parent_code')
        if parent is not None and (not isinstance(parent, str) or (parent and parent not in index)):
            _fail(f'{code} has unknown parent {parent!r}')
        row['parent_code'] = parent or ''
        _set_order(row, order)
    resolved = {}

    def resolve(code, trail):
        if code in trail:
            _fail(f'module ancestry cycle at {code}')
        if code in resolved:
            return resolved[code]
        if len(trail) >= 3:
            _fail(f'module {code} exceeds maximum depth of 3')
        row = index[code]
        parent = row['parent_code']
        depth, path = resolve(parent, trail | {code}) if parent else (0, '')
        if depth >= 3:
            _fail(f'module {code} exceeds maximum depth of 3')
        resolved[code] = depth + 1, f'{path} > {row["title"]}' if parent else row['title']
        return resolved[code]

    for code, row in index.items():
        row['depth'], row['path'] = resolve(code, set())
        if 'source_node_refs' in row:
            _strings(row['source_node_refs'], f'{code}.source_node_refs')
    return sorted(index.values(), key=lambda row: row['depth'])


def _source_registry(rows):
    sources = _rows(rows, 'sources')
    key_aliases = {}
    aliases, source_ids = set(), set()
    for source in sources:
        alias = _text(source.get('alias'), 'sources.alias')
        source_id = source.get('source_id')
        if type(source_id) not in (str, int) or not str(source_id).strip():
            _fail('sources.source_id must contain a stable identifier')
        if not CITE_KEY_PATTERN.fullmatch(f'{alias}#C0') or alias in aliases or str(source_id) in source_ids:
            _fail(f'invalid or duplicate source identity {alias!r}')
        aliases.add(alias)
        source_ids.add(str(source_id))
        for key in _strings(source.get('cite_keys'), f'{alias}.cite_keys'):
            if not key.startswith(f'{alias}#') or not CITE_KEY_PATTERN.fullmatch(key) or key in key_aliases:
                _fail(f'{alias} has an invalid or duplicate citation key {key!r}')
            key_aliases[key] = alias
    return sources, key_aliases


def _normalize_atoms(rows, modules, track, key_aliases):
    atoms = _indexed(rows, 'atoms')
    for order, (code, atom) in enumerate(atoms.items()):
        name = _text(atom.get('name'), f'{code}.name')
        module_code = _text(atom.get('module_code'), f'{code}.module_code')
        if module_code not in modules:
            _fail(f'{code} references unknown module {module_code!r}')
        module = modules[module_code]
        legacy_goal = atom.get('goal_type')
        kind = atom.setdefault('kind', GOAL_TO_KIND.get(legacy_goal) if isinstance(legacy_goal, str) else None)
        if not isinstance(kind, str) or kind not in KIND_TO_GOAL:
            _fail(f'{code} has unsupported kind {kind!r}')
        goal_type = atom.setdefault('goal_type', KIND_TO_GOAL[kind])
        if not isinstance(goal_type, str) or goal_type not in GOAL_TYPES:
            _fail(f'{code} has unsupported goal_type {goal_type!r}')
        if atom.setdefault('overview_role', 'concrete') not in ('intro', 'synthesis', 'concrete'):
            _fail(f'{code} has unsupported overview_role')
        atom.setdefault('granularity_minutes', 4)
        for label in ('core_level', 'coverage_tier'):
            if label in atom:
                _text(atom[label], f'{code}.{label}')
        goal = _text(atom.setdefault('goal_statement', f'说明{name}'), f'{code}.goal_statement')
        atom.setdefault('point_question', goal if goal.endswith(('？', '?')) else f'如何{goal.rstrip("。！!")}？')
        atom.setdefault('parent_question', f'如何理解{module["title"]}？')
        atom['parent_path'] = module['path']
        level = atom.setdefault('cognitive_level', '理解')
        if not isinstance(level, str) or level not in COGNITIVE_LEVELS:
            _fail(f'{code} has unsupported cognitive_level {level!r}')
        if not isinstance(atom.setdefault('branch_condition', ''), str):
            _fail(f'{code}.branch_condition must be a string')
        _set_order(atom, order)
        lists = {'covered_concepts': [], 'key_elements': [name],
                 'prerequisites_hint': [], 'common_misconceptions': []}
        for key, default in lists.items():
            atom.setdefault(key, default)

        evidence = _strings(atom.setdefault('evidence_chunk_keys', []), f'{code}.evidence_chunk_keys')
        if not evidence and _rows(atom.setdefault('evidence_roles', []), f'{code}.evidence_roles'):
            _fail(f'{code}.evidence_roles require evidence_chunk_keys')
        default_mode = 'source_grounded' if track in ('fast', 'full') else track
        mode = atom.setdefault('grounding_mode', default_mode)
        if mode not in ('canonical', 'source_grounded', 'ungrounded'):
            _fail(f'{code} has unsupported grounding_mode {mode!r}')
        if evidence or mode == 'source_grounded':
            _check(validate_grounded_citations([atom], key_aliases))
        atom['source_support_count'] = len({key_aliases[key] for key in evidence})
        for path in _rows(atom.get('section_paths', []), f'{code}.section_paths'):
            _text(path.get('source_alias'), f'{code}.section_paths.source_alias')
            _strings(path.get('heading_path'), f'{code}.section_paths.heading_path')
    return atoms


def _normalize_atom_edges(rows, atoms, profile):
    for edge in rows:
        for field_name in ('from_atom', 'to_atom', 'edge_strength'):
            _text(edge.get(field_name), f'atom_edges.{field_name}')
        if not isinstance(edge.setdefault('relation_label', ''), str):
            _fail('atom_edges.relation_label must be a string')
        edge.setdefault('confidence', 1.0)
        edge.setdefault('similarity', 0.0)
    _check(validate_edges(rows, list(atoms.values()), profile, strict_rules=True))
    return rows


def _normalize_plans(raw_plans, blocks, atoms, atom_edges, profile):
    plans = _mapping(raw_plans, 'plans')
    if set(plans) != set(blocks):
        _fail('plans must contain exactly one plan per block')
    memberships = {}
    for code, block in blocks.items():
        _text(block.get('short_title'), f'{code}.short_title')
        _text(block.get('core_question'), f'{code}.core_question')
        value = plans[code]
        plan = {'steps': value} if isinstance(value, list) else _mapping(value, f'plans.{code}')
        steps = _rows(plan.get('steps'), f'plans.{code}.steps')
        points = []
        for index, step in enumerate(steps, 1):
            step_index = step.setdefault('step_index', index)
            if type(step_index) is not int or step_index != index:
                _fail(f'{code}: step_index must match its 1-based position')
            for first, alias in (('core_atoms', 'points'), ('extension_atoms', 'extensions')):
                if alias in step:
                    given = step.pop(alias)
                    if first in step and step[first] != given:
                        _fail(f'{code}: conflicting step memberships {first} and {alias}')
                    step[first] = given
                points.extend(_strings(step.setdefault(first, []), f'{code}.steps[{index}].{first}'))
            _text(step.get('step_title'), f'{code}.steps[{index}].step_title')
            step.setdefault('step_role', '回答步骤')
            _text(step['step_role'], f'{code}.steps[{index}].step_role')
            if not isinstance(step.setdefault('branch_condition', ''), str):
                _fail(f'{code}.steps[{index}].branch_condition must be a string')
            step['intra_lines'] = _rows(step.get('intra_lines', []), f'{code}.steps[{index}].intra_lines')
            for line in step['intra_lines']:
                for name in ('from_atom_code', 'to_atom_code', 'kind', 'reason'):
                    _text(line.get(name), f'{code}.intra_lines.{name}')
        block_atoms = _strings(block.setdefault('atom_codes', points), f'{code}.atom_codes')
        if not block_atoms:
            _fail(f'{code}: block must contain at least one atom')
        if set(block_atoms) - atoms.keys():
            _fail(f'{code}: block references unknown atoms')
        local = set(block_atoms)
        for atom_code in block_atoms:
            if atom_code in memberships:
                _fail(f'{atom_code} has duplicate block membership')
            memberships[atom_code] = code
        plan['steps'] = steps
        names = (atoms[atom]['name'] for step in steps for atom in step['core_atoms'] if atom in atoms)
        summary = plan.setdefault('narrative_summary', ' → '.join(names))
        _text(summary, f'{code}.narrative_summary')
        local_edges = [edge for edge in atom_edges if edge['from_atom'] in local and edge['to_atom'] in local]
        errors = validate_steps(plan, [atoms[a] for a in block_atoms], local_edges, profile)
        _check([f'{code}: {error}' for error in errors])
        if 'intra_lines' in block:
            seen_lines = set()
            for line in _rows(block['intra_lines'], f'{code}.intra_lines'):
                source, target = (_text(line.get(name), f'{code}.intra_lines.{name}')
                                  for name in ('from_atom_code', 'to_atom_code'))
                _text(line.get('reason'), f'{code}.intra_lines.reason')
                pair = frozenset((source, target))
                if line.get('kind') != 'contrast' or not pair <= local or source == target or pair in seen_lines:
                    _fail(f'{code}: expected unique block contrast line, got {source} -> {target}')
                seen_lines.add(pair)
        plans[code] = plan
    if memberships.keys() != atoms.keys():
        _fail('blocks must cover every atom exactly once')
    return plans, memberships


def _normalize_block_graph(rows, blocks, cross_block_strong_edges, membership, profile, track):
    hard = Counter(
        (membership[edge['from_atom']], membership[edge['to_atom']])
        for edge in cross_block_strong_edges
    )
    seen, retained = set(), set()
    for index, edge in enumerate(rows):
        source = _text(edge.get('from_block'), 'block_edges.from_block')
        target = _text(edge.get('to_block'), 'block_edges.to_block')
        pair = frozenset((source, target))
        if source not in blocks or target not in blocks or source == target or pair in seen:
            _fail(f'invalid or duplicate block edge {source} -> {target}')
        seen.add(pair)
        kind = edge.setdefault('edge_kind', 'unidirectional')
        if (kind not in ('unidirectional', 'bidirectional')
                or (kind == 'bidirectional' and not profile.allow_bidirectional_contraction)):
            _fail(f'{source} -> {target}: invalid block edge kind')
        forward, backward = hard[source, target], hard[target, source]
        if backward - forward >= 2 or (forward - backward >= 2 and kind != 'unidirectional'):
            _fail(f'6C {source} -> {target}: block direction contradicts net strong evidence')
        for name, expected in (('hard_net', abs(forward - backward)), ('hard_constraint_count', forward + backward)):
            value = edge.setdefault(name, expected)
            if type(value) is not int or value < 0:
                _fail(f'{source} -> {target}: {name} must be a nonnegative integer')
            if forward + backward and value != expected:
                _fail(f'{source} -> {target}: {name} must equal {expected}')
        if edge['hard_net'] > edge['hard_constraint_count']:
            _fail(f'{source} -> {target}: hard_net exceeds hard_constraint_count')
        score_max = 6 if track == 'canonical' else 5
        for name, low, high in (('directness_score', 0, score_max), ('similarity', -1, 1)):
            value = edge.setdefault(name, 0.0)
            if type(value) not in (float, int) or not isfinite(value) or not low <= value <= high:
                _fail(f'{source} -> {target}: {name} is outside [{low}, {high}]')
        edge.setdefault('rationale', '')
        edge.setdefault('exclusion_reason', '')
        if type(edge.setdefault('is_retained', True)) is not bool:
            _fail(f'{source} -> {target}: is_retained must be a boolean')
        if edge['is_retained']:
            retained.add(index)
    layers, groups = layers_for(list(blocks), rows, retained)
    incoming, outgoing = defaultdict(set), defaultdict(set)
    for index in sorted(retained):
        edge = rows[index]
        if edge['edge_kind'] == 'unidirectional':
            source, target = edge['from_block'], edge['to_block']
            incoming[target].add(source)
            outgoing[source].add(target)
    inbound_groups = {groups[code] for code in incoming}
    for code, block in blocks.items():
        if type(block.setdefault('is_entry_block', groups[code] not in inbound_groups)) is not bool:
            _fail(f'{code}.is_entry_block must be a boolean')
    entry_groups = {groups[code] for code, block in blocks.items() if block['is_entry_block']}
    for code, block in blocks.items():
        if groups[code] not in inbound_groups | entry_groups:
            _fail(f'non-entry block {code} has no retained incoming edge')
        block['layer'] = layers[code]
        block['contraction_group'] = groups[code]
        sources = sorted(incoming[code])
        merge = any(
            not _path(a, b, rows, retained) and not _path(b, a, rows, retained)
            for i, a in enumerate(sources) for b in sources[i + 1:]
        )
        block['node_shape'] = dict(entry=block['is_entry_block'], overview=len(outgoing[code]) >= 3,
                                   merge=merge, start=not sources, end=not outgoing[code])
    return layers, groups


def _normalize_interfaces(supplied, derived, block_edges, plans):
    rows = _rows(supplied, 'interfaces')
    identity_fields = ('from_block', 'to_block', 'from_atom', 'to_atom')
    expected = {tuple(row[k] for k in identity_fields): row for row in derived}
    retained = set()
    for edge in block_edges:
        if edge['is_retained']:
            source, target = edge['from_block'], edge['to_block']
            retained.add((source, target))
            if edge['edge_kind'] == 'bidirectional':
                retained.add((target, source))
    placement = {
        atom: (block, step['step_index'])
        for block, plan in plans.items()
        for step in plan['steps']
        for atom in step['core_atoms'] + step['extension_atoms']
    }
    seen = set()
    for row in rows:
        key = tuple(_text(row.get(name), f'interfaces.{name}') for name in identity_fields)
        source, target, from_atom, to_atom = key
        step = row.get('target_step_index')
        legacy = expected.get(key)
        # Historical strong edges also produced handoffs for pruned block links.
        has_link = legacy is not None or (source, target) in retained
        source_placement = placement.get(from_atom)
        if (key in seen or not has_link or type(step) is not int
                or source_placement is None or source_placement[0] != source
                or placement.get(to_atom) != (target, step)):
            _fail(f'invalid, duplicate or misanchored interface {key} at step {step!r}')
        for name in ('interface_role', 'bridge_explanation'):
            if legacy is not None:
                row.setdefault(name, legacy[name])
            _text(row.get(name), f'interfaces.{name}')
        seen.add(key)
    if expected.keys() - seen:
        _fail('interfaces must cover every cross-block strong edge')
    return rows


def load_and_validate_canonical_ir(payload) -> MotherTreeResult:
    """Validate a v1 mapping, JSON text or existing result without mutating it.

    Curated imports can omit derived counts, modules' paths and depths, and
    historical atom-edge interfaces. ``steps`` is an alternate shorthand for ``plans``.
    Codes and supplied pedagogical labels survive normalization unchanged.
    """
    try:
        if isinstance(payload, MotherTreeResult):
            payload = payload.to_dict()
        data = json.loads(payload) if isinstance(payload, (str, bytes)) else payload
        if isinstance(data, Mapping):
            data = dict(data)
        data = json.loads(json.dumps(data, ensure_ascii=False, allow_nan=False))
    except (TypeError, ValueError, UnicodeError) as error:
        raise InvariantViolationError('canonical IR: payload must be JSON serializable') from error
    data = _mapping(data, 'payload')
    if type(data.get('version')) is not int or data['version'] != IR_VERSION:
        _fail(f'unsupported version {data.get("version")!r}')
    subject = _text(data.get('subject'), 'subject')
    track = data.get('track', 'canonical')
    if track not in ('canonical', 'ungrounded', 'fast', 'full'):
        _fail(f'unsupported track {track!r}')
    archetype = data.get('archetype', DEFAULT_ARCHETYPE)
    if not isinstance(archetype, str) or archetype not in PROFILES:
        _fail(f'unsupported archetype {archetype!r}')
    profile = replace(PROFILES[archetype], max_contrast_ratio=1.0)
    sources, key_aliases = _source_registry(data.get('sources', []))
    modules = normalize_modules(data.get('modules'))
    module_by_code = {module['code']: module for module in modules}
    atoms = _normalize_atoms(_rows(data.get('atoms'), 'atoms'), module_by_code, track, key_aliases)
    atom_edges = _normalize_atom_edges(_rows(data.get('atom_edges', []), 'atom_edges'), atoms, profile)
    blocks = _indexed(_rows(data.get('blocks'), 'blocks'), 'blocks')
    if len(blocks) > MAX_BLOCKS_HARD_CAP:
        _fail(f'block count exceeds the hard cap of {MAX_BLOCKS_HARD_CAP}')
    if 'plans' in data and 'steps' in data:
        _fail('provide either plans or steps')
    plans, membership = _normalize_plans(
        data.get('plans', data.get('steps')), blocks, atoms, atom_edges, profile,
    )
    cross_block_atom_edges = [
        edge for edge in atom_edges if membership[edge['from_atom']] != membership[edge['to_atom']]
    ]
    cross_block_strong_edges = [edge for edge in cross_block_atom_edges if edge['edge_strength'] == 'strong']
    atom_blocks = membership if track != 'canonical' and not cross_block_atom_edges else None
    _check(validate_atoms(list(atoms.values()), modules, profile, atom_blocks=atom_blocks, require_rich=True))
    block_edges = _rows(data.get('block_edges', []), 'block_edges')
    layers, groups = _normalize_block_graph(block_edges, blocks, cross_block_strong_edges, membership, profile, track)
    block_rows = list(blocks.values())
    derived = (
        derive_step_anchored_interfaces(block_rows, plans, cross_block_strong_edges, block_edges)
        if cross_block_strong_edges else []
    )
    rationales = {(edge['from_atom'], edge['to_atom']): edge['rationale'] for edge in cross_block_strong_edges}
    for row in derived:
        row.setdefault('interface_role', 'prerequisite_handoff')
        row.setdefault('bridge_explanation', rationales[row['from_atom'], row['to_atom']])
    interfaces = _normalize_interfaces(data.get('interfaces', derived), derived, block_edges, plans)
    stats = _mapping(data.get('stats', {}), 'stats')
    stats.update(atom_count=len(atoms), atom_edge_count=len(atom_edges), block_count=len(blocks),
                 module_count=len(modules), layer_count=max(layers.values()),
                 step_count=sum(len(plan['steps']) for plan in plans.values()), interface_count=len(interfaces),
                 layers=layers, contraction_groups=groups,
                 node_shapes={block['code']: block['node_shape'] for block in block_rows})
    return MotherTreeResult(subject, track, archetype, modules, list(atoms.values()), atom_edges,
                            block_rows, block_edges, plans, interfaces, stats, sources)


def _check_storage_rows(model, rows):
    from django.db import models

    for row in rows:
        owner = row.get('code', model.__name__)
        for field in model._meta.concrete_fields:
            if field.name not in row:
                continue
            value = row[field.name]
            if isinstance(field, (models.CharField, models.TextField)):
                if not isinstance(value, str) or '\0' in value:
                    _fail(f'{owner}.{field.name} must be text without a null character')
                if field.max_length is not None and len(value) > field.max_length:
                    _fail(f'{owner}.{field.name} must be at most {field.max_length} characters')
            elif isinstance(field, (models.PositiveIntegerField, models.PositiveSmallIntegerField)):
                limit = 32_767 if isinstance(field, models.PositiveSmallIntegerField) else 2_147_483_647
                if type(value) is not int or not 0 <= value <= limit:
                    _fail(f'{owner}.{field.name} must be an integer in [0, {limit}]')


def _check_jsonb(value, owner):
    try:
        json.dumps(value, ensure_ascii=False, allow_nan=False).encode('utf-8')
    except (UnicodeError, TypeError, ValueError) as error:
        raise InvariantViolationError(f'{owner} cannot be stored as JSON') from error
    pending = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, Mapping):
            pending.extend(item.keys())
            pending.extend(item.values())
        elif isinstance(item, (list, tuple)):
            pending.extend(item)
        elif isinstance(item, str) and '\0' in item:
            _fail(f'{owner} must not contain null characters in JSON strings')


def validate_graph_storage(graph):
    """Check the planned graph against the fields used by PostgreSQL publication."""
    from .models import BlockEdge, LearningBlock, TreeModule

    _check_jsonb(graph, 'block graph')
    modules = normalize_modules(graph['modules'])
    by_code = {row['code']: row for row in modules}
    for row in graph['modules']:
        for field_name in ('path', 'depth'):
            if row.get(field_name) != by_code[row['code']][field_name]:
                _fail(f'{row["code"]}.{field_name} must match the resolved module ancestry')
    _check_storage_rows(TreeModule, modules)
    _check_storage_rows(LearningBlock, graph['blocks'])
    _check_storage_rows(BlockEdge, graph['block_edges'])


def _check_block_storage(atoms, atom_edges, plans, interfaces):
    from .models import BlockStep, CrossBlockInterface, TreeAtomEdge, TreeAtomPoint

    _check_storage_rows(TreeAtomPoint, atoms)
    _check_storage_rows(TreeAtomEdge, atom_edges)
    _check_storage_rows(BlockStep, (step for plan in plans for step in plan['steps']))
    _check_storage_rows(CrossBlockInterface, interfaces)


def validate_result_storage(result):
    """Verify native publication bounds without changing the portable import contract."""
    from .models import KnowledgeTreeBuild

    _check_jsonb(result.to_dict(), 'mother tree')
    _check_storage_rows(KnowledgeTreeBuild, [{'subject': result.subject}])
    validate_graph_storage({'modules': result.modules, 'blocks': result.blocks, 'block_edges': result.block_edges})
    _check_block_storage(result.atoms, result.atom_edges, result.plans.values(), result.interfaces)


def validate_checkpoint_block(generated, *, block, module, predecessors, chunks, profile):
    """Apply the publication invariants available for a single compiled block."""
    code = block['code']
    generated = _mapping(generated, f'{code} checkpoint')
    _check_jsonb(generated, f'{code} checkpoint')

    raw_atoms = _rows(generated.get('atoms'), f'{code}.atoms')
    raw_edges = _rows(generated.get('atom_edges'), f'{code}.atom_edges')
    raw_plan = _mapping(generated.get('plan'), f'{code}.plan')
    raw_interfaces = _rows(generated.get('interfaces'), f'{code}.interfaces')
    raw_plan['steps'] = _rows(raw_plan.get('steps'), f'{code}.steps')
    for step in raw_plan['steps']:
        for field_name in ('core_atoms', 'extension_atoms'):
            _strings(step.get(field_name), f'{code}.steps.{field_name}')
    _check_block_storage(raw_atoms, raw_edges, [raw_plan], raw_interfaces)

    for atom in raw_atoms:
        atom_code = _text(atom.get('code'), f'{code}.atoms.code')
        if not re.fullmatch(re.escape(code) + r'-A[1-9][0-9]*', atom_code):
            _fail(f'{atom_code}: atom code must belong to block {code}')
        if atom.get('module_code') != module['code'] or atom.get('parent_path') != module['path']:
            _fail(f'{atom_code}: module_code and parent_path must match the full block module path')
        for path in _rows(atom.get('section_paths', []), f'{atom_code}.section_paths'):
            if not _strings(path.get('heading_path'), f'{atom_code}.section_paths.heading_path'):
                _fail(f'{atom_code}.section_paths.heading_path must contain a heading')

    key_aliases = {chunk.cite_key: chunk.cite_key.split('#', 1)[0] for chunk in chunks}
    # A block uses one leaf. Its ancestor coverage is checked once at graph planning.
    local_module = {**module, 'parent_code': ''}
    atoms = _normalize_atoms(raw_atoms, {module['code']: local_module}, 'fast' if chunks else 'ungrounded', key_aliases)
    _check(validate_atoms(atoms.values(), [local_module], profile, require_rich=True))
    if chunks:
        _check(validate_grounded_citations(atoms.values(), key_aliases, require_roles=True))
    canonical_profile = replace(profile, max_contrast_ratio=1.0)
    atom_edges = _normalize_atom_edges(raw_edges, atoms, canonical_profile)
    blocks = {code: {**block, 'atom_codes': list(atoms)}}
    plans, _ = _normalize_plans({code: raw_plan}, blocks, atoms, atom_edges, canonical_profile)

    links = []
    for predecessor in predecessors:
        source = predecessor['code']
        plans[source] = {'steps': [{'step_index': 1, 'core_atoms': [atom['code'] for atom in predecessor['core_atoms']],
                                    'extension_atoms': []}]}
        links.append({'from_block': source, 'to_block': code, 'is_retained': True, 'edge_kind': 'unidirectional'})
    interfaces = _normalize_interfaces(raw_interfaces, [], links, plans)
    if missing := {row['code'] for row in predecessors} - {row['from_block'] for row in interfaces}:
        _fail(f'{code}: interfaces must cover predecessors {sorted(missing)}')
    _check_block_storage(atoms.values(), atom_edges, [plans[code]], interfaces)
