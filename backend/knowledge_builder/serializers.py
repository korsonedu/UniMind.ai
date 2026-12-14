"""Explicit public representations of the two-layer graph."""
import json
from rest_framework import serializers

from ai_assistant.models import ProjectSource
from ai_assistant.services.facts.workbench_parsers import clean_resource_excerpt, flatten_toc_nodes
from . import models
from .archetypes import PROFILES
from .build_state import STOPPED_RESUMABLE_STATUSES, can_resume_build, lock_build_for_resume
from .public_asset_service import compute_atom_difficulty
from .source_alignment import alignment_chunk, api_source_kind
from .stage_registry import normalize_cached_stages


INTENT_MODES = ('quick_concept', 'hands_on', 'deep_exam')
BASELINE_LEVELS = ('beginner', 'intermediate', 'advanced')


def validate_json_object(value):
    if not isinstance(value, dict):
        raise serializers.ValidationError('请提供 JSON 对象。')
    try:
        json.dumps(value, allow_nan=False)
    except (ValueError, TypeError):
        raise serializers.ValidationError('JSON 中不能包含非有限数值。')
    return value


def validate_unique_source_ids(ids):
    if len(set(ids)) != len(ids):
        raise serializers.ValidationError('资料列表不能包含重复项。')
    return ids


class CreateBuildSerializer(serializers.Serializer):
    subject = serializers.CharField(max_length=200, required=False, trim_whitespace=True)
    project_id = serializers.IntegerField(min_value=1, max_value=2**63 - 1, required=False)
    source_ids = serializers.ListField(
        child=serializers.UUIDField(), required=False, default=list, validators=[validate_unique_source_ids],
    )
    build_track = serializers.ChoiceField(choices=('auto', 'fast', 'full'), default='auto')
    archetype = serializers.ChoiceField(choices=('auto', *PROFILES), default='auto')
    requirements = serializers.JSONField(required=False, default=dict, validators=[validate_json_object])
    intent_mode = serializers.ChoiceField(choices=INTENT_MODES, required=False)
    baseline_level = serializers.ChoiceField(choices=BASELINE_LEVELS, required=False)
    custom_note = serializers.CharField(required=False, allow_blank=True, max_length=200)

    def validate_custom_note(self, value):
        if len(value.splitlines()) > 1:
            raise serializers.ValidationError('请用一行填写备注。')
        return value

    def validate(self, attrs):
        if 'subject' not in attrs and not attrs['source_ids']:
            raise serializers.ValidationError({'subject': '请输入母树主题。'})
        return attrs

    class Meta:
        fields = ('subject', 'project_id', 'source_ids', 'build_track', 'archetype', 'requirements',
                  'intent_mode', 'baseline_level', 'custom_note')


class LearnerSignalSerializer(serializers.Serializer):
    block_code = serializers.CharField(max_length=32)
    event = serializers.ChoiceField(choices=(
        'quick_check_first_try_pass', 'need_intuition', 'fast_forward', 'misconception',
    ))
    detail = serializers.JSONField(required=False)

    def validate_detail(self, value):
        if not isinstance(value, (dict, str)):
            raise serializers.ValidationError('请提供文字或 JSON 对象。')
        if isinstance(value, dict):
            validate_json_object(value)
        if len(json.dumps(value, ensure_ascii=False)) > 1000:
            raise serializers.ValidationError('校准事件详情不能超过 1000 字符。')
        return value

    class Meta:
        fields = ('block_code', 'event', 'detail')


class AdjustBuildSerializer(serializers.Serializer):
    instruction = serializers.CharField(max_length=500)
    block_code = serializers.CharField(max_length=32, required=False)

    class Meta:
        fields = ('instruction', 'block_code')


class GraftBuildSerializer(serializers.Serializer):
    source_ids = serializers.ListField(
        child=serializers.UUIDField(), allow_empty=False, validators=[validate_unique_source_ids],
    )

    class Meta:
        fields = ('source_ids',)


