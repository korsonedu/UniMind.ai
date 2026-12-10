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


SEMANTIC_MODULE = obj({key: MODULE["properties"][key] for key in ("code", "parent_code", "title")})
SEMANTIC_BLOCK_PLANNING = obj(dict(
    modules=array(SEMANTIC_MODULE, 1),
    blocks={**array(obj(BLOCK_FIELDS), 1), 'maxItems': MAX_BLOCKS_HARD_CAP},
))
SOURCE_BLOCK_PLANNING = obj(dict(
    modules=array(SEMANTIC_MODULE, 1),
    blocks={**array(obj({**BLOCK_FIELDS, 'source_node_refs': {**array(TEXT, 1), 'uniqueItems': True}}), 1),
            'maxItems': MAX_BLOCKS_HARD_CAP},
))

SEMANTIC_ATOM_FIELDS = {
    'id': {**ATOM_CODE, 'pattern': r'^(?:.+-)?A[1-9][0-9]*$'},
    **{key: value for key, value in ATOM_FIELDS.items()
       if key not in {'code', 'module_code', 'parent_path', 'order'}},
}
SEMANTIC_ATOM = obj(SEMANTIC_ATOM_FIELDS)
GROUNDED_SEMANTIC_ATOM = obj({
    **SEMANTIC_ATOM_FIELDS, 'citations': {**array(EVIDENCE_ROLE, 1), 'uniqueItems': True},
})
SEMANTIC_STEP = obj({key: value for key, value in STEP['properties'].items() if key != 'intra_lines'})
SEMANTIC_PLAN = obj(dict(steps=array(SEMANTIC_STEP, 1), narrative_summary=TEXT))
SEMANTIC_INTERFACE = obj({
    key: value for key, value in INTERFACE_BINDING['properties'].items()
    if key not in {'from_block', 'target_step_index'}
})
SEMANTIC_ATOMS = dict(atoms=array(SEMANTIC_ATOM, 1), atom_edges=array(LOCAL_EDGE))
GROUNDED_SEMANTIC_ATOMS = {**SEMANTIC_ATOMS, 'atoms': array(GROUNDED_SEMANTIC_ATOM, 1)}
SEMANTIC_INTERFACES = array(SEMANTIC_INTERFACE)


SCHEMAS = {
    'archetype_classify': obj(dict(archetype=enum(
        'institution_mechanism_theory', 'formula_derivation_chain',
        'taskflow_diagnostic_tree', 'case_synthesis_deduction',
    ))),
    'plan_blocks': SEMANTIC_BLOCK_PLANNING,
    'plan_source_blocks': SOURCE_BLOCK_PLANNING,
    'interblock_review': obj(dict(edges=array(BLOCK_RELATION), entry_blocks=array(BLOCK_CODE, 1))),
    'block_internals': obj({**SEMANTIC_ATOMS, 'plan': SEMANTIC_PLAN}),
    'grounded_block_internals': obj({**GROUNDED_SEMANTIC_ATOMS, 'plan': SEMANTIC_PLAN}),
    'block_atoms_and_edges': obj(SEMANTIC_ATOMS),
    'block_plan_and_interfaces': obj(dict(plan=SEMANTIC_PLAN)),
    'repair_block_interfaces': obj(dict(interface_bindings=SEMANTIC_INTERFACES)),
    'repair_block_edges': obj(dict(
        remove=array(obj(dict(from_atom=ATOM_CODE, to_atom=ATOM_CODE))),
        upsert=array(LOCAL_EDGE),
    )),
    'block_evidence_window': obj(dict(notes=array(obj(dict(
        cite_key=CITE_KEY, note={**TEXT, 'maxLength': 200},
    ))))),
    'incremental_graft': obj(dict(
        assignments=array(obj(dict(cite_key=CITE_KEY, block_code={**STRING, 'maxLength': 32}))),
        new_blocks=array(obj(BLOCK_FIELDS)),
        block_edges=array(obj(BLOCK_RELATION_FIELDS)),
    )),
    'adjust_streaming_graph': obj(dict(
        remove_codes={**array(BLOCK_CODE), 'uniqueItems': True, 'maxItems': 20},
        new_blocks={**array(obj(dict(
            ref={'type': 'string', 'pattern': r'^N[1-9][0-9]*$', 'maxLength': 8},
            short_title={**TEXT, 'maxLength': 120},
            core_question={**TEXT, 'maxLength': 250},
            after={**array(BLOCK_CODE, 1), 'uniqueItems': True, 'maxItems': 20},
            before={**array(BLOCK_CODE), 'uniqueItems': True, 'maxItems': 20},
        ))), 'maxItems': 20},
    )),
}


