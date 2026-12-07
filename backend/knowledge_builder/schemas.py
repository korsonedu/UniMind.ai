"""Strict AI output contracts shared by generation and repair calls."""

def obj(properties):
    return {'type': 'object', 'properties': properties, 'required': list(properties), 'additionalProperties': False}


def array(items, minimum=0):
    return {'type': 'array', 'items': items, 'minItems': minimum}


def enum(*values):
    return {'type': 'string', 'enum': list(values)}


TEXT = {'type': 'string', 'minLength': 1}
STRING = {'type': 'string'}
BOOL = {'type': 'boolean'}
NUMBER = {'type': 'number'}
INTEGER = {'type': 'integer', 'minimum': 0}
MODULE = obj(dict(code=TEXT, parent_code=STRING, title=TEXT, path=TEXT,
                  depth={'type': 'integer', 'minimum': 1, 'maximum': 3}, order=INTEGER))
LEGACY_ATOM = obj(dict(code=TEXT, module_code=TEXT, name=TEXT, goal_statement=TEXT,
                       parent_path=TEXT, goal_type=enum('概念辨析','公式推导','实操计算','机制分析','对比区分','综合应用'),
                       granularity_minutes={'type': 'integer'}, cognitive_level=enum('记忆','理解','应用','分析','评价'),
                       key_elements=array(TEXT), prerequisites_hint=array(TEXT), common_misconceptions=array(TEXT),
                       branch_condition=STRING, order=INTEGER))
CITE_KEY = {'type': 'string', 'pattern': r'^S[1-9][0-9]*#C(0|[1-9][0-9]*)$'}
EVIDENCE_ROLE = obj(dict(cite_key=CITE_KEY, role=enum('primary', 'derivation', 'example', 'extension')))
RICH_ATOM_FIELDS = dict(
    kind=enum('概念', '制度分类', '理论', '模型', '公式计算', '比较辨析'),
    overview_role=enum('intro', 'synthesis', 'concrete'),
    point_question=TEXT,
    parent_question=TEXT,
    covered_concepts={**array(TEXT), 'uniqueItems': True},
    evidence_chunk_keys={**array(CITE_KEY), 'uniqueItems': True},
    evidence_roles={**array(EVIDENCE_ROLE), 'uniqueItems': True},
)
ATOM = {
    **LEGACY_ATOM,
    'properties': {**LEGACY_ATOM['properties'], **RICH_ATOM_FIELDS},
}
RICH_ATOM = obj({
    **ATOM['properties'],
    'granularity_minutes': {'type': 'integer', 'minimum': 3, 'maximum': 6},
    'key_elements': array(TEXT, 1),
})
GROUNDED_ATOM = obj({
    **RICH_ATOM['properties'],
    'evidence_chunk_keys': {**RICH_ATOM_FIELDS['evidence_chunk_keys'], 'minItems': 1},
    'evidence_roles': {**RICH_ATOM_FIELDS['evidence_roles'], 'minItems': 1},
})
UNGROUNDED_ATOM = obj({
    **RICH_ATOM['properties'],
    'evidence_chunk_keys': {**RICH_ATOM_FIELDS['evidence_chunk_keys'], 'maxItems': 0},
    'evidence_roles': {**RICH_ATOM_FIELDS['evidence_roles'], 'maxItems': 0},
})
EDGE = obj(dict(from_atom=TEXT, to_atom=TEXT, edge_strength=enum('strong','weak','contrast','bidirectional','none'),
                relation_label=STRING, rationale=TEXT, confidence={'type':'number','minimum':0,'maximum':1}))
EDGE_CLASSIFY_BATCH_SIZE = 20
EDGE_REPAIR_BATCH_SIZE = 30
LOCAL_EDGE = obj({**EDGE['properties'],
                  'from_atom': {**TEXT, 'maxLength': 40},
                  'to_atom': {**TEXT, 'maxLength': 40},
                  'relation_label': {**STRING, 'maxLength': 25},
                  'rationale': {**TEXT, 'maxLength': 48}})
LINE = obj(dict(from_atom_code=TEXT, to_atom_code=TEXT, kind=enum('progression','contrast'), reason=TEXT))
STEP = obj(dict(step_title=TEXT, step_role=TEXT, branch_condition=STRING,
                core_atoms=array(TEXT), extension_atoms=array(TEXT), intra_lines=array(LINE)))