class BlockRechargeSerializer(serializers.Serializer):
    action = serializers.ChoiceField(choices=('prepare', 'complete'))
    block_ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1, max_value=2**63 - 1),
        max_length=3, allow_empty=False, required=False,
    )
    block_id = serializers.IntegerField(min_value=1, max_value=2**63 - 1, required=False)
    passed = serializers.BooleanField(required=False)
    review_id = serializers.IntegerField(min_value=1, max_value=2**63 - 1, required=False)
    choice_index = serializers.IntegerField(min_value=0, max_value=3, required=False)

    def validate_block_ids(self, ids):
        if len(set(ids)) != len(ids):
            raise serializers.ValidationError('知识块列表不能包含重复项。')
        return ids

    def validate(self, attrs):
        if attrs['action'] == 'complete':
            verified = 'review_id' in attrs or 'choice_index' in attrs
            required = {'block_id', 'review_id', 'choice_index'} if verified else {'block_id', 'passed'}
            missing = required - attrs.keys()
            if missing:
                raise serializers.ValidationError({field: '此字段为必填项。' for field in missing})
            if verified and 'passed' in attrs:
                raise serializers.ValidationError({'passed': '闭卷回血由服务端判定结果。'})
        return attrs


class IntakeMessageSerializer(serializers.Serializer):
    role = serializers.ChoiceField(choices=('user', 'assistant'))
    content = serializers.CharField(max_length=20000)

    class Meta:
        fields = ('role', 'content')


class RequirementIntakeSerializer(serializers.Serializer):
    subject = serializers.CharField(max_length=200, trim_whitespace=True)
    project_id = serializers.IntegerField(min_value=1, max_value=2**63 - 1, required=False)
    source_ids = serializers.ListField(
        child=serializers.UUIDField(), required=False, default=list, validators=[validate_unique_source_ids],
    )
    mode = serializers.ChoiceField(choices=('card', 'chat'), default='card')
    messages = IntakeMessageSerializer(many=True, required=False, max_length=40)
    card_answers = serializers.JSONField(required=False, default=dict, validators=[validate_json_object])
    self_report = serializers.CharField(required=False, allow_blank=True, max_length=10000)
    diagnostic_questions = serializers.ListField(child=serializers.DictField(), required=False, max_length=4)
    diagnostic_answers = serializers.DictField(child=serializers.CharField(max_length=20), required=False)

    def validate(self, attrs):
        try:
            json.dumps({key: value for key, value in attrs.items() if key != 'source_ids'}, allow_nan=False)
        except (ValueError, TypeError):
            raise serializers.ValidationError('JSON 中不能包含非有限数值。')
        return attrs

    class Meta:
        fields = (
            'subject', 'project_id', 'source_ids', 'mode', 'messages', 'card_answers', 'self_report',
            'diagnostic_questions', 'diagnostic_answers',
        )


class BuildSummarySerializer(serializers.ModelSerializer):
    can_resume = serializers.SerializerMethodField()
    project_id = serializers.IntegerField(read_only=True, allow_null=True)
    parent_build_id = serializers.UUIDField(read_only=True, allow_null=True)
    source_ids = serializers.PrimaryKeyRelatedField(
        source='sources', many=True, read_only=True, pk_field=serializers.UUIDField(),
    )

    class Meta:
        model = models.KnowledgeTreeBuild
        fields = (
            'id', 'subject', 'requirements', 'status', 'current_stage', 'archetype', 'dispatch_profile',
            'build_track', 'grounding_mode', 'project_id', 'parent_build_id', 'source_ids', 'version',
            'stats', 'error_message', 'created_at', 'updated_at', 'completed_at', 'can_resume',
            'planned_blocks', 'completed_blocks', 'last_progress_at', 'stop_reason',
            'learner_signal', 'priority_block_codes',
        )

    def get_can_resume(self, obj):
        request = self.context.get('request')
        return bool(request and obj.created_by_id == request.user.pk
                    and can_resume_build(obj)
                    and (obj.status in STOPPED_RESUMABLE_STATUSES
                         or self.context.get('check_build_lock') and lock_build_for_resume(obj)))


class ModuleSerializer(serializers.ModelSerializer):
    class Meta:
        model = models.TreeModule
        fields = ('id', 'parent', 'code', 'title', 'path', 'depth', 'order')


