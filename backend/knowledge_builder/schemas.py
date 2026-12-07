"""Strict structured-output contracts for knowledge building and its consumers."""

from .scale import MAX_BLOCKS_HARD_CAP


def obj(properties):
    return {'type': 'object', 'properties': properties, 'required': list(properties), 'additionalProperties': False}


def array(items, minimum=0):
    return {'type': 'array', 'items': items, 'minItems': minimum}


def enum(*values):
    return {'type': 'string', 'enum': list(values)}


TEXT = {'type': 'string', 'minLength': 1}
STRING = {'type': 'string'}
BOOL = {'type': 'boolean'}
INTEGER = {'type': 'integer', 'minimum': 0}
UNIT_SCORE = {'type': 'number', 'minimum': 0, 'maximum': 1}
DIRECTNESS_SCORE = {'type': 'number', 'minimum': 0, 'maximum': 5}
CITE_KEY = {'type': 'string', 'pattern': r'^S[1-9][0-9]*#C(0|[1-9][0-9]*)$'}
BLOCK_CODE = {**TEXT, 'maxLength': 30}
ATOM_CODE = {**TEXT, 'maxLength': 40}
MODULE_CODE = {**TEXT, 'maxLength': 40}
MODULE = obj(dict(
    code=MODULE_CODE,
    parent_code={**STRING, 'maxLength': 40},
    title={**TEXT, 'maxLength': 200},
    path={**TEXT, 'maxLength': 500},
    depth={'type': 'integer', 'minimum': 1, 'maximum': 3},
    order=INTEGER,
))
BLOCK_FIELDS = dict(
    code=BLOCK_CODE,
    module_code=MODULE_CODE,
    short_title={**TEXT, 'maxLength': 120},
    core_question=TEXT,
)
BLOCK_PLAN = obj({
    **BLOCK_FIELDS,
    'is_entry_block': BOOL,
    'source_node_refs': {**array(TEXT), 'uniqueItems': True},
})
BLOCK_PLANNING = obj(dict(
    modules=array(MODULE, 1),
    blocks={**array(BLOCK_PLAN, 1), 'maxItems': MAX_BLOCKS_HARD_CAP},
))
BLOCK_RELATION_FIELDS = dict(
    from_block=TEXT, to_block=TEXT, directness_score=DIRECTNESS_SCORE, rationale=TEXT,
)
BLOCK_RELATION = obj({
    **BLOCK_RELATION_FIELDS,
    'edge_kind': enum('unidirectional', 'bidirectional'),
})

EVIDENCE_ROLE = obj(dict(cite_key=CITE_KEY, role=enum('primary', 'derivation', 'example', 'extension')))
ATOM_FIELDS = dict(
    code=ATOM_CODE,
    module_code=MODULE_CODE,
    name={**TEXT, 'maxLength': 200},
    goal_statement=TEXT,
    parent_path={**TEXT, 'maxLength': 500},
    goal_type=enum('概念辨析', '公式推导', '实操计算', '机制分析', '对比区分', '综合应用', '操作方法', '排错诊断'),
    granularity_minutes={'type': 'integer', 'minimum': 3, 'maximum': 6},
    cognitive_level=enum('记忆', '理解', '应用', '分析', '评价'),
    key_elements=array(TEXT, 1),
    prerequisites_hint=array(TEXT),
    common_misconceptions=array(TEXT),
    branch_condition=STRING,
    order=INTEGER,
    kind=enum('概念', '制度分类', '理论', '模型', '公式计算', '比较辨析'),
    overview_role=enum('intro', 'synthesis', 'concrete'),
    point_question=TEXT,
    parent_question=TEXT,
    covered_concepts={**array(TEXT), 'uniqueItems': True},
)
GROUNDED_ATOM = obj(dict(
    **ATOM_FIELDS,
    evidence_chunk_keys={**array(CITE_KEY, 1), 'uniqueItems': True},
    evidence_roles={**array(EVIDENCE_ROLE, 1), 'uniqueItems': True},
))
UNGROUNDED_ATOM = obj(dict(
    **ATOM_FIELDS,
    evidence_chunk_keys={**array(CITE_KEY), 'maxItems': 0},
    evidence_roles={**array(EVIDENCE_ROLE), 'maxItems': 0},
))
LOCAL_EDGE = obj(dict(
    from_atom=ATOM_CODE,
    to_atom=ATOM_CODE,
    edge_strength=enum('strong', 'weak', 'contrast', 'bidirectional'),
    relation_label={**STRING, 'maxLength': 64},
    rationale=TEXT,
    confidence=UNIT_SCORE,
))
LINE = obj(dict(from_atom_code=ATOM_CODE, to_atom_code=ATOM_CODE, kind=enum('progression', 'contrast'), reason=TEXT))
STEP = obj(dict(
    step_title={**TEXT, 'maxLength': 120},
    step_role={**TEXT, 'maxLength': 64},
    branch_condition=STRING,
    core_atoms=array(ATOM_CODE, 1),
    extension_atoms=array(ATOM_CODE),
    intra_lines=array(LINE),
))
PLAN = obj(dict(steps=array(STEP, 1), narrative_summary=TEXT))
INTERFACE_BINDING = obj(dict(
    from_block=TEXT,
    from_atom=ATOM_CODE,
    to_atom=ATOM_CODE,
    target_step_index={'type': 'integer', 'minimum': 1},
    interface_role=enum('prerequisite_handoff', 'application_transfer', 'diagnostic_escalation', 'contrast_bridge'),
    bridge_explanation=TEXT,
))


