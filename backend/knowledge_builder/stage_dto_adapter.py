"""Model-facing stage DTOs and pure conversion to the existing v2 render format."""
from collections import Counter
from copy import deepcopy
from random import Random
from typing import Annotated, Literal

from pydantic import Field, FiniteFloat

from .stage_registry import BodyText, CanvasLayout, CompareRow, DecisionClue, InlineTerm, ShortText, StageModel, _text

class TeachingStageDTO(StageModel):
    inline_terms: list[InlineTerm] = Field(default_factory=list)


class DuelOptionDTO(StageModel):
    icon: _text(12)
    title: ShortText
    desc: ShortText


class ReasonOptionDTO(StageModel):
    label: ShortText
    misconception_tag: _text(80, optional=True) = ''


class FeedbackOptionDTO(ReasonOptionDTO):
    feedback: BodyText


# Strict tool schemas retain patterns but omit minLength and minItems.
TrapText = Annotated[str, Field(min_length=1, pattern=r'.*\S.*')]


class TransferOptionDTO(StageModel):
    label: TrapText = Field(description='必填，写出一个具体选项。')
    feedback: TrapText = Field(description='必填，说明该选项符合或违反哪条判断依据。')


class ReasonGateDTO(StageModel):
    question: BodyText
    correct_option: ReasonOptionDTO
    distractor_options: Annotated[list[ReasonOptionDTO], Field(min_length=1)]


class TransferCheckDTO(StageModel):
    prompt: TrapText = Field(description='必填，用一个新情境提问。')
    correct_option: TransferOptionDTO
    distractor_option: TransferOptionDTO
    more_distractors: list[TransferOptionDTO] = Field(default_factory=list)


class RevealDTO(StageModel):
    summary: _text(80)
    inline_terms: list[InlineTerm]
    compare_rows: Annotated[list[CompareRow], Field(min_length=1)]
    left_title: _text(60)
    right_title: _text(60)


class RevealNodeDTO(StageModel):
    label: ShortText
    highlight_on_reveal: bool = False


class ScenarioDuelDTO(TeachingStageDTO):
    kind: Literal['scenario_duel']
    prompt: _text(60)
    subtitle: _text(400, optional=True) = ''
    optimal_option: DuelOptionDTO
    distractor_options: Annotated[list[DuelOptionDTO], Field(min_length=1)]
    reason_gate: ReasonGateDTO
    reveal: RevealDTO
    canvas_flow: list[RevealNodeDTO] = Field(default_factory=list)


class BugSegmentDTO(StageModel):
    text: TrapText = Field(description='必填，一句包含事实错误的陈述。')
    fix_note: TrapText = Field(description='必填，指出错误依据并写出改正后的说法，不能留空。')


class TrapPassageDTO(StageModel):
    lead_segment: TrapText = Field(description='必填，一句独立可读的正确陈述。')
    more_lead_segments: list[TrapText] = Field(default_factory=list)
    bug_segment: BugSegmentDTO


class SpotTheTrapDTO(TeachingStageDTO):
    kind: Literal['spot_the_trap']
    title: _text(120, optional=True) = ''
    transfer_check: TransferCheckDTO
    trap_passage: TrapPassageDTO


class AssetDTO(StageModel):
    label: ShortText
    wrong_hint: BodyText


class AssetBucketDTO(StageModel):
    title: ShortText
    sub: ShortText
    items: Annotated[list[AssetDTO], Field(min_length=1)]


class AssetSortDTO(TeachingStageDTO):
    kind: Literal['asset_sort']
    prompt: BodyText
    subtitle: _text(400, optional=True) = ''
    buckets: Annotated[list[AssetBucketDTO], Field(min_length=2)]


class DecisionProbeDTO(TeachingStageDTO):
    kind: Literal['decision_probe']
    title: ShortText
    lead: BodyText
    clues: Annotated[list[DecisionClue], Field(min_length=2)]
    correct_option: FeedbackOptionDTO
    distractor_options: Annotated[list[FeedbackOptionDTO], Field(min_length=1)]


class DerivationStepDTO(StageModel):
    label: ShortText
    expr: BodyText


class FadedDerivationDTO(TeachingStageDTO):
    kind: Literal['faded_derivation']
    title: ShortText
    lead: BodyText
    lead_steps: list[DerivationStepDTO]
    gap_step: DerivationStepDTO
    followup_steps: list[DerivationStepDTO] = Field(default_factory=list)
    correct_option: FeedbackOptionDTO
    distractor_options: Annotated[list[FeedbackOptionDTO], Field(min_length=1)]


class FeynmanDecoyDTO(StageModel):
    text: BodyText
    decoy_reason: BodyText


