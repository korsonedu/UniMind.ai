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
_MAX_SCRIPT_CHARS = 128_000
_JSON_FENCE = re.compile(r'\A```(?:json)?\s*([\s\S]*?)\s*```\Z', re.I)
_DASHES = re.compile(r'[-‐‑‒–—―−－…]+')
_BOILERPLATE = re.compile(r'需(?:要)?结合.{0,100}?场景验证|忽略(?:了)?前提条件[，,、]?(?:就)?直接套用|核心在于把握')
_PLACEHOLDER = re.compile(r'\{[^{}]*\}')
_INVALID_JSONB_TEXT = re.compile(r'[\x00\ud800-\udfff]')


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


class InlineTerm(StageModel):
    term: _text(30)
    definition: BodyText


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


class ScenarioDuelStage(StageModel):
    kind: Literal['scenario_duel']
    prompt: _text(45)
    subtitle: _text(400, optional=True) = ''
    options: Annotated[list[DuelOption], Field(min_length=2, max_length=2)]
    reason_gate: ReasonGate
    reveal: Reveal

    @model_validator(mode='after')
    def check_optimal(self):
        _unique([option.id for option in self.options], 'duplicate_option_id')
        if sum(option.is_optimal for option in self.options) != 1:
            raise PydanticCustomError('wrong_optimal_count', 'Expected exactly one optimal option')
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


class BalanceSimStage(StageModel):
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


class SpotTheTrapStage(StageModel):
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


class AssetSortStage(StageModel):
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


class CustomSandboxStage(StageModel):
    kind: Literal['custom_sandbox']


StageItem = ScenarioDuelStage | BalanceSimStage | SpotTheTrapStage | AssetSortStage | CustomSandboxStage


class StageScript(StageModel):
    schema_version: Literal['v2']
    stages: Annotated[list[StageItem], Field(max_length=MAX_STAGES)]


STAGE_REGISTRY = {
    'scenario_duel': ScenarioDuelStage,
    'balance_sim': BalanceSimStage,
    'spot_the_trap': SpotTheTrapStage,
    'asset_sort': AssetSortStage,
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


def validate_and_normalize_stages(raw) -> dict | None:
    """L2 normalize typed fields, L3 quarantine malformed stages, L4 reject filler prose."""
    raw = _parse_script(raw)
    if not isinstance(raw, dict) or raw.get('schema_version') != 'v2':
        return None
    stages = raw.get('stages')
    if not isinstance(stages, list) or not stages:
        return None
    if len(stages) > MAX_STAGES:
        logger.warning('v2 stage script trimmed: count=%d limit=%d', len(stages), MAX_STAGES)

    validated = []
    for index, stage in enumerate(stages[:MAX_STAGES]):
        kind = stage.get('kind') if isinstance(stage, dict) else None
        model = STAGE_REGISTRY.get(kind) if isinstance(kind, str) else None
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
        validated.append(payload)
    return {'schema_version': 'v2', 'stages': validated} if validated else None