class AtomSerializer(serializers.ModelSerializer):
    difficulty_tier = serializers.SerializerMethodField()
    difficulty_label = serializers.SerializerMethodField()

    def get_difficulty_tier(self, instance):
        return compute_atom_difficulty(instance)[0]

    def get_difficulty_label(self, instance):
        return compute_atom_difficulty(instance)[1]

    class Meta:
        model = models.TreeAtomPoint
        fields = (
            'id', 'module', 'code', 'name', 'goal_statement', 'parent_path', 'goal_type', 'granularity_minutes',
            'cognitive_level', 'key_elements', 'prerequisites_hint', 'common_misconceptions', 'branch_condition',
            'order', 'difficulty_tier', 'difficulty_label', 'kind', 'overview_role', 'point_question',
            'parent_question', 'covered_concepts', 'source_support_count', 'core_level', 'coverage_tier',
        )


class AtomEdgeSerializer(serializers.ModelSerializer):
    class Meta:
        model = models.TreeAtomEdge
        fields = ('id', 'from_atom', 'to_atom', 'edge_strength', 'relation_label', 'rationale', 'confidence', 'similarity')


class StepAtomSerializer(serializers.ModelSerializer):
    class Meta:
        model = models.BlockStepAtom
        fields = ('atom', 'membership_type', 'position')


class StepSerializer(serializers.ModelSerializer):
    step_atoms = StepAtomSerializer(many=True, read_only=True)

    class Meta:
        model = models.BlockStep
        fields = ('id', 'step_index', 'step_title', 'step_role', 'branch_condition', 'intra_lines', 'step_atoms')


class BlockResourceSerializer(serializers.ModelSerializer):
    user_vote = serializers.SerializerMethodField()
    excerpt = serializers.SerializerMethodField()

    def get_user_vote(self, instance):
        request = self.context.get('request')
        user = getattr(request, 'user', None)
        if not user or not user.is_authenticated:
            return 0
        return instance.feedbacks.filter(user=user).values_list('vote', flat=True).first() or 0

    def get_excerpt(self, instance):
        return clean_resource_excerpt(instance.excerpt, max_len=600)

    class Meta:
        model = models.BlockResource
        fields = ('id', 'block', 'step', 'atom', 'public_asset', 'source_kind', 'asset_track', 'pedagogical_role', 'locator', 'region_scope', 'title', 'url', 'excerpt', 'course_id', 'library_resource_id', 'origin', 'match_method', 'match_score', 'upvotes', 'downvotes', 'user_vote', 'created_at')


class BlockResourceInputSerializer(serializers.Serializer):
    url = serializers.URLField(required=False, max_length=1000)
    course_id = serializers.IntegerField(required=False, min_value=1)
    library_resource_id = serializers.IntegerField(required=False, min_value=1)
    public_asset_id = serializers.IntegerField(required=False, min_value=1)
    asset_track = serializers.ChoiceField(choices=models.BlockResource.AssetTrack.values, required=False)
    pedagogical_role = serializers.CharField(required=False, allow_blank=True, max_length=32)
    locator = serializers.CharField(required=False, allow_blank=True, max_length=120)
    step_id = serializers.IntegerField(required=False, allow_null=True, min_value=1)
    atom_id = serializers.IntegerField(required=False, allow_null=True, min_value=1)
    save_to_library = serializers.BooleanField(default=False)

    def validate_url(self, value):
        if not value.startswith('https://'):
            raise serializers.ValidationError('请提供公开 HTTPS 链接。')
        return value

    class Meta:
        fields = ('url', 'course_id', 'library_resource_id', 'public_asset_id', 'asset_track', 'pedagogical_role', 'locator', 'step_id', 'atom_id', 'save_to_library')


class AttachBlockResourceSerializer(BlockResourceInputSerializer):
    class Meta:
        fields = ('url', 'course_id', 'library_resource_id', 'public_asset_id', 'asset_track', 'pedagogical_role', 'locator', 'step_id', 'atom_id', 'save_to_library')


class PublicAssetCatalogSerializer(serializers.ModelSerializer):
    class Meta:
        model = models.PublicAssetCatalog
        fields = ('id', 'subject', 'title', 'url', 'source_kind', 'asset_track', 'pedagogical_role', 'region_scope', 'description', 'topic_keywords', 'segments', 'created_at')


