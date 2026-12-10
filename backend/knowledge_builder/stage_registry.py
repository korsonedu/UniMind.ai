"""Typed v2 stage scripts and stage-local normalization for micro-lessons."""

import html
import logging
import math
import re
from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, FiniteFloat, ValidationError, model_validator
from pydantic_core import PydanticCustomError

from ai_engine.tool_run import decode_tool_arguments

logger = logging.getLogger(__name__)

MAX_STAGES = 8
MAX_INLINE_TERMS = 8
_MAX_SCRIPT_CHARS = 128_000
_JSON_FENCE = re.compile(r'\A```(?:json)?\s*([\s\S]*?)\s*```\Z', re.I)
_DASHES = re.compile(r'[-‐‑‒–—―−－…]+')
_BOILERPLATE = re.compile(r'需(?:要)?结合.{0,100}?场景验证|忽略(?:了)?前提条件[，,、]?(?:就)?直接套用|核心在于把握')
_PLACEHOLDER = re.compile(r'\{[^{}]*\}')
_INVALID_JSONB_TEXT = re.compile(r'[\x00\ud800-\udfff]')
_CLASSIFICATION_CUE = re.compile(
    r'分类|辨析|归类|分到哪|属于(?:哪|什么)|算(?:哪|什么)|哪(?:一)?类|'
    r'哪(?:一)?种(?:树|类型|类别|结构|形态)|罪名|定性|鉴别诊断|'
    r'\b(?:classify|categorize|distinguish|which (?:type|class|category))\b',
    re.I,
)
_CATEGORY_LABEL = re.compile(r'[\u3400-\u9fffA-Za-z0-9_+ /-]{2,30}')
_GENERIC_ALTERNATIVE = re.compile(
    r'^(?:是$|否$|不属于|都(?:是|不)|既(?:是|不)|均(?:不|是)|两(?:者|种|类)|皆|上述|无法|不能|'
    r'不一定|none\b|neither\b|both\b|all\b|yes\b|no\b)',
    re.I,
)
_ACTION_LABEL = re.compile(
    r'^(?:先|再|立即|直接|继续|停止|保留|扔掉|删除|移除|检查|核对|重启|调整|启用|禁用|'
    r'\b(?:keep|remove|check|restart|enable|disable|stop|continue)\b)',
    re.I,
)
_BINARY_TREE_CATEGORIES = ('满二叉树', '完全二叉树')
_COMBINED_BINARY_TREE_LABEL = re.compile(r'满(?:[/／、]|与|和|或)完全二叉树')
_MAX_ASSESSMENT_TERMS = 32


def _prose(value, limit: int):
    if not isinstance(value, str):
        return value
    value = (html.unescape(value) if '&' in value else value).strip()
    if _INVALID_JSONB_TEXT.search(value):
        raise PydanticCustomError('invalid_unicode', 'Text must contain valid JSONB characters')
    if len(value) <= limit:
        return value
    return value[:limit - 1].rstrip() + '…'


def _text(limit: int, *, optional: bool = False):
    return Annotated[str, BeforeValidator(lambda value: _prose(value, limit)),
                     Field(min_length=0 if optional else 1, max_length=limit)]


Identifier = Annotated[str, Field(pattern=r'^[A-Za-z0-9][A-Za-z0-9_-]{0,39}$')]
ShortText = _text(120)
BodyText = _text(400)
Ratio = Annotated[FiniteFloat, Field(gt=0)]
Unit = Annotated[FiniteFloat, Field(ge=0, le=1)]