class FeynmanSkeletonDTO(TeachingStageDTO):
    kind: Literal['feynman_skeleton']
    title: ShortText
    lead: BodyText
    required_blocks: Annotated[list[BodyText], Field(min_length=2)]
    decoy_blocks: Annotated[list[FeynmanDecoyDTO], Field(min_length=2)]
    model_answer_note: BodyText


class DiagramPartDTO(StageModel):
    label: ShortText
    analogy: BodyText
    related_nodes: list[ShortText] = Field(default_factory=list)


class DiagramAnatomyDTO(TeachingStageDTO):
    kind: Literal['diagram_anatomy']
    title: ShortText
    lead: BodyText
    parts: Annotated[list[DiagramPartDTO], Field(min_length=2)]
    connect_in_order: bool = False


class BalancePresetDTO(StageModel):
    label: ShortText
    values: Annotated[list[FiniteFloat], Field(min_length=3, max_length=3)]
    feedback: BodyText
    flow: list[ShortText] = Field(default_factory=list)


class BalanceSimDTO(TeachingStageDTO):
    kind: Literal['balance_sim']
    title: ShortText
    subtitle: BodyText
    official_label: _text(120, optional=True) = ''
    metric_labels: Annotated[list[ShortText], Field(min_length=3, max_length=3)]
    presets: Annotated[list[BalancePresetDTO], Field(min_length=3, max_length=3)]


def _graph_edge(edges, source_id, target_id):
    edge_id = f'edge_{len(edges) + 1}'
    edges.append({'id': edge_id, 'source_id': source_id, 'target_id': target_id})
    return edge_id


def _flow_canvas(labels):
    nodes = [{'id': f'node_{i}', 'label': label} for i, label in enumerate(labels, 1)]
    edges = []
    for left, right in zip(nodes, nodes[1:]):
        _graph_edge(edges, left['id'], right['id'])
    return nodes, edges


def _diagram_anatomy(stage, atom_id):
    parts = []
    nodes = []
    edges = []
    previous_id = None
    for part in stage['parts']:
        node_id = f'node_{len(nodes) + 1}'
        nodes.append({'id': node_id, 'label': part['label']})
        highlights = [node_id]
        if stage.get('connect_in_order') and previous_id:
            highlights.append(_graph_edge(edges, previous_id, node_id))
        for label in part.get('related_nodes', ()):
            related_id = f'node_{len(nodes) + 1}'
            nodes.append({'id': related_id, 'label': label})
            highlights.extend([related_id, _graph_edge(edges, node_id, related_id)])
        parts.append({'id': f'part_{len(parts) + 1}', 'label': part['label'],
                      'analogy': part['analogy'], 'highlight_ids': highlights})
        previous_id = node_id
    render = {key: val for key, val in stage.items() if key not in ('parts', 'connect_in_order')}
    return {**render, 'layout': 'node_edge', 'canvas_data': {'nodes': nodes, 'edges': edges}, 'parts': parts}


def _parallel_anatomy(stage):
    """Part order controls presentation only. Each dimension answers the same question."""
    labels = {part['label'].strip() for part in stage['parts']}
    if len(labels) != len(stage['parts']):
        raise ValueError('并列维度的 label 必须互不相同。')
    root = stage['title'].strip()
    node_ids = {root: 'node_1'}
    edges = []
    for index, part in enumerate(stage['parts'], 1):
        label = part['label'].strip()
        node_id = node_ids.setdefault(label, f'node_{len(node_ids) + 1}')
        highlights = [node_id]
        if label != root:
            highlights.append(_graph_edge(edges, node_ids[root], node_id))
        # A repeated dimension is already attached to the root, never a child of a peer.
        for child in dict.fromkeys(value.strip() for value in part.pop('related_nodes', ())):
            if child == root or child in labels:
                continue
            child_id = node_ids.setdefault(child, f'node_{len(node_ids) + 1}')
            highlights.extend([child_id, _graph_edge(edges, node_id, child_id)])
        part.update(id=f'part_{index}', highlight_ids=highlights)
    nodes = [{'id': node_id, 'label': label} for label, node_id in node_ids.items()]
    stage.pop('connect_in_order', None)
    return {**stage, 'layout': 'node_edge', 'canvas_data': {'nodes': nodes, 'edges': edges}}


def _balance_sim(stage, atom_id):
    presets = []
    for preset in stage['presets']:
        metrics = [
            {'label': label, 'value': value}
            for label, value in zip(stage['metric_labels'], preset['values'], strict=True)
        ]
        nodes, edges = _flow_canvas(preset.get('flow', ()))
        presets.append({'label': preset['label'], 'feedback': preset['feedback'],
                        'params': {'metrics': metrics}, 'nodes': nodes, 'edges': edges})
    render = {key: val for key, val in stage.items() if key not in ('metric_labels', 'presets')}
    return {**render, 'preset_engine': 'discrete_states', 'presets': presets, 'initial_preset': 0}