def _block_internals(atom):
    return obj(dict(
        atoms=array(atom, 1),
        atom_edges=array(LOCAL_EDGE),
        plan=PLAN,
        interface_bindings=array(INTERFACE_BINDING),
    ))


SCHEMAS = {
    'archetype_classify': obj(dict(archetype=enum(
        'institution_mechanism_theory', 'formula_derivation_chain',
        'taskflow_diagnostic_tree', 'case_synthesis_deduction',
    ))),
    'plan_blocks': BLOCK_PLANNING,
    'plan_source_blocks': BLOCK_PLANNING,
    'interblock_review': obj(dict(edges=array(BLOCK_RELATION), entry_blocks=array(BLOCK_CODE, 1))),
    'block_internals': _block_internals(UNGROUNDED_ATOM),
    'grounded_block_internals': _block_internals(GROUNDED_ATOM),
    'block_evidence_window': obj(dict(notes=array(obj(dict(
        cite_key=CITE_KEY, note={**TEXT, 'maxLength': 200},
    ))))),
    'incremental_graft': obj(dict(
        assignments=array(obj(dict(cite_key=CITE_KEY, block_code={**STRING, 'maxLength': 32}))),
        new_blocks=array(obj(BLOCK_FIELDS)),
        block_edges=array(obj(BLOCK_RELATION_FIELDS)),
    )),
}

INTAKE_OPTION = obj(dict(value=TEXT, label=TEXT, description=STRING))
INTAKE_CARD = obj(dict(id=TEXT, dimension=enum('goal', 'scope', 'depth', 'prior_knowledge'), title=TEXT,
    question=TEXT, multi_select=BOOL, options=array(INTAKE_OPTION, 2), allow_custom=BOOL))
PROBE = obj(dict(topic=TEXT, stem=TEXT, options={**array(obj(dict(key=TEXT, label=TEXT)), 2), 'maxItems': 4},
    correct_answer=TEXT, explanation=TEXT))
SCHEMAS['requirement_intake'] = obj(dict(cards={**array(INTAKE_CARD, 4), 'maxItems': 4},
    diagnostic_questions={**array(PROBE, 3), 'maxItems': 4}, assistant_reply=TEXT,
    requirements_draft=obj(dict(learning_goal=STRING,
        recommended_archetype=enum('auto', 'institution_mechanism_theory', 'formula_derivation_chain', 'taskflow_diagnostic_tree', 'case_synthesis_deduction'),
        scope_inclusions=array(TEXT), scope_exclusions=array(TEXT), depth_preference=STRING,
        learner_background=STRING, suggested_entry_topics=array(TEXT)))))

SOURCE_ALIGNMENT_ITEM = obj(dict(
    atom_code=TEXT,
    source_node_id=TEXT,
    alignment_role=enum('primary_textbook', 'official_syllabus', 'video_lecture', 'worked_example'),
    match_reason=TEXT,
    confidence={'type': 'number', 'minimum': 0, 'maximum': 1},
))
SCHEMAS['source_tree_align'] = obj(dict(
    alignments=array(SOURCE_ALIGNMENT_ITEM, 0),
))

MICRO_LESSON_OPTION = obj(dict(key=TEXT, label=TEXT))
MICRO_LESSON_QUICK_CHECK = obj(dict(
    question=TEXT,
    options={**array(MICRO_LESSON_OPTION, 2), 'maxItems': 4},
    answer=TEXT,
    explanation=TEXT,
))
MICRO_LESSON_VISUAL = {
    'type': 'object',
    'properties': {
        'type': enum('concept_diagram', 'comparison_table', 'storyboard', 'latex_derivation', 'step_solution'),
        'payload': {'type': 'object'},
    },
    'required': ['type', 'payload'],
    'additionalProperties': False,
}
SCHEMAS['atom_micro_lesson'] = obj(dict(
    hook_summary=TEXT,
    pitfalls={**array(TEXT, 1), 'maxItems': 4},
    narration_script=TEXT,
    visuals={**array(MICRO_LESSON_VISUAL, 1), 'maxItems': 2},
    quick_check=MICRO_LESSON_QUICK_CHECK,
))