class StageModel(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


def _unique(values, code: str):
    if len(values) != len(set(values)):
        raise PydanticCustomError(code, 'Values must be unique')


def _one_answer(options):
    _unique([option.id for option in options], 'duplicate_option_id')
    if sum(option.is_correct for option in options) != 1:
        raise PydanticCustomError('wrong_correct_count', 'Expected exactly one correct option')


class DuelOption(StageModel):
    id: Identifier
    icon: _text(12)
    title: ShortText
    desc: ShortText
    is_optimal: bool


class ReasonOption(StageModel):
    id: Identifier
    label: ShortText
    is_correct: bool
    misconception_tag: _text(80, optional=True) = ''


class ReasonGate(StageModel):
    question: BodyText
    options: Annotated[list[ReasonOption], Field(min_length=2, max_length=4)]

    @model_validator(mode='after')
    def check_options(self):
        _one_answer(self.options)
        return self


# The strict provider requires concrete types for optional fields. Empty defaults
# are accepted in its response and omitted from the normalized script.
class InlineTerm(StageModel):
    term: _text(30)
    definition: BodyText
    good_example: _text(120, optional=True) = ''
    bad_example: _text(120, optional=True) = ''


class TeachingStage(StageModel):
    inline_terms: Annotated[list[InlineTerm], Field(max_length=MAX_INLINE_TERMS)] = Field(default_factory=list)

    @model_validator(mode='after')
    def check_inline_terms(self):
        _unique([term.term for term in self.inline_terms], 'duplicate_inline_term')
        return self


CanvasLayout = Literal['node_edge', 'slots']
CanvasTone = Literal['focus', 'swap', 'sorted']


class CanvasItem(StageModel):
    id: Identifier
    label: ShortText
    tone: CanvasTone | Literal[''] = ''
    occupied: bool = True


class CanvasEdge(StageModel):
    id: Identifier
    source_id: Identifier
    target_id: Identifier


CanvasItems = Annotated[list[CanvasItem], Field(max_length=20)]
NonEmptyCanvasItems = Annotated[list[CanvasItem], Field(min_length=1, max_length=20)]
CanvasEdges = Annotated[list[CanvasEdge], Field(max_length=40)]


def _canvas_ids(items, edges=()):
    node_ids = {item.id for item in items}
    ids = [item.id for item in items] + [edge.id for edge in edges]
    _unique(ids, 'duplicate_canvas_id')
    if any(edge.source_id not in node_ids or edge.target_id not in node_ids for edge in edges):
        raise PydanticCustomError('invalid_edge_endpoint', 'Every edge must connect declared nodes')
    return set(ids)


class NodeEdgeData(StageModel):
    nodes: CanvasItems
    edges: CanvasEdges

    @model_validator(mode='after')
    def check_graph(self):
        _canvas_ids(self.nodes, self.edges)
        return self


class SlotsData(StageModel):
    slots: NonEmptyCanvasItems

    @model_validator(mode='after')
    def check_slots(self):
        _canvas_ids(self.slots)
        return self


class CompareRow(StageModel):
    dim: _text(40)
    left: ShortText
    right: ShortText


class Reveal(StageModel):
    summary: _text(60)
    inline_terms: Annotated[list[InlineTerm], Field(min_length=1, max_length=4)]
    compare_rows: Annotated[list[CompareRow], Field(min_length=1, max_length=6)]
    left_title: _text(60)
    right_title: _text(60)
    folded_narration: _text(1000, optional=True) = ''

    @model_validator(mode='after')
    def check_terms_and_rows(self):
        _unique([term.term for term in self.inline_terms], 'duplicate_inline_term')
        _unique([row.dim for row in self.compare_rows], 'duplicate_compare_dimension')
        if any(term.term not in self.summary for term in self.inline_terms):
            raise PydanticCustomError('missing_inline_term', 'Every inline term must occur in the summary')
        return self


class ScenarioDuelStage(TeachingStage):
    kind: Literal['scenario_duel']
    prompt: _text(45)
    subtitle: _text(400, optional=True) = ''
    options: Annotated[list[DuelOption], Field(min_length=2, max_length=4)]
    reason_gate: ReasonGate
    reveal: Reveal
    canvas_data: NodeEdgeData = Field(default_factory=lambda: NodeEdgeData(nodes=[], edges=[]))
    reveal_highlight_ids: Annotated[list[Identifier], Field(max_length=20)] = Field(default_factory=list)

    @model_validator(mode='after')
    def check_optimal(self):
        _unique([option.id for option in self.options], 'duplicate_option_id')
        if sum(option.is_optimal for option in self.options) != 1:
            raise PydanticCustomError('wrong_optimal_count', 'Expected exactly one optimal option')
        if self.reveal_highlight_ids:
            _unique(self.reveal_highlight_ids, 'duplicate_highlight_id')
            if not set(self.reveal_highlight_ids) <= _canvas_ids(
                self.canvas_data.nodes, self.canvas_data.edges,
            ):
                raise PydanticCustomError('invalid_highlight_id', 'Highlight must reference a canvas element')
        return self


class GreshamRatioParams(StageModel):
    official_ratio: Ratio
    market_ratio: Ratio

    @model_validator(mode='after')
    def check_range(self):
        high = max(self.official_ratio, self.market_ratio)
        low = min(self.official_ratio, self.market_ratio)
        if not math.isfinite((high - low) / low * 100):
            raise PydanticCustomError('unrepresentable_ratio', 'Ratio must be representable')
        return self


class LinearTradeoffParams(StageModel):
    slope: FiniteFloat
    intercept: FiniteFloat
    input: FiniteFloat

    @model_validator(mode='after')
    def check_range(self):
        if not math.isfinite(self.intercept + self.slope * self.input):
            raise PydanticCustomError('unrepresentable_tradeoff', 'Tradeoff must be representable')
        return self


class MultiplierFlowParams(StageModel):
    reserve_ratio: Unit
    excess_reserve_ratio: Unit
    cash_ratio: Unit

    @model_validator(mode='after')
    def check_reserves(self):
        reserves = self.reserve_ratio + self.excess_reserve_ratio
        denominator = reserves + self.cash_ratio
        if reserves > 1 or denominator == 0 or not math.isfinite((1 + self.cash_ratio) / denominator):
            raise PydanticCustomError('invalid_multiplier_ratios', 'Expected valid reserve and cash ratios')
        return self


_ENGINE_PARAMS = {
    'gresham_ratio': GreshamRatioParams,
    'linear_tradeoff': LinearTradeoffParams,
    'multiplier_flow': MultiplierFlowParams,
}


class BalancePreset(StageModel):
    label: ShortText
    params: GreshamRatioParams | LinearTradeoffParams | MultiplierFlowParams
    headline: _text(44)
    hoard_text: ShortText
    dominant_text: ShortText
    loss_text: ShortText


class BalanceSimStage(TeachingStage):
    kind: Literal['balance_sim']
    preset_engine: Literal['gresham_ratio', 'linear_tradeoff', 'multiplier_flow']
    title: ShortText
    subtitle: BodyText
    official_label: ShortText
    presets: Annotated[list[BalancePreset], Field(min_length=3, max_length=3)]
    initial_preset: Annotated[int, Field(ge=0, le=2)] = 0

    @model_validator(mode='after')
    def check_presets(self):
        param_type = _ENGINE_PARAMS[self.preset_engine]
        _unique([preset.label for preset in self.presets], 'duplicate_preset_label')
        gresham = self.preset_engine == 'gresham_ratio'
        required = '{percent}' if gresham else '{value}'
        allowed = {required, '{difference}'} if gresham else {required}
        for preset in self.presets:
            if not isinstance(preset.params, param_type):
                raise PydanticCustomError('invalid_preset_params', 'Parameters must match the preset engine')
            fields = set(_PLACEHOLDER.findall(preset.loss_text))
            if required not in fields or fields - allowed:
                raise PydanticCustomError('invalid_loss_template', 'Use the engine’s computed metric placeholders')
        if gresham and len({preset.params.official_ratio for preset in self.presets}) != 1:
            raise PydanticCustomError('different_official_ratio', 'Official ratio must stay fixed across presets')
        return self


class DiscreteMetric(StageModel):
    label: ShortText
    value: FiniteFloat


class DiscreteStatesParams(StageModel):
    metrics: Annotated[list[DiscreteMetric], Field(min_length=3, max_length=3)]

    @model_validator(mode='after')
    def check_metrics(self):
        _unique([metric.label for metric in self.metrics], 'duplicate_metric_label')
        return self


class DiscreteBalancePreset(StageModel):
    label: ShortText
    params: DiscreteStatesParams
    feedback: BodyText
    nodes: CanvasItems = Field(default_factory=list)
    edges: CanvasEdges = Field(default_factory=list)

    @model_validator(mode='after')
    def check_graph(self):
        _canvas_ids(self.nodes, self.edges)
        return self


class DiscreteBalanceSimStage(TeachingStage):
    kind: Literal['balance_sim']
    preset_engine: Literal['discrete_states']
    title: ShortText
    subtitle: BodyText
    official_label: _text(120, optional=True) = ''
    presets: Annotated[list[DiscreteBalancePreset], Field(min_length=3, max_length=3)]
    initial_preset: Annotated[int, Field(ge=0, le=2)] = 0

    @model_validator(mode='after')
    def check_presets(self):
        _unique([preset.label for preset in self.presets], 'duplicate_preset_label')
        labels = [metric.label for metric in self.presets[0].params.metrics]
        if any([metric.label for metric in preset.params.metrics] != labels for preset in self.presets[1:]):
            raise PydanticCustomError('different_metric_labels', 'Metric labels and order must match across presets')
        return self


class TransferOption(StageModel):
    id: Identifier
    label: ShortText
    is_correct: bool
    feedback: BodyText


class TransferCheck(StageModel):
    prompt: BodyText
    options: Annotated[list[TransferOption], Field(min_length=2, max_length=4)]

    @model_validator(mode='after')
    def check_options(self):
        _one_answer(self.options)
        return self


class TrapSegment(StageModel):
    id: Identifier
    text: BodyText
    is_bug: bool
    fix_note: _text(400, optional=True) = ''
    clickable: bool = True


class TrapPassage(StageModel):
    segments: Annotated[list[TrapSegment], Field(min_length=2, max_length=12)]

    @model_validator(mode='after')
    def check_segments(self):
        _unique([segment.id for segment in self.segments], 'duplicate_segment_id')
        bugs = [segment for segment in self.segments if segment.is_bug]
        if len(bugs) != 1:
            raise PydanticCustomError('wrong_bug_count', 'Expected exactly one bug')
        if not bugs[0].clickable or not bugs[0].fix_note:
            raise PydanticCustomError('invalid_bug_segment', 'Bug must be clickable and have a correction')
        if not any(segment.clickable and not segment.is_bug for segment in self.segments):
            raise PydanticCustomError('missing_trap_decoy', 'Expected a clickable correct statement')
        return self


class SpotTheTrapStage(TeachingStage):
    kind: Literal['spot_the_trap']
    title: _text(120, optional=True) = ''
    transfer_check: TransferCheck
    trap_passage: TrapPassage


class AssetBucket(StageModel):
    id: Identifier
    title: ShortText
    sub: ShortText


class SortableAsset(StageModel):
    id: Identifier
    label: ShortText
    target_bucket_id: Identifier
    wrong_hint: BodyText


class AssetSortStage(TeachingStage):
    kind: Literal['asset_sort']
    prompt: BodyText
    subtitle: _text(400, optional=True) = ''
    buckets: Annotated[list[AssetBucket], Field(min_length=2, max_length=6)]
    items: Annotated[list[SortableAsset], Field(min_length=1, max_length=12)]

    @model_validator(mode='after')
    def check_targets(self):
        bucket_ids = [bucket.id for bucket in self.buckets]
        _unique(bucket_ids, 'duplicate_bucket_id')
        _unique([item.id for item in self.items], 'duplicate_asset_id')
        targets = set(bucket_ids)
        if any(item.target_bucket_id not in targets for item in self.items):
            raise PydanticCustomError('invalid_target_bucket', 'Asset target must reference a bucket')
        return self


class AnatomyPart(StageModel):
    id: Identifier
    label: ShortText
    highlight_ids: Annotated[list[Identifier], Field(min_length=1, max_length=20)]
    analogy: BodyText


class DiagramAnatomyStage(TeachingStage):
    kind: Literal['diagram_anatomy']
    layout: CanvasLayout
    title: ShortText
    lead: BodyText
    canvas_data: NodeEdgeData | SlotsData
    parts: Annotated[list[AnatomyPart], Field(min_length=2, max_length=5)]

    @model_validator(mode='after')
    def check_parts(self):
        if self.layout == 'node_edge' and isinstance(self.canvas_data, NodeEdgeData):
            ids = _canvas_ids(self.canvas_data.nodes, self.canvas_data.edges)
        elif self.layout == 'slots' and isinstance(self.canvas_data, SlotsData):
            ids = _canvas_ids(self.canvas_data.slots)
        else:
            raise PydanticCustomError('invalid_canvas_layout', 'Canvas data must match the layout')
        _unique([part.id for part in self.parts], 'duplicate_part_id')
        for part in self.parts:
            _unique(part.highlight_ids, 'duplicate_highlight_id')
            if not set(part.highlight_ids) <= ids:
                raise PydanticCustomError('invalid_highlight_id', 'Part highlights must reference canvas elements')
        return self


class BuilderSlot(StageModel):
    id: Identifier
    label: ShortText
    parent_id: Identifier | Literal[''] = ''


class BuildWarmup(StageModel):
    prompt: BodyText
    target_ids: Annotated[list[Identifier], Field(min_length=1, max_length=20)]
    reveal_term: ShortText
    reveal_note: BodyText


class SlotBuilderStage(TeachingStage):
    kind: Literal['slot_builder']
    layout: CanvasLayout
    prompt: BodyText
    slots: Annotated[list[BuilderSlot], Field(min_length=1, max_length=20)]
    locked_ids: Annotated[list[Identifier], Field(max_length=20)]
    target_ids: Annotated[list[Identifier], Field(min_length=1, max_length=20)]
    reveal_term: ShortText
    reveal_note: BodyText
    wrong_hint: BodyText
    warmup: BuildWarmup | Literal[''] = ''
    initial_ids: Annotated[list[Identifier], Field(max_length=20)] = Field(default_factory=list)

    @model_validator(mode='after')
    def check_slots(self):
        parents = {slot.id: slot.parent_id for slot in self.slots}
        _unique([slot.id for slot in self.slots], 'duplicate_slot_id')
        _unique(self.locked_ids, 'duplicate_locked_id')
        _unique(self.target_ids, 'duplicate_target_id')
        locked, target = set(self.locked_ids), set(self.target_ids)
        if not locked <= target <= parents.keys():
            raise PydanticCustomError('invalid_slot_target', 'Locked slots must be targets and all targets must exist')
        _unique(self.initial_ids, 'duplicate_initial_id')
        if not set(self.initial_ids) <= parents.keys() - locked:
            raise PydanticCustomError('invalid_initial_slot', 'Extra initial slots must exist and be unlocked')
        if self.warmup:
            _unique(self.warmup.target_ids, 'duplicate_target_id')
            warmup_target = set(self.warmup.target_ids)
            if not locked <= warmup_target <= parents.keys() or warmup_target == target:
                raise PydanticCustomError(
                    'invalid_warmup_target', 'Warmup must have a distinct target containing only declared slots and every lock',
                )
        for slot in self.slots:
            seen = {slot.id}
            parent = slot.parent_id
            while parent:
                if parent not in parents or parent in seen:
                    raise PydanticCustomError('invalid_slot_parent', 'Slot parents must exist and cannot form cycles')
                seen.add(parent)
                parent = parents[parent]
        return self


class TracePointer(StageModel):
    item_id: Identifier
    label: ShortText


class TraceHighlight(StageModel):
    item_id: Identifier
    state: CanvasTone


class TraceFrame(StageModel):
    items: NonEmptyCanvasItems
    edges: CanvasEdges = Field(default_factory=list)
    pointers: Annotated[list[TracePointer], Field(max_length=20)]
    highlights: Annotated[list[TraceHighlight], Field(max_length=20)]
    caption: BodyText

    @model_validator(mode='after')
    def check_references(self):
        ids = _canvas_ids(self.items, self.edges)
        item_ids = {item.id for item in self.items}
        _unique([highlight.item_id for highlight in self.highlights], 'duplicate_highlight_id')
        if any(pointer.item_id not in item_ids for pointer in self.pointers):
            raise PydanticCustomError('invalid_pointer_id', 'Pointer must reference a canvas item')
        if any(highlight.item_id not in ids for highlight in self.highlights):
            raise PydanticCustomError('invalid_highlight_id', 'Highlight must reference a canvas element')
        return self


class StepTraceStage(TeachingStage):
    kind: Literal['step_trace']
    layout: CanvasLayout
    title: ShortText
    lead: BodyText
    frames: Annotated[list[TraceFrame], Field(min_length=2, max_length=6)]

    @model_validator(mode='after')
    def check_layout(self):
        if self.layout == 'slots' and any(frame.edges for frame in self.frames):
            raise PydanticCustomError('invalid_trace_layout', 'Only node-edge frames can contain edges')
        return self


class FeedbackOption(ReasonOption):
    feedback: BodyText


FeedbackOptions = Annotated[list[FeedbackOption], Field(min_length=2, max_length=4)]


class DerivationStep(StageModel):
    label: ShortText
    expr: BodyText
    is_gap: bool = False


class FadedDerivationStage(TeachingStage):
    kind: Literal['faded_derivation']
    title: ShortText
    lead: BodyText
    steps: Annotated[list[DerivationStep], Field(min_length=1, max_length=12)]
    gap_options: FeedbackOptions

    @model_validator(mode='after')
    def check_gap(self):
        if sum(step.is_gap for step in self.steps) != 1:
            raise PydanticCustomError('wrong_gap_count', 'Expected exactly one derivation gap')
        _one_answer(self.gap_options)
        return self


class DecisionClue(StageModel):
    title: ShortText
    body: BodyText


class DecisionProbeStage(TeachingStage):
    kind: Literal['decision_probe']
    title: ShortText
    lead: BodyText
    clues: Annotated[list[DecisionClue], Field(min_length=2, max_length=4)]
    options: FeedbackOptions

    @model_validator(mode='after')
    def check_options(self):
        _one_answer(self.options)
        return self


class SkeletonBlock(StageModel):
    id: Identifier
    text: BodyText
    is_required: bool
    decoy_reason: _text(400, optional=True) = ''


class FeynmanSkeletonStage(TeachingStage):
    kind: Literal['feynman_skeleton']
    title: ShortText
    lead: BodyText
    blocks: Annotated[list[SkeletonBlock], Field(min_length=4, max_length=8)]
    model_answer_note: BodyText

    @model_validator(mode='after')
    def check_blocks(self):
        _unique([block.id for block in self.blocks], 'duplicate_block_id')
        required_count = sum(block.is_required for block in self.blocks)
        if required_count < 2 or required_count == len(self.blocks):
            raise PydanticCustomError('invalid_skeleton_mix', 'Expected at least two required blocks and one decoy')
        return self


class CustomSandboxStage(StageModel):
    kind: Literal['custom_sandbox']


StageItem = (
    ScenarioDuelStage | BalanceSimStage | DiscreteBalanceSimStage | SpotTheTrapStage | AssetSortStage
    | DiagramAnatomyStage | SlotBuilderStage | StepTraceStage | FadedDerivationStage
    | DecisionProbeStage | FeynmanSkeletonStage | CustomSandboxStage
)


class StageScript(StageModel):
    schema_version: Literal['v2']
    stages: Annotated[list[StageItem], Field(max_length=MAX_STAGES)]
    assessment_terms: Annotated[list[_text(30)], Field(max_length=_MAX_ASSESSMENT_TERMS)] = Field(default_factory=list)


STAGE_REGISTRY = {
    'scenario_duel': ScenarioDuelStage,
    'balance_sim': BalanceSimStage,
    'spot_the_trap': SpotTheTrapStage,
    'asset_sort': AssetSortStage,
    'diagram_anatomy': DiagramAnatomyStage,
    'slot_builder': SlotBuilderStage,
    'step_trace': StepTraceStage,
    'faded_derivation': FadedDerivationStage,
    'decision_probe': DecisionProbeStage,
    'feynman_skeleton': FeynmanSkeletonStage,
    'custom_sandbox': CustomSandboxStage,
}


def stage_script_json_schema() -> dict:
    """Expose the v2 contract using the strict tool transport’s supported enum format."""
    def provider_schema(schema):
        schema = {key: value for key, value in schema.items() if key not in ('title', 'default')}
        if 'const' in schema:
            schema['enum'] = [schema.pop('const')]
        for key in ('$defs', 'properties'):
            if key in schema:
                schema[key] = {name: provider_schema(child) for name, child in schema[key].items()}
        if 'items' in schema:
            schema['items'] = provider_schema(schema['items'])
        if 'anyOf' in schema:
            schema['anyOf'] = [provider_schema(child) for child in schema['anyOf']]
        return schema

    return provider_schema(StageScript.model_json_schema())


def _parse_script(raw):
    if not isinstance(raw, str):
        return raw
    if len(raw) > _MAX_SCRIPT_CHARS:
        return None
    raw = raw.removeprefix('\ufeff').strip()
    fence = _JSON_FENCE.fullmatch(raw)
    if fence:
        raw = fence[1]
    try:
        return decode_tool_arguments(raw, repair_invalid_apostrophes=True)
    except (RecursionError, ValueError):
        return None


def _normalized_words(value: str) -> str:
    return ''.join(value.casefold().split())


def _semantic_error(item):
    if isinstance(item, dict):
        for value in item.values():
            if issue := _semantic_error(value):
                return issue
    elif isinstance(item, list):
        for value in item:
            if issue := _semantic_error(value):
                return issue
    elif isinstance(item, str):
        words = _normalized_words(item)
        if not words or _DASHES.fullmatch(words):
            return 'empty_prose'
        if _BOILERPLATE.search(words):
            return 'boilerplate'
    return None


def _assessment_copy(item: StageModel) -> tuple[list[str], list[str]]:
    if isinstance(item, ScenarioDuelStage):
        questions = [item.prompt, item.subtitle, item.reason_gate.question]
        choices = [text for option in item.options for text in (option.title, option.desc)]
        return questions, choices + [option.label for option in item.reason_gate.options]
    if isinstance(item, SpotTheTrapStage):
        return [item.title, item.transfer_check.prompt], [
            *[option.label for option in item.transfer_check.options],
            *[segment.text for segment in item.trap_passage.segments],
        ]
    if isinstance(item, AssetSortStage):
        return [item.prompt, item.subtitle], [
            *[bucket.title for bucket in item.buckets],
            *[entry.label for entry in item.items],
        ]
    if isinstance(item, DecisionProbeStage):
        return [item.title, item.lead], [option.label for option in item.options]
    if isinstance(item, FadedDerivationStage):
        return [item.title, item.lead], [option.label for option in item.gap_options]
    if isinstance(item, FeynmanSkeletonStage):
        return [item.title, item.lead], [block.text for block in item.blocks]
    if isinstance(item, SlotBuilderStage):
        return [item.warmup.prompt, item.prompt] if item.warmup else [item.prompt], []
    return [], []


def _term_in_copy(term: str, texts: list[str]) -> bool:
    if re.fullmatch(r'[a-z0-9_]+', term):
        pattern = re.compile(rf'(?<![a-z0-9_]){re.escape(term)}(?![a-z0-9_])')
        return any(pattern.search(text.casefold()) for text in texts)
    if term == _BINARY_TREE_CATEGORIES[0] and any(_COMBINED_BINARY_TREE_LABEL.search(_normalized_words(text)) for text in texts):
        return True
    return any(term in _normalized_words(text) for text in texts)


def _assessed_terms(candidates: set[str], texts: list[str]) -> set[str]:
    assessed = set()
    remaining = [_normalized_words(text) for text in texts]
    # A category name such as 完全二叉树 is one term. Check 二叉树 separately only when it stands alone.
    for term in sorted(candidates, key=lambda name: (-len(name), name)):
        if re.fullmatch(r'[a-z0-9_]+', term):
            if _term_in_copy(term, texts):
                assessed.add(term)
        elif any(term in text for text in remaining):
            assessed.add(term)
            remaining = [text.replace(term, '·') for text in remaining]
    return assessed


def _category_labels(item: StageModel) -> set[str]:
    if isinstance(item, ScenarioDuelStage):
        labels = [item.reveal.left_title, item.reveal.right_title]
        if _CLASSIFICATION_CUE.search(item.prompt):
            labels.extend(option.title for option in item.options)
        if _CLASSIFICATION_CUE.search(item.reason_gate.question):
            labels.extend(option.label for option in item.reason_gate.options)
    elif isinstance(item, DecisionProbeStage):
        asks_for_category = _CLASSIFICATION_CUE.search(item.title) or _CLASSIFICATION_CUE.search(item.lead)
        labels = [option.label for option in item.options if asks_for_category or not _ACTION_LABEL.match(option.label)]
    elif isinstance(item, SpotTheTrapStage) and _CLASSIFICATION_CUE.search(item.transfer_check.prompt):
        labels = [option.label for option in item.transfer_check.options]
    else:
        return set()
    names = (re.split(r'[（(：:]', label, maxsplit=1)[0].strip(' 「」“”') for label in labels)
    return {
        _normalized_words(name) for name in names
        if _CATEGORY_LABEL.fullmatch(name) and not _GENERIC_ALTERNATIVE.match(name)
    }


def _glossary(raw) -> tuple[set[str], dict[str, InlineTerm]]:
    names, definitions = set(), {}
    for entry in raw[:_MAX_ASSESSMENT_TERMS] if isinstance(raw, list) else ():
        if not isinstance(entry, dict) or not isinstance(entry.get('term'), str):
            continue
        name = _normalized_words(entry['term'])
        if not name:
            continue
        names.add(name)
        try:
            definition = InlineTerm.model_validate({
                'term': entry['term'],
                'definition': entry.get('definition', entry.get('explanation')),
                **{key: entry[key] for key in ('good_example', 'bad_example') if key in entry},
            })
        except ValidationError:
            continue
        if _normalized_words(definition.term) == name and not _semantic_error(definition.model_dump(exclude_defaults=True)):
            definitions[name] = definition
    return names, definitions


def _anchor_definitions(item: StageModel) -> dict[str, InlineTerm]:
    if isinstance(item, DiagramAnatomyStage):
        glossary = [
            {'term': re.split(r'[（(]', part.label, maxsplit=1)[0].strip(), 'definition': part.analogy}
            for part in item.parts
        ]
    elif isinstance(item, SlotBuilderStage):
        glossary = [{'term': item.reveal_term, 'definition': item.reveal_note}]
        if item.warmup:
            glossary.append({'term': item.warmup.reveal_term, 'definition': item.warmup.reveal_note})
    else:
        return {}
    return _glossary(glossary)[1]


def _zero_jargon_terms(
    item: StageModel,
    learner_level: Literal['novice', 'review'] | None,
    vocabulary: set[str],
    definitions: dict[str, InlineTerm],
    anchored: set[str],
) -> list[InlineTerm] | None:
    questions, choices = _assessment_copy(item)
    texts = [*questions, *choices]
    binary_categories = {term for term in _BINARY_TREE_CATEGORIES if _term_in_copy(term, texts)}
    classification = isinstance(item, (AssetSortStage, DecisionProbeStage)) or bool(
        binary_categories or any(_CLASSIFICATION_CUE.search(text) for text in questions)
    )
    terms = getattr(item, 'inline_terms', [])
    if not (learner_level == 'novice' or classification):
        return terms

    declared = {_normalized_words(term.term) for term in terms}
    if isinstance(item, AssetSortStage):
        # Existing buckets show their definition next to the category name before any choice.
        declared.update(_normalized_words(bucket.title) for bucket in item.buckets)
    candidates = set(vocabulary) | binary_categories
    if classification:
        candidates |= {
            label for label in _category_labels(item)
            if not any(_term_in_copy(term, [label]) for term in candidates)
        }
    assessed = _assessed_terms(candidates, texts) | binary_categories
    # Review can start at the classification exercise and skip the earlier anchors.
    missing = assessed - declared
    if not classification:
        missing -= anchored
    if not missing:
        return terms

    available = definitions.copy()
    if isinstance(item, ScenarioDuelStage):
        available.update({_normalized_words(term.term): term for term in item.reveal.inline_terms})
    if missing - available.keys() or len(terms) + len(missing) > MAX_INLINE_TERMS:
        return None
    return [*terms, *(available[name] for name in sorted(missing))]


def validate_and_normalize_stages(
    raw, *, learner_level: Literal['novice', 'review'] | None = None, key_terms=None,
    core_terms: tuple[str, ...] = (), preserve_indices: bool = False, quarantine_jargon: bool = False,
) -> dict | None:
    """Normalize, quarantine malformed stages, and keep unintroduced jargon out of assessments."""
    raw = _parse_script(raw)
    if not isinstance(raw, dict) or raw.get('schema_version') != 'v2':
        return None
    stages = raw.get('stages')
    if not isinstance(stages, list) or not stages:
        return None
    if len(stages) > MAX_STAGES:
        logger.warning('v2 stage script trimmed: count=%d limit=%d', len(stages), MAX_STAGES)
    stages = stages[:MAX_STAGES]

    terms_raw = raw.get('assessment_terms')
    vocabulary = {
        _normalized_words(term) for term in terms_raw[:_MAX_ASSESSMENT_TERMS]
        if isinstance(term, str) and term.strip()
    } if isinstance(terms_raw, list) else set()
    vocabulary.update(
        _normalized_words(term) for term in core_terms
        if isinstance(term, str) and _CATEGORY_LABEL.fullmatch(term.strip())
    )
    glossary_names, definitions = _glossary(raw.get('key_terms') if key_terms is None else key_terms)
    vocabulary.update(glossary_names)
    candidates = []
    for index, stage in enumerate(stages):
        kind = stage.get('kind') if isinstance(stage, dict) else None
        model = STAGE_REGISTRY.get(kind) if isinstance(kind, str) else None
        if kind == 'balance_sim' and stage.get('preset_engine') == 'discrete_states':
            model = DiscreteBalanceSimStage
        if model is None:
            logger.warning('v2 stage skipped: index=%d reason=unknown_kind', index)
            continue
        try:
            item = model.model_validate(stage)
        except ValidationError as exc:
            error = exc.errors(include_url=False, include_context=False, include_input=False)[0]['type']
            logger.warning('v2 stage skipped: index=%d kind=%s reason=%s', index, kind, error)
            continue

        payload = item.model_dump(mode='json', exclude_defaults=True)
        issue = _semantic_error(payload)
        if not issue and isinstance(item, ScenarioDuelStage):
            if any(_normalized_words(row.left) == _normalized_words(row.right) for row in item.reveal.compare_rows):
                issue = 'identical_compare_cells'
            elif _normalized_words(item.reveal.left_title) == _normalized_words(item.reveal.right_title):
                issue = 'identical_compare_columns'
        if issue:
            logger.warning('v2 stage skipped: index=%d kind=%s reason=%s', index, kind, issue)
            continue
        vocabulary.update(_normalized_words(term.term) for term in getattr(item, 'inline_terms', []))
        if isinstance(item, ScenarioDuelStage):
            vocabulary.update(_normalized_words(term.term) for term in item.reveal.inline_terms)
        anchor_definitions = _anchor_definitions(item)
        vocabulary.update(anchor_definitions)
        candidates.append((index, item, payload, anchor_definitions))

    anchored: set[str] = set()
    validated = [{'kind': 'custom_sandbox'} for _ in stages] if preserve_indices else []
    for index, item, payload, anchor_definitions in candidates:
        terms = _zero_jargon_terms(item, learner_level, vocabulary, definitions, anchored)
        if terms is None:
            logger.warning('v2 stage skipped: index=%d kind=%s reason=jargon_leak', index, item.kind)
            if quarantine_jargon and not preserve_indices:
                validated.append({'kind': 'custom_sandbox'})
            continue
        if terms:
            payload['inline_terms'] = [term.model_dump(mode='json', exclude_defaults=True) for term in terms]
            definitions.update({_normalized_words(term.term): term for term in terms})
        if isinstance(item, ScenarioDuelStage):
            for term in item.reveal.inline_terms:
                definitions.setdefault(_normalized_words(term.term), term)
        anchored.update(anchor_definitions)
        definitions.update(anchor_definitions)
        if preserve_indices:
            validated[index] = payload
        else:
            validated.append(payload)
    return {'schema_version': 'v2', 'stages': validated} if validated else None


def normalize_cached_stages(raw) -> dict | None:
    """Keep persisted indices stable for rendering and evidence keyed by lesson version."""
    return validate_and_normalize_stages(raw, preserve_indices=True)