def schema_for(name, context):
    schema = SCHEMAS[name]
    if name == 'atom_micro_lesson':
        from .stage_registry import stage_script_json_schema

        script = stage_script_json_schema()
        schema = obj({**schema['properties'], **script['properties']})
        schema['$defs'] = script['$defs']
    if name == 'block_atoms_and_edges' and (context.get('draft_grounded') or context.get('chunks') or context.get('source_notes')):
        return obj(GROUNDED_SEMANTIC_ATOMS)
    if name in {'block_internals', 'grounded_block_internals', 'block_plan_and_interfaces'} and context.get('predecessors'):
        schema = obj({**schema['properties'], 'interface_bindings': SEMANTIC_INTERFACES})
        if name == 'block_plan_and_interfaces' and context.get('previous_interface_bindings'):
            schema['required'].remove('interface_bindings')
    return schema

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

MICRO_LESSON_OPTION = obj(dict(key=enum('A', 'B', 'C', 'D'), label=TEXT, feedback=TEXT))
MICRO_LESSON_KEY_TERMS = {
    **array(obj(dict(term={**TEXT, 'maxLength': 40}, explanation={**TEXT, 'maxLength': 180}))),
    'maxItems': 3,
}
MICRO_LESSON_QUICK_CHECK = obj(dict(
    question=TEXT,
    options={**array(MICRO_LESSON_OPTION, 2), 'maxItems': 4},
    answer=TEXT,
    explanation=TEXT,
))
MICRO_LESSON_DECISION = obj(dict(
    prompt={**TEXT, 'maxLength': 35},
    options={**array(obj(dict(
        label={**TEXT, 'maxLength': 20},
        feedback={**TEXT, 'maxLength': 60},
        is_optimal=BOOL,
    )), 2), 'maxItems': 3},
))


def _micro_lesson_record(fields, *required):
    return {**obj(fields), 'required': list(required)}


def _micro_lesson_visual(kind, fields, *, required):
    return obj({'type': enum(kind), 'payload': _micro_lesson_record(fields, *required)})


MICRO_LESSON_VISUAL = {'anyOf': [
    _micro_lesson_visual('concept_diagram', dict(
        title=STRING,
        subtitle=STRING,
        layout=enum('flow', 'hierarchy', 'cycle', 'compare'),
        nodes=array(_micro_lesson_record(dict(id=STRING, label=TEXT, detail=STRING, badge=STRING, highlight=BOOL), 'label'), 2),
        edges=array(_micro_lesson_record({'from': TEXT, 'to': TEXT, 'label': STRING}, 'from', 'to')),
    ), required=('nodes',)),
    _micro_lesson_visual('comparison_table', dict(
        title=STRING,
        subtitle=STRING,
        columns=array(TEXT, 2),
        rows=array(_micro_lesson_record(dict(dimension=TEXT, cells=array(TEXT, 2), pitfall=STRING), 'dimension', 'cells'), 1),
    ), required=('columns', 'rows')),
    _micro_lesson_visual('storyboard', dict(
        title=STRING,
        subtitle=STRING,
        frames=array(_micro_lesson_record(dict(step=INTEGER, heading=TEXT, board=TEXT, formula=STRING, takeaway=STRING, pitfall=STRING), 'heading', 'board'), 2),
    ), required=('frames',)),
    _micro_lesson_visual('latex_derivation', dict(
        title=STRING, steps=array(_micro_lesson_record(dict(latex=TEXT, note=STRING), 'latex'), 1),
    ), required=('steps',)),
    _micro_lesson_visual('step_solution', dict(
        title=STRING, steps=array(_micro_lesson_record(dict(text=TEXT, latex=STRING), 'text'), 1),
    ), required=('steps',)),
]}
SCHEMAS['atom_micro_lesson'] = obj(dict(
    hook_summary={**TEXT, 'maxLength': 50},
    pitfalls={**array(TEXT, 1), 'maxItems': 4},
    narration_script=TEXT,
    key_terms=MICRO_LESSON_KEY_TERMS,
    scenario_decision=MICRO_LESSON_DECISION,
    visuals={**array(MICRO_LESSON_VISUAL, 1), 'maxItems': 2},
    quick_check=MICRO_LESSON_QUICK_CHECK,
))