class BuilderSlotDTO(StageModel):
    label: ShortText
    role: Literal['locked', 'target', 'selected_target', 'selected_decoy', 'decoy']
    children: list['BuilderSlotDTO'] = Field(default_factory=list)


class SlotBuilderDTO(TeachingStageDTO):
    kind: Literal['slot_builder']
    layout: CanvasLayout
    prompt: BodyText
    slots: Annotated[list[BuilderSlotDTO], Field(min_length=1)]
    reveal_term: ShortText
    reveal_note: BodyText
    wrong_hint: BodyText


def _slot_builder(stage, atom_id):
    """Flatten a slot tree and derive the renderer's three membership lists."""
    slots, locked_ids, target_ids, initial_ids = [], [], [], []

    def append_slot(slot, parent_id=''):
        slot_id = f'slot_{len(slots) + 1}'
        payload = {'id': slot_id, 'label': slot['label']}
        if parent_id:
            payload['parent_id'] = parent_id
        slots.append(payload)
        role = slot['role']
        if role == 'locked':
            locked_ids.append(slot_id)
        if role in ('locked', 'target', 'selected_target'):
            target_ids.append(slot_id)
        if role in ('selected_target', 'selected_decoy'):
            initial_ids.append(slot_id)
        for child in slot.get('children', ()):
            append_slot(child, slot_id)

    for root in stage['slots']:
        append_slot(root)
    return {
        **stage, 'slots': slots, 'locked_ids': locked_ids, 'target_ids': target_ids,
        'initial_ids': initial_ids,
    }


TraceToneDTO = Literal['', 'focus', 'swap', 'sorted']


class TraceItemDTO(StageModel):
    label: ShortText
    occupied: bool = True
    tone: TraceToneDTO = ''
    pointer_labels: list[ShortText] = Field(default_factory=list)
    children: list['TraceChildDTO'] = Field(default_factory=list)


class TraceChildDTO(StageModel):
    item: TraceItemDTO
    edge_highlight: TraceToneDTO = ''


class TraceFrameDTO(StageModel):
    items: Annotated[list[TraceItemDTO], Field(min_length=1)]
    caption: BodyText


class StepTraceDTO(TeachingStageDTO):
    kind: Literal['step_trace']
    layout: CanvasLayout
    title: ShortText
    lead: BodyText
    frames: Annotated[list[TraceFrameDTO], Field(min_length=2)]


def _step_trace(stage, atom_id):
    """Derive frame-local relationships while keeping repeated visual elements stable."""
    node_ids, edge_ids = {}, {}
    frame_items = []

    for frame in stage['frames']:
        occurrences = Counter()
        items, edges, pointers, highlights = [], [], [], []

        def append_item(item, parent_id='', edge_highlight=''):
            label = item['label']
            occurrences[label] += 1
            item_key = (label, occurrences[label])
            item_id = node_ids.setdefault(item_key, f'node_{len(node_ids) + 1}')
            items.append({'id': item_id, 'label': label, 'occupied': item.get('occupied', True)})
            if tone := item.get('tone'):
                highlights.append({'item_id': item_id, 'state': tone})
            pointers.extend({'item_id': item_id, 'label': pointer} for pointer in item.get('pointer_labels', ()))
            if parent_id:
                edge_key = (parent_id, item_id)
                edge_id = edge_ids.setdefault(edge_key, f'edge_{len(edge_ids) + 1}')
                edges.append({'id': edge_id, 'source_id': parent_id, 'target_id': item_id})
                if edge_highlight:
                    highlights.append({'item_id': edge_id, 'state': edge_highlight})
            for child in item.get('children', ()):
                append_item(child['item'], item_id, child.get('edge_highlight', ''))

        for item in frame['items']:
            append_item(item)
        frame_items.append({
            'caption': frame['caption'], 'items': items, 'edges': edges,
            'pointers': pointers, 'highlights': highlights,
        })
    return {**stage, 'frames': frame_items}



def _seeded_ids(items, *, atom_id, salt, prefix):
    Random(f'{atom_id}:{salt}').shuffle(items)
    return [{**item, 'id': f'{prefix}{index}'} for index, item in enumerate(items, 1)]


def _answer_options(container, *, atom_id, salt, answer_key='correct_option', answer_flag='is_correct'):
    correct = container.pop(answer_key)
    distractors = container.pop('distractor_options')
    options = [{**correct, answer_flag: True}, *({**item, answer_flag: False} for item in distractors)]
    return _seeded_ids(options, atom_id=atom_id, salt=salt, prefix='opt_')