class TreePublicAssetImportSerializer(serializers.Serializer):
    url = serializers.URLField(required=False, max_length=1000)
    title = serializers.CharField(required=False, max_length=200)
    asset_track = serializers.ChoiceField(choices=models.BlockResource.AssetTrack.values, required=False)
    pedagogical_role = serializers.CharField(required=False, allow_blank=True, max_length=32)
    outline_text = serializers.CharField(required=False, allow_blank=True, max_length=100000)
    public_asset_id = serializers.IntegerField(required=False, min_value=1)
    album_id = serializers.IntegerField(required=False, min_value=1)
    target_block_id = serializers.IntegerField(required=False, min_value=1)
    target_atom_id = serializers.IntegerField(required=False, min_value=1)

    def validate_url(self, value):
        if not value.startswith('https://'):
            raise serializers.ValidationError('请提供公开 HTTPS 链接。')
        return value

    def validate(self, attrs):
        sources = ('url', 'public_asset_id', 'album_id')
        if sum(bool(attrs.get(key)) for key in sources) != 1:
            raise serializers.ValidationError('请指定一个公开链接、资产池条目或课程专辑。')
        return attrs

    class Meta:
        fields = ('url', 'title', 'asset_track', 'pedagogical_role', 'outline_text', 'public_asset_id', 'album_id', 'target_block_id', 'target_atom_id')


class BlockResourceUpdateSerializer(serializers.Serializer):
    resource_id = serializers.IntegerField(min_value=1)
    block_id = serializers.IntegerField(required=False, min_value=1)
    step_id = serializers.IntegerField(required=False, allow_null=True, min_value=1)
    atom_id = serializers.IntegerField(required=False, allow_null=True, min_value=1)
    asset_track = serializers.ChoiceField(choices=models.BlockResource.AssetTrack.values, required=False)
    pedagogical_role = serializers.CharField(required=False, allow_blank=True, max_length=32)
    locator = serializers.CharField(required=False, allow_blank=True, max_length=120)

    class Meta:
        fields = ('resource_id', 'block_id', 'step_id', 'atom_id', 'asset_track', 'pedagogical_role', 'locator')


class BlockQuizRequestSerializer(serializers.Serializer):
    action = serializers.ChoiceField(choices=('generate', 'read'), default='generate')
    project_id = serializers.IntegerField(min_value=1)
    mode = serializers.ChoiceField(choices=('objective', 'challenge'), default='objective')
    retest = serializers.BooleanField(default=False)

    class Meta:
        fields = ('action', 'project_id', 'mode', 'retest')


class BlockSerializer(serializers.ModelSerializer):
    difficulty_summary = serializers.SerializerMethodField()
    has_source_alignment = serializers.SerializerMethodField()
    steps = StepSerializer(many=True, read_only=True)
    resources = BlockResourceSerializer(many=True, read_only=True)

    def get_difficulty_summary(self, instance):
        summary = {'L1': 0, 'L2': 0, 'L3': 0}
        seen = set()
        for step in instance.steps.all():
            for membership in step.step_atoms.all():
                if membership.atom_id in seen:
                    continue
                seen.add(membership.atom_id)
                tier, _ = compute_atom_difficulty(membership.atom)
                summary[tier] += 1
        return summary

    def get_has_source_alignment(self, instance):
        return instance.pk in self.context.get('aligned_block_ids', ())

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if not data['resources']:
            return data
        request = self.context.get('request')
        from .block_study import visible_block_resources
        visible_ids = set(visible_block_resources(request.user if request else None, instance, request=request).values_list('pk', flat=True))
        data['resources'] = [row for row in data['resources'] if row['id'] in visible_ids]
        return data

    class Meta:
        model = models.LearningBlock
        fields = (
            'id', 'code', 'short_title', 'narrative_summary', 'core_question', 'structure_type', 'intra_lines',
            'layer', 'contraction_group', 'is_entry_block', 'node_shape', 'order', 'difficulty_summary', 'steps', 'resources',
            'materialization_status', 'materialization_error', 'priority', 'has_source_alignment',
        )


class BlockEdgeSerializer(serializers.ModelSerializer):
    class Meta:
        model = models.BlockEdge
        fields = ('id', 'from_block', 'to_block', 'edge_kind', 'directness_score', 'hard_constraint_count', 'hard_net', 'similarity', 'is_retained', 'exclusion_reason', 'rationale')


class InterfaceSerializer(serializers.ModelSerializer):
    class Meta:
        model = models.CrossBlockInterface
        fields = (
            'id', 'block_edge', 'from_block', 'to_block', 'from_atom', 'to_atom',
            'target_step', 'target_step_index', 'interface_role', 'bridge_explanation',
        )