PLAN = obj(dict(steps=array(STEP,1), narrative_summary=TEXT))
LEGACY_BLOCK_NAME = obj(dict(code=TEXT, short_title=TEXT, is_entry_block=BOOL, rationale=TEXT))
BLOCK_NAME = {
    **LEGACY_BLOCK_NAME,
    'properties': {**LEGACY_BLOCK_NAME['properties'], 'core_question': TEXT},
}
RICH_BLOCK_NAME = obj(BLOCK_NAME['properties'])
BLOCK_IDENTITY = dict(code=TEXT, short_title=TEXT, core_question=TEXT, is_entry_block=BOOL)
REPAIRED_BLOCK = obj({**BLOCK_IDENTITY, 'atom_codes': {**array(TEXT, 1), 'uniqueItems': True}})
BLOCK_REPAIR_ACTION = obj(dict(
    action=enum('split', 'merge', 'move'),
    from_blocks={**array(TEXT, 1), 'uniqueItems': True},
    to_blocks={**array(TEXT, 1), 'uniqueItems': True},
    atom_codes={**array(TEXT, 1), 'uniqueItems': True},
    reason=TEXT,
))
SOURCE_MODULE = obj({**MODULE['properties'], 'source_node_refs': {**array(TEXT), 'uniqueItems': True}})
DUPLICATE_DECISION = obj(dict(left_atom=TEXT, right_atom=TEXT, merge=BOOL, reason=TEXT))
STRONG_EDGE_DECISION = obj(dict(from_atom=TEXT, to_atom=TEXT, keep=BOOL, reason=TEXT))
BLOCK_RELATION = obj(dict(from_block=TEXT,to_block=TEXT,edge_kind=enum('unidirectional','bidirectional','none'),
                          directness_score={'type':'number','minimum':0,'maximum':5},rationale=TEXT))
INTERFACE = obj(dict(from_atom=TEXT,to_atom=TEXT,
                     interface_role=enum('prerequisite_handoff','application_transfer','diagnostic_escalation','contrast_bridge'),
                     bridge_explanation=TEXT))
SCHEMAS = {
    'archetype_classify': obj(dict(archetype=enum('institution_mechanism_theory','formula_derivation_chain','taskflow_diagnostic_tree','case_synthesis_deduction'))),
    'outline_decompose': obj(dict(modules=array(MODULE,1))),
    'atom_generate': obj(dict(atoms=array(LEGACY_ATOM,1))),
    'atom_repair': obj(dict(atoms=array(LEGACY_ATOM,1))),
    'edge_classify': obj(dict(edges={**array(LOCAL_EDGE), 'maxItems': EDGE_CLASSIFY_BATCH_SIZE})),
    'edge_cycle_resolve': obj(dict(edges={**array(LOCAL_EDGE), 'maxItems': EDGE_REPAIR_BATCH_SIZE})),
    'synthesis_role_review': obj(dict(code={**TEXT, 'maxLength': 40},
                                      overview_role=enum('concrete', 'synthesis'),
                                      rationale={**TEXT, 'maxLength': 120})),
    'block_naming': obj(dict(blocks=array(LEGACY_BLOCK_NAME,1))),
    'interblock_review': obj(dict(edges=array(BLOCK_RELATION),entry_blocks=array(TEXT))),
    'intrablock_steps': PLAN,
    'intrablock_repair': PLAN,
    'interface_bind': obj(dict(interfaces=array(INTERFACE,1))),
    'source_skeleton_merge': obj(dict(modules=array(SOURCE_MODULE, 1))),
    'source_atom_extract': obj(dict(atoms=array(GROUNDED_ATOM))),
    'atom_dedup_merge': obj(dict(decisions=array(DUPLICATE_DECISION))),
    'r1_shortcut_audit': obj(dict(decisions=array(STRONG_EDGE_DECISION))),
    'block_semantic_repair': obj(dict(blocks=array(REPAIRED_BLOCK, 1), actions=array(BLOCK_REPAIR_ACTION))),
    'incremental_graft': obj(dict(
        assignments=array(obj(dict(atom_code=TEXT, block_code=TEXT))),
        new_blocks=array(obj(BLOCK_IDENTITY)),
        atom_edges=array(EDGE),
    )),
}

# The legacy pipeline persists generated atom dictionaries directly to the ORM.
# Only the mother-tree caller requests the richer structured output.
MOTHER_TREE_SCHEMAS = {
    'atom_generate': obj(dict(atoms=array(UNGROUNDED_ATOM, 1))),
    'atom_repair': obj(dict(atoms=array(UNGROUNDED_ATOM, 1))),
    'block_naming': obj(dict(blocks=array(RICH_BLOCK_NAME, 1))),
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