def _scenario_duel(stage, atom_id):
    stage['options'] = _answer_options(
        stage, atom_id=atom_id, salt='duel', answer_key='optimal_option', answer_flag='is_optimal',
    )
    gate = stage['reason_gate']
    gate['options'] = _answer_options(gate, atom_id=atom_id, salt='duel-reason')
    flow = stage.pop('canvas_flow', [])
    if flow:
        nodes, edges = _flow_canvas(node['label'] for node in flow)
        stage['canvas_data'] = {'nodes': nodes, 'edges': edges}
        stage['reveal_highlight_ids'] = [
            node['id'] for node, entry in zip(nodes, flow) if entry.get('highlight_on_reveal')
        ]
    return stage


def _spot_the_trap(stage, atom_id):
    transfer = stage['transfer_check']
    transfer['distractor_options'] = [transfer.pop('distractor_option'), *transfer.pop('more_distractors', [])]
    transfer['options'] = _answer_options(transfer, atom_id=atom_id, salt='trap-transfer')
    passage = stage['trap_passage']
    segments = [
        {'text': text, 'is_bug': False, 'clickable': True}
        for text in [passage.pop('lead_segment'), *passage.pop('more_lead_segments', [])]
    ]
    segments.append({**passage.pop('bug_segment'), 'is_bug': True, 'clickable': True})
    passage['segments'] = _seeded_ids(segments, atom_id=atom_id, salt='trap-segments', prefix='seg_')
    return stage


def _asset_sort(stage, atom_id):
    items = []
    for index, bucket in enumerate(stage['buckets'], 1):
        bucket_id = bucket['id'] = f'b{index}'
        items.extend({**item, 'target_bucket_id': bucket_id} for item in bucket.pop('items'))
    stage['items'] = _seeded_ids(items, atom_id=atom_id, salt='asset-items', prefix='item_')
    return stage


def _decision_probe(stage, atom_id):
    stage['options'] = _answer_options(stage, atom_id=atom_id, salt='decision-probe')
    return stage


def _faded_derivation(stage, atom_id):
    stage['steps'] = [
        *stage.pop('lead_steps'), {**stage.pop('gap_step'), 'is_gap': True}, *stage.pop('followup_steps', []),
    ]
    stage['gap_options'] = _answer_options(stage, atom_id=atom_id, salt='derivation-gap')
    return stage


def _feynman_skeleton(stage, atom_id):
    blocks = [
        *({'text': text, 'is_required': True} for text in stage.pop('required_blocks')),
        *({**decoy, 'is_required': False} for decoy in stage.pop('decoy_blocks')),
    ]
    stage['blocks'] = _seeded_ids(blocks, atom_id=atom_id, salt='skeleton-blocks', prefix='block_')
    return stage




STAGE_GENERATION_MODELS = {
    'scenario_duel': ScenarioDuelDTO,
    'balance_sim': BalanceSimDTO,
    'spot_the_trap': SpotTheTrapDTO,
    'asset_sort': AssetSortDTO,
    'diagram_anatomy': DiagramAnatomyDTO,
    'slot_builder': SlotBuilderDTO,
    'step_trace': StepTraceDTO,
    'faded_derivation': FadedDerivationDTO,
    'decision_probe': DecisionProbeDTO,
    'feynman_skeleton': FeynmanSkeletonDTO,
}

_STAGE_ADAPTERS = {
    'scenario_duel': _scenario_duel,
    'balance_sim': _balance_sim,
    'spot_the_trap': _spot_the_trap,
    'asset_sort': _asset_sort,
    'diagram_anatomy': _diagram_anatomy,
    'slot_builder': _slot_builder,
    'step_trace': _step_trace,
    'faded_derivation': _faded_derivation,
    'decision_probe': _decision_probe,
    'feynman_skeleton': _feynman_skeleton,
}


def adapt_stage_dto(stage: dict, *, atom_id: int, knowledge_logic: dict | None = None) -> dict:
    """Generate render IDs, references and answer flags from a validated DTO."""
    kind = stage.get('kind')
    if kind not in STAGE_GENERATION_MODELS:
        raise ValueError('Expected a registered teaching primitive')
    # Keep original prose so the existing render-side repair and checks can observe it.
    STAGE_GENERATION_MODELS[kind].model_validate(stage, context={'stage_local': True})
    stage = deepcopy(stage)
    if kind == 'diagram_anatomy' and knowledge_logic is not None and knowledge_logic['type'] in (
        '并列比较', '多条件综合判断',
    ):
        return _parallel_anatomy(stage)
    return _STAGE_ADAPTERS[kind](stage, atom_id)