class FullKnowledgeTreeSerializer(BuildSummarySerializer):
    can_adjust = serializers.SerializerMethodField()
    modules = ModuleSerializer(many=True, read_only=True)
    atoms = AtomSerializer(many=True, read_only=True)
    atom_edges = AtomEdgeSerializer(many=True, read_only=True)
    blocks = BlockSerializer(many=True, read_only=True)
    block_edges = BlockEdgeSerializer(many=True, read_only=True)
    interfaces = InterfaceSerializer(source='cross_block_interfaces', many=True, read_only=True)
    region_pref = serializers.SerializerMethodField()

    def get_can_adjust(self, obj):
        request = self.context.get('request')
        return bool(request and obj.created_by_id == request.user.pk
                    and obj.status in (obj.Status.STREAMING, obj.Status.COMPLETED))

    def get_region_pref(self, instance):
        from .public_asset_service import get_region_preference
        request = self.context.get('request')
        return get_region_preference(request.user if request else None, request)

    class Meta(BuildSummarySerializer.Meta):
        fields = (*BuildSummarySerializer.Meta.fields, 'modules', 'atoms', 'atom_edges', 'blocks', 'block_edges',
                  'interfaces', 'region_pref', 'can_adjust')


class SourceAlignmentSerializer(serializers.ModelSerializer):
    source_document = serializers.UUIDField(source='project_source_id', read_only=True)
    project_source_id = serializers.UUIDField(read_only=True)
    source_chunk_id = serializers.SerializerMethodField()
    heading_path = serializers.SerializerMethodField()
    source_title = serializers.CharField(source='project_source.title', read_only=True)
    source_kind = serializers.SerializerMethodField()
    block_title = serializers.CharField(source='block.short_title', read_only=True)
    atom_name = serializers.SerializerMethodField()
    full_excerpt = serializers.SerializerMethodField()

    def get_atom_name(self, instance):
        return instance.atom.name if instance.atom_id and instance.atom else ''

    def get_source_kind(self, instance):
        return api_source_kind(instance.project_source)

    def get_source_chunk_id(self, instance):
        chunk = alignment_chunk(instance)
        return chunk.pk if chunk is not None else None

    def get_heading_path(self, instance):
        chunk = alignment_chunk(instance)
        return chunk.heading_path if chunk is not None else ''

    def get_full_excerpt(self, instance):
        chunk = alignment_chunk(instance)
        return clean_resource_excerpt(chunk.content if chunk is not None else instance.excerpt_quote, max_len=1600)

    class Meta:
        model = models.SourceAlignment
        fields = (
            'id', 'source_document', 'project_source_id', 'source_chunk_id', 'heading_path', 'source_title', 'source_kind',
            'block', 'block_title', 'atom', 'atom_name',
            'source_node_id', 'section_title', 'locator', 'source_url',
            'excerpt_quote', 'full_excerpt', 'alignment_role', 'match_reason',
            'confidence', 'is_verified', 'created_at', 'updated_at',
        )


class TreeSourceSerializer(serializers.ModelSerializer):
    project_source_id = serializers.UUIDField(source='pk', read_only=True)
    build = serializers.SerializerMethodField()
    source_kind = serializers.SerializerMethodField()
    url = serializers.CharField(source='source_url', read_only=True)
    file_key = serializers.SerializerMethodField()
    is_primary = serializers.SerializerMethodField()
    parse_status = serializers.CharField(source='status', read_only=True)
    parse_error = serializers.CharField(source='error_message', read_only=True)
    alignment_count = serializers.SerializerMethodField()
    aligned_block_count = serializers.SerializerMethodField()
    aligned_atom_count = serializers.SerializerMethodField()
    node_count = serializers.SerializerMethodField()
    alignments = serializers.SerializerMethodField()

    def get_build(self, instance):
        return str(self.context['build'].pk)

    def get_source_kind(self, instance):
        return api_source_kind(instance)

    def get_file_key(self, instance):
        return instance.metadata.get('filename') or ''

    def get_is_primary(self, instance):
        return self.context['build'].primary_source_id == instance.pk

    def _alignments(self, instance):
        return self.context['alignments'].get(instance.pk, ())

    def get_alignments(self, instance):
        return SourceAlignmentSerializer(self._alignments(instance), many=True).data

    def get_alignment_count(self, instance):
        return len(self._alignments(instance))

    def get_aligned_block_count(self, instance):
        return len({row.block_id for row in self._alignments(instance)})

    def get_aligned_atom_count(self, instance):
        return len({row.atom_id for row in self._alignments(instance) if row.atom_id is not None})

    def get_node_count(self, instance):
        return len(flatten_toc_nodes(instance.toc_tree))

    class Meta:
        model = ProjectSource
        fields = (
            'id', 'project_source_id', 'build', 'source_kind', 'source_type', 'title', 'url', 'file_key',
            'is_primary', 'parse_status', 'parse_error', 'toc_tree',
            'node_count', 'alignment_count', 'aligned_block_count',
            'aligned_atom_count', 'alignments', 'created_at', 'updated_at',
        )