STREAMING_BLOCK_CODE = {**TEXT, 'pattern': r'^B(?:0[1-9]|1[0-6])$'}
STREAMING_QUESTION = {**TEXT, 'pattern': r'[?？]$'}
SCHEMAS['streaming_seed'] = obj(dict(
    blocks={**array(obj(dict(
        code=STREAMING_BLOCK_CODE,
        short_title={**TEXT, 'maxLength': 24},
        core_question={**STREAMING_QUESTION, 'maxLength': 50},
        layer={'type': 'integer', 'minimum': 1, 'maximum': 16},
        is_entry_block=BOOL,
    )), 5), 'maxItems': 16},
    edges={**array(obj(dict(from_block=STREAMING_BLOCK_CODE, to_block=STREAMING_BLOCK_CODE)), 4),
           'maxItems': 22},
))
SCHEMAS['streaming_entry'] = obj(dict(
    steps={**array(obj(dict(
        step_title={**TEXT, 'maxLength': 30},
        atom_name={**TEXT, 'maxLength': 40},
        explanation={**TEXT, 'maxLength': 220},
        key_elements={**array({**TEXT, 'maxLength': 40}, 2), 'maxItems': 3, 'uniqueItems': True},
    )), 2), 'maxItems': 3},
    hook_summary={**TEXT, 'maxLength': 50},
    scenario_decision=MICRO_LESSON_DECISION,
    comparison_table=obj(dict(
        title={**TEXT, 'maxLength': 40},
        columns={**array({**TEXT, 'maxLength': 20}, 2), 'maxItems': 2},
        rows={**array(obj(dict(
            dimension={**TEXT, 'maxLength': 20},
            cells={**array({'type': 'string', 'minLength': 4, 'maxLength': 10}, 2), 'maxItems': 2},
        )), 2), 'maxItems': 2},
    )),
    key_terms=MICRO_LESSON_KEY_TERMS,
    quick_check=obj(dict(
        question={**STREAMING_QUESTION, 'maxLength': 120},
        options={**array(obj(dict(
            key=enum('A', 'B', 'C'), label={**TEXT, 'maxLength': 80}, feedback={**TEXT, 'maxLength': 120},
        )), 2), 'maxItems': 3},
        answer=enum('A', 'B', 'C'),
        explanation={**TEXT, 'maxLength': 160},
    )),
))

SCHEMAS['block_recharge'] = obj(dict(
    questions={**array(obj(dict(
        block_id={**INTEGER, 'minimum': 1},
        prompt={**TEXT, 'maxLength': 160},
        choices={**array({**TEXT, 'maxLength': 80}, 2), 'maxItems': 3, 'uniqueItems': True},
        correct_index={**INTEGER, 'maximum': 2},
        explanation={**TEXT, 'maxLength': 180},
        choice_feedback={**array({**STRING, 'maxLength': 120}, 2), 'maxItems': 3},
    ))), 'maxItems': 3},
))