class CreateTreeSourceSerializer(serializers.Serializer):
    source_kind = serializers.ChoiceField(choices=(
        'markdown', ProjectSource.Type.TEXT, ProjectSource.Type.PDF, ProjectSource.Type.PPTX,
        ProjectSource.Type.DOCX, ProjectSource.Type.WEB_URL, ProjectSource.Type.BILIBILI_SERIES,
        ProjectSource.Type.COURSE_ALBUM, ProjectSource.Type.WEB_REPO,
    ), required=False)
    project_source_id = serializers.UUIDField(required=False)
    title = serializers.CharField(required=False, allow_blank=True, max_length=240)
    url = serializers.URLField(required=False, allow_blank=True, max_length=1000)
    content = serializers.CharField(required=False, allow_blank=True, max_length=300000)
    outline_text = serializers.CharField(required=False, allow_blank=True, max_length=100000)
    album_id = serializers.IntegerField(required=False, min_value=1)
    is_primary = serializers.BooleanField(default=True)
    auto_align = serializers.BooleanField(default=False)

    def validate_url(self, value):
        if value and not value.startswith('https://'):
            raise serializers.ValidationError('请提供公开 HTTPS 链接。')
        return value

    class Meta:
        fields = (
            'source_kind', 'project_source_id', 'title', 'url', 'content', 'outline_text', 'album_id',
            'is_primary', 'auto_align',
        )


class SourceAlignmentUpdateSerializer(serializers.Serializer):
    is_verified = serializers.BooleanField(required=True)

    class Meta:
        fields = ('is_verified',)


class AtomMicroLessonSerializer(serializers.ModelSerializer):
    exists = serializers.SerializerMethodField()
    difficulty_label = serializers.SerializerMethodField()
    upgrade_available = serializers.SerializerMethodField()
    stale_reason = serializers.SerializerMethodField()

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if script := normalize_cached_stages(instance.stage_script):
            data.update(script)
        return data

    def get_exists(self, instance):
        return True

    def get_upgrade_available(self, instance):
        return bool(getattr(instance, 'upgrade_reason', ''))

    def get_stale_reason(self, instance):
        return getattr(instance, 'upgrade_reason', '')

    def get_difficulty_label(self, instance):
        return {'L1': '基础速通', 'L2': '机制辨析', 'L3': '硬核攻坚'}.get(instance.difficulty_tier, '基础速通')

    class Meta:
        model = models.AtomMicroLesson
        fields = (
            'exists', 'id', 'build', 'atom', 'version', 'difficulty_tier', 'difficulty_label',
            'style', 'learner_level', 'is_source_grounded', 'grounded_source_ids', 'hook_summary', 'pitfalls',
            'narration_script', 'key_terms', 'scenario_decision', 'visuals', 'quick_check', 'citations', 'status',
            'error_message', 'failure_reason', 'upgrade_available', 'stale_reason', 'created_at', 'updated_at',
        )


class AtomMicroLessonRequestSerializer(serializers.Serializer):
    regenerate = serializers.BooleanField(default=False)
    restart = serializers.BooleanField(default=False)
    poll_generation = serializers.BooleanField(default=False)
    style = serializers.ChoiceField(choices=('balanced', 'intuition', 'exam', 'visual'), default='balanced')
    learner_level = serializers.ChoiceField(choices=models.AtomMicroLesson.LearnerLevel.values, required=False)

    class Meta:
        fields = ('regenerate', 'restart', 'poll_generation', 'style', 'learner_level')
