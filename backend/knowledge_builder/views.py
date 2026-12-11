import logging
from collections import defaultdict

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.db.models import Case, F, Q, When
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers, status
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from ai_assistant.models import ConversationProject, ProjectSource
from ai_assistant.services.facts.workbench_ingest import backfill_source_toc, process_project_source
from ai_engine.service import AICallError
from core.authentication import CookieTokenAuthentication
from users.permissions import is_platform_admin
from users.workspaces.identity import learner_identity
from .build_state import CANCELLABLE_STATUSES, can_resume_build, lock_build_for_resume, reset_for_queue
from .exceptions import AIResponseError
from .models import (
    BlockResourceFeedback,
    BlockStepAtom,
    ConceptAssetIndex,
    KnowledgeTreeBuild,
    LearningBlock,
    PublicAssetCatalog,
    SourceAlignment,
    TreeAtomPoint,
)
from .pipeline import GraftConflictError, GraftSourceError, create_build, run_incremental_graft
from .serializers import (
    BASELINE_LEVELS,
    AdjustBuildSerializer,
    AtomMicroLessonRequestSerializer,
    AtomMicroLessonSerializer,
    AttachBlockResourceSerializer,
    BlockQuizRequestSerializer,
    BlockRechargeSerializer,
    BlockResourceSerializer,
    BlockResourceUpdateSerializer,
    BlockSerializer,
    BuildSummarySerializer,
    CreateBuildSerializer,
    CreateTreeSourceSerializer,
    FullKnowledgeTreeSerializer,
    GraftBuildSerializer,
    LearnerSignalSerializer,
    PublicAssetCatalogSerializer,
    RequirementIntakeSerializer,
    SourceAlignmentSerializer,
    SourceAlignmentUpdateSerializer,
    TreePublicAssetImportSerializer,
    TreeSourceSerializer,
)
from . import block_study, intake, micro_lesson_service, public_asset_service, source_alignment, source_corpus
from .tasks import build_knowledge_tree, dispatch_next_skeleton_blocks

logger = logging.getLogger(__name__)


def _visible_builds(user):
    """Builds created by the user or shared system/CLI builds with no owner."""
    return KnowledgeTreeBuild.objects.filter(
        Q(created_by=user) & (Q(project__isnull=True) | Q(project__user=user))
        | Q(created_by__isnull=True, project__isnull=True)
    ).defer('checkpoint')


def _listable_builds(user):
    """Show all own builds plus completed unowned (CLI/curated) builds."""
    return _visible_builds(user).filter(
        Q(created_by=user) | Q(status=KnowledgeTreeBuild.Status.COMPLETED),
    ).order_by(F('completed_at').desc(nulls_last=True), '-created_at')


def _owned_project(user, project_id):
    return get_object_or_404(ConversationProject, user=user, pk=project_id)


def _ready_build_sources(user, source_ids, project_id, *, require_readable_text=True, allow_inflight=False):
    if not source_ids:
        return []
    sources = ProjectSource.objects.filter(user=user).filter(Q(project__isnull=True) | Q(project__user=user))
    if project_id is not None:
        sources = sources.filter(project_id=project_id)
    if require_readable_text:
        sources = sources.prefetch_related('chunks')
    by_id = sources.in_bulk(source_ids)
    if len(by_id) != len(source_ids):
        raise NotFound('部分资料不存在或无权访问。')
    ordered = [by_id[source_id] for source_id in source_ids]
    if any(source.project_id is not None for source in ordered) and learner_identity(user) is not None:
        raise PermissionDenied('请在本人个人空间中处理项目来源。')
    allowed = {ProjectSource.Status.READY}
    if allow_inflight:
        allowed.update((ProjectSource.Status.PENDING, ProjectSource.Status.PROCESSING))
    if any(source.status not in allowed for source in ordered):
        message = '请重试或移除解析失败的资料。' if allow_inflight else '请使用已解析就绪的资料。'
        raise ValidationError({'source_ids': message})
    if require_readable_text and any(
        not any(map(source_corpus.has_readable_text, source.chunks.all())) for source in ordered
    ):
        raise ValidationError({'source_ids': source_corpus.MISSING_SOURCE_TEXT})
    return ordered


class BuildCreateView(APIView):
    authentication_classes = (CookieTokenAuthentication,)
    permission_classes = (IsAuthenticated,)

    def get(self, request):
        project_param = request.query_params.get('project')
        if project_param is None:
            builds = _listable_builds(request.user)
        else:
            project_id = serializers.IntegerField(min_value=1, max_value=2**63 - 1).run_validation(project_param)
            project = _owned_project(request.user, project_id)
            builds = _visible_builds(request.user).filter(project=project).order_by('-created_at')
        builds = builds.prefetch_related('sources')
        return Response(BuildSummarySerializer(builds, many=True, context={'request': request}).data)

    def post(self, request):
        serializer = CreateBuildSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        project_id = data.get('project_id')
        project = _owned_project(request.user, project_id) if project_id is not None else None
        streaming = any(key in data for key in ('intent_mode', 'baseline_level', 'custom_note'))
        sources = _ready_build_sources(
            request.user, data['source_ids'], project_id,
            require_readable_text=not streaming, allow_inflight=streaming,
        )
        subject = data.get('subject')
        if subject is None:
            subject = sources[0].title.strip() or (project.name.strip() if project else '')
            if not subject:
                raise ValidationError({'subject': '请输入母树主题。'})
            subject = subject[:200]
        requirements = dict(data['requirements'])
        requirements.pop('streaming_cold_start', None)
        learner_signal = {}
        if streaming:
            anchors = {
                'intent_mode': data.get('intent_mode', 'quick_concept'),
                'baseline_level': data.get('baseline_level', 'beginner'),
                'custom_note': data.get('custom_note', ''),
            }
            requirements.update(anchors, streaming_cold_start=True)
            learner_signal = {**anchors, 'effective_depth': anchors['baseline_level']}
        build = create_build(
            subject,
            archetype_override=data['archetype'],
            created_by=request.user,
            requirements=requirements,
            learner_signal=learner_signal,
            project=project,
            sources=sources,
            build_track=data['build_track'],
        )
        enqueue_build(build)
        return Response(BuildSummarySerializer(build, context={'request': request}).data, status=status.HTTP_202_ACCEPTED)


class BuildIntakeView(APIView):
    authentication_classes = (CookieTokenAuthentication,)
    permission_classes = (IsAuthenticated,)

    def post(self, request):
        serializer = RequirementIntakeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        project_id = data.get('project_id')
        if project_id is not None:
            _owned_project(request.user, project_id)
        sources = _ready_build_sources(request.user, data['source_ids'], project_id, require_readable_text=False)
        return Response(intake.inquire_requirements(request.user, data, sources=sources))


def enqueue_build(build):
    """Record broker submission failure and preserve the original exception."""
    try:
        if build.requirements.get('streaming_cold_start') is True:
            return build_knowledge_tree.apply_async(args=(str(build.pk),), queue='high_priority')
        return build_knowledge_tree.delay(str(build.pk))
    except Exception as exc:
        KnowledgeTreeBuild.objects.filter(
            pk=build.pk, status=KnowledgeTreeBuild.Status.PENDING, updated_at=build.updated_at,
        ).update(
            status=KnowledgeTreeBuild.Status.FAILED, error_message=f'Task submission failed: {exc}',
            stop_reason='task_submission_failed', updated_at=timezone.now(),
        )
        raise


class BuildStatusView(APIView):
    authentication_classes = (CookieTokenAuthentication,)
    permission_classes = (IsAuthenticated,)
    serializer_class = BuildSummarySerializer

    def get(self, request, build_id):
        build = get_object_or_404(_visible_builds(request.user), pk=build_id)
        return Response(self.serializer_class(build, context={'request': request, 'check_build_lock': True}).data)


class BuildResumeView(BuildStatusView):
    http_method_names = ['post', 'options']

    def post(self, request, build_id):
        builds = _visible_builds(request.user).filter(created_by=request.user)
        with transaction.atomic():
            build = get_object_or_404(builds, pk=build_id)
            if not (can_resume_build(build) and lock_build_for_resume(build) and reset_for_queue(build)):
                return Response({'detail': '该构建当前无法继续。'}, status=status.HTTP_409_CONFLICT)
        enqueue_build(build)
        build.refresh_from_db()
        return Response(self.serializer_class(build, context={'request': request}).data, status=status.HTTP_202_ACCEPTED)


class BuildCancelView(BuildStatusView):
    http_method_names = ['post', 'options']

    @transaction.atomic
    def post(self, request, build_id):
        builds = _visible_builds(request.user).filter(created_by=request.user).select_for_update(of=('self',))
        build = get_object_or_404(builds, pk=build_id)
        if build.status in CANCELLABLE_STATUSES:
            build.status = KnowledgeTreeBuild.Status.CANCELLED
            build.stop_reason = 'user_cancelled'
            build.error_message = ''
            build.run_id = None
            build.save(update_fields=['status', 'stop_reason', 'error_message', 'run_id', 'updated_at'])
        elif build.status != KnowledgeTreeBuild.Status.CANCELLED:
            return Response({'detail': '该构建当前无法取消。'}, status=status.HTTP_409_CONFLICT)
        return Response(self.serializer_class(build, context={'request': request}).data)


class BuildGraftView(BuildStatusView):
    http_method_names = ('post', 'options')

    def post(self, request, build_id):
        builds = _visible_builds(request.user).filter(created_by=request.user)
        build = get_object_or_404(builds, pk=build_id)
        if build.status != KnowledgeTreeBuild.Status.COMPLETED:
            return Response({'detail': '只有已完成的母树可以增量更新。'}, status=status.HTTP_409_CONFLICT)
        serializer = GraftBuildSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        sources = _ready_build_sources(request.user, serializer.validated_data['source_ids'], build.project_id)
        try:
            result = run_incremental_graft(build, sources)
        except GraftConflictError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)
        except GraftSourceError as exc:
            raise ValidationError({'source_ids': str(exc)}) from exc
        return Response(result)


class BuildDetailView(BuildStatusView):
    serializer_class = FullKnowledgeTreeSerializer

    def get(self, request, build_id):
        queryset = _visible_builds(request.user).prefetch_related(
            'modules', 'atoms', 'atom_edges', 'blocks__steps__step_atoms__atom',
            'block_edges', 'cross_block_interfaces', 'blocks__resources', 'sources',
        )
        build = get_object_or_404(queryset, pk=build_id)
        aligned_block_ids = set()
        if build.sources.all():
            aligned_block_ids.update(
                source_alignment.build_alignments(build).order_by().values_list('block_id', flat=True).distinct()
            )
        return Response(self.serializer_class(build, context={
            'request': request, 'aligned_block_ids': aligned_block_ids,
        }).data)


class PrioritizeBlockView(BuildStatusView):
    http_method_names = ('post', 'options')

    @transaction.atomic
    def post(self, request, build_id, block_id):
        builds = _visible_builds(request.user).filter(created_by=request.user).select_for_update(of=('self',))
        build = get_object_or_404(builds, pk=build_id)
        block = get_object_or_404(build.blocks.select_for_update(), pk=block_id)
        states = LearningBlock.MaterializationStatus
        if block.materialization_status == states.READY:
            alignment = source_alignment.build_alignments(build).filter(block=block).exists()
            serializer = BlockSerializer(block, context={
                'request': request, 'aligned_block_ids': {block.pk} if alignment else (),
            })
            return Response({'block': serializer.data})
        can_prioritize = build.status == KnowledgeTreeBuild.Status.STREAMING or (
            build.status == KnowledgeTreeBuild.Status.RUNNING and build.requirements.get('streaming_cold_start') is True
        )
        if not can_prioritize:
            return Response({'detail': '该图谱当前无法调整生成顺序。'}, status=status.HTTP_409_CONFLICT)
        if block.materialization_status == states.FAILED:
            block.materialization_status = states.SKELETON
            block.materialization_error = ''
        block.priority = 1
        block.save(update_fields=('materialization_status', 'materialization_error', 'priority'))
        build.priority_block_codes = [block.code, *(code for code in build.priority_block_codes if code != block.code)]
        build.save(update_fields=('priority_block_codes', 'updated_at'))
        if build.status == KnowledgeTreeBuild.Status.STREAMING:
            transaction.on_commit(lambda: dispatch_next_skeleton_blocks(str(build.pk)))
        return Response({'block': BlockSerializer(block, context={'request': request}).data},
                        status=status.HTTP_202_ACCEPTED)


def _signal_observation(block_code, detail):
    step = detail.get('step_index')
    atom = detail.get('atom_code')
    return ':'.join((block_code, str(step) if type(step) is int else '',
                     atom[:40] if isinstance(atom, str) else '')).rstrip(':')


def _merge_learner_signal(signal, block_code, event, detail):
    signal = dict(signal)
    context = detail if isinstance(detail, dict) else {}
    observation = _signal_observation(block_code, context)
    correct_check = event == 'quick_check_first_try_pass'
    wrong_check = event == 'misconception' and context.get('source') == 'quick_check'
    if correct_check or wrong_check:
        passes = signal.get('quick_check_first_try_passes', [])
        misses = signal.get('quick_check_first_try_misses', [])
        version = context.get('lesson_version')
        attempt = f'{observation}@{version}' if type(version) is int else observation
        if attempt in passes or attempt in misses:
            return signal
        key = 'quick_check_first_try_passes' if correct_check else 'quick_check_first_try_misses'
        signal[key] = [*signal.get(key, []), attempt][-24:]
    if event == 'need_intuition':
        signal['intuition_requests'] = signal.get('intuition_requests', 0) + 1
    elif event == 'misconception':
        tags = context.get('tags', [context.get('tag') if isinstance(detail, dict) else detail])
        if isinstance(tags, list):
            cleaned = (tag.strip()[:120] for tag in tags if isinstance(tag, str) and tag.strip())
            signal['misconception_tags'] = list(dict.fromkeys([*signal.get('misconception_tags', []), *cleaned]))[-12:]
    elif event == 'fast_forward':
        key = 'fast_forward_observations'
        signal[key] = list(dict.fromkeys([*signal.get(key, []), observation]))[-24:]
        signal['fast_forward_blocks'] = list(dict.fromkeys([*signal.get('fast_forward_blocks', []), block_code]))

    baseline = BASELINE_LEVELS.index(signal.get('baseline_level', 'beginner'))
    passes = {attempt.rsplit('@', 1)[0] for attempt in signal.get('quick_check_first_try_passes', [])}
    fluency = len(passes.union(signal.get('fast_forward_observations', [])))
    depth = baseline + (fluency >= 2) - (signal.get('intuition_requests', 0) >= 2)
    signal['effective_depth'] = BASELINE_LEVELS[max(0, min(depth, len(BASELINE_LEVELS) - 1))]
    return signal


class BuildLearnerSignalView(BuildStatusView):
    http_method_names = ('post', 'options')

    @transaction.atomic
    def post(self, request, build_id):
        serializer = LearnerSignalSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        builds = _visible_builds(request.user).filter(created_by=request.user).select_for_update(of=('self',))
        build = get_object_or_404(builds, pk=build_id)
        if build.status not in (KnowledgeTreeBuild.Status.STREAMING, KnowledgeTreeBuild.Status.COMPLETED):
            return Response({'detail': '该图谱当前无法记录学习反馈。'}, status=status.HTTP_409_CONFLICT)
        get_object_or_404(
            build.blocks, code=data['block_code'], materialization_status=LearningBlock.MaterializationStatus.READY,
        )
        build.learner_signal = _merge_learner_signal(
            build.learner_signal, data['block_code'], data['event'], data.get('detail'),
        )
        build.save(update_fields=('learner_signal',))
        return Response({'learner_signal': build.learner_signal})


class BuildAdjustView(BuildDetailView):
    http_method_names = ('post', 'options')

    def post(self, request, build_id):
        from .incremental_graft import adjust_knowledge_graph

        serializer = AdjustBuildSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        build = get_object_or_404(_visible_builds(request.user).filter(created_by=request.user), pk=build_id)
        try:
            adjust_knowledge_graph(build, serializer.validated_data['instruction'], user=request.user)
        except DjangoValidationError as exc:
            raise ValidationError({'instruction': exc.messages}) from exc
        except (AICallError, AIResponseError):
            logger.exception('Could not plan adjustment for knowledge build %s', build.pk)
            return Response({'detail': '图谱调整生成失败，请稍后重试。'}, status=status.HTTP_502_BAD_GATEWAY)
        return super().get(request, build_id)


class BuildRetentionView(BuildStatusView):
    def get(self, request, build_id):
        from .block_retention import build_retention

        build = get_object_or_404(_visible_builds(request.user), pk=build_id)
        return Response(build_retention(request.user, build))


class BuildRechargeView(BuildStatusView):
    http_method_names = ('post', 'options')
    parser_classes = (JSONParser,)

    def post(self, request, build_id):
        from .block_retention import assessment_recharge_questions, complete_assessment_recharge, complete_recharge, recharge_blocks

        build = get_object_or_404(_visible_builds(request.user), pk=build_id)
        serializer = BlockRechargeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        if data['action'] == 'prepare':
            from .block_recharge_questions import prepare_recharge_questions

            blocks = recharge_blocks(request.user, build, data.get('block_ids'))
            scheduled = assessment_recharge_questions(request.user, build, [block.pk for block in blocks])
            prepared = prepare_recharge_questions(build, request.user, [block for block in blocks if block.pk not in scheduled])
            questions = {**scheduled, **{question['block_id']: question for question in prepared['questions']}}
            return Response({**prepared, 'questions': [questions[block.pk] for block in blocks if block.pk in questions]})
        if 'review_id' in data:
            return Response(complete_assessment_recharge(request.user, build, data['block_id'], data['review_id'], data['choice_index']))
        return Response(complete_recharge(request.user, build, data['block_id'], data['passed']))


class BlockResourceView(BuildStatusView):
    def get_block(self, request, build_id, block_id):
        build = get_object_or_404(_visible_builds(request.user), pk=build_id)
        return get_object_or_404(
            LearningBlock.objects.select_related('build'), build=build, pk=block_id,
            materialization_status=LearningBlock.MaterializationStatus.READY,
        )

    def get(self, request, build_id, block_id):
        block = self.get_block(request, build_id, block_id)
        region = public_asset_service.get_region_preference(request.user, request)
        include_candidates = request.query_params.get('include_candidates', '1') not in ('0', 'false', 'False')
        resources = block_study.visible_block_resources(request.user, block, request=request, explicit_region=region)
        alignments = source_alignment.build_alignments(block.build).filter(block=block)
        internal_candidates = []
        wiki_candidates = []
        catalog_candidates = []
        if include_candidates:
            try:
                internal_candidates = block_study.internal_resource_candidates(request.user, block, region)
            except Exception:
                logger.warning('internal_resource_candidates failed for block %s', block.pk, exc_info=True)
            try:
                wiki_candidates = public_asset_service.wiki_candidates_for_block(block, region)
            except Exception:
                logger.warning('wiki_candidates_for_block failed for block %s', block.pk, exc_info=True)
            try:
                catalog_candidates = PublicAssetCatalogSerializer(
                    public_asset_service.catalog_candidates_for_build(block.build, region, block=block), many=True).data
            except Exception:
                logger.warning('catalog_candidates_for_build failed for block %s', block.pk, exc_info=True)
        data = {
            'resources': BlockResourceSerializer(resources, many=True, context={'request': request}).data,
            'source_alignments': SourceAlignmentSerializer(alignments, many=True).data,
            'internal_candidates': internal_candidates,
            'web_candidates': [],
            'region_pref': region,
            'wiki_candidates': wiki_candidates,
            'catalog_candidates': catalog_candidates,
        }
        if 'query' in request.query_params:
            data['web_candidates'] = block_study.search_block_web_resources(block, request.query_params['query'], region)
        return Response(data)

    def post(self, request, build_id, block_id):
        block = self.get_block(request, build_id, block_id)
        if request.data.get('action') == 'auto_discover':
            atom_id = request.data.get('atom_id')
            if atom_id not in (None, ''):
                atom_id = serializers.IntegerField(min_value=1).run_validation(atom_id)
            else:
                atom_id = None
            mounted = block_study.auto_discover_block_resources(request.user, block, request=request, atom_id=atom_id)
            return Response({
                'mounted_count': len(mounted),
                'resources': BlockResourceSerializer(mounted, many=True, context={'request': request}).data,
            }, status=status.HTTP_200_OK)
        if request.data.get('action') == 'ensure_project':
            project_id = request.data.get('project_id')
            atom_id = request.data.get('atom_id')
            if project_id not in (None, ''):
                project_id = serializers.IntegerField(min_value=1).run_validation(project_id)
            else:
                project_id = None
            if atom_id not in (None, ''):
                atom_id = serializers.IntegerField(min_value=1).run_validation(atom_id)
            else:
                atom_id = None
            assessment_only = serializers.BooleanField().run_validation(request.data.get('assessment_only', False))
            result = block_study.ensure_block_learning_project(
                request.user, block, project_id=project_id, atom_id=atom_id, assessment_only=assessment_only)
            return Response(result, status=status.HTTP_200_OK)
        if request.data.get('action') == 'vote':
            resource_id = serializers.IntegerField(min_value=1).run_validation(request.data.get('resource_id'))
            vote = serializers.ChoiceField(choices=(1, -1, 0)).run_validation(request.data.get('vote'))
            visible_ids = block_study.visible_block_resources(request.user, block, request=request).values('pk')
            # Keep a learner's previous vote cancellable after automatic dismissal.
            dismissed_ids = BlockResourceFeedback.objects.filter(
                user=request.user, resource__block=block,
                resource__is_dismissed=True).values('resource_id')
            votable = block.resources.filter(
                Q(pk__in=visible_ids) | Q(pk__in=dismissed_ids)).exclude(source_kind='marketplace')
            with transaction.atomic():
                resource = get_object_or_404(votable.select_for_update(), pk=resource_id)
                if resource.public_asset_id:
                    # Serialize aggregation across mounts of the same public asset.
                    PublicAssetCatalog.objects.select_for_update().get(pk=resource.public_asset_id)
                if vote == 0:
                    BlockResourceFeedback.objects.filter(resource=resource, user=request.user).delete()
                else:
                    BlockResourceFeedback.objects.update_or_create(
                        resource=resource, user=request.user, defaults={'vote': vote})
                resource.upvotes = resource.feedbacks.filter(vote=1).count()
                resource.downvotes = resource.feedbacks.filter(vote=-1).count()
                if resource.origin == 'auto' and (
                        (resource.downvotes >= 2 and resource.downvotes > resource.upvotes)
                        or request.data.get('dismiss') is True):
                    resource.is_dismissed = True
                resource.save(update_fields=('upvotes', 'downvotes', 'is_dismissed'))
                if resource.public_asset_id:
                    feedbacks = BlockResourceFeedback.objects.filter(
                        resource__public_asset_id=resource.public_asset_id,
                        resource__locator=resource.locator)
                    upvotes = feedbacks.filter(vote=1).count()
                    downvotes = feedbacks.filter(vote=-1).count()
                    alignments = ConceptAssetIndex.objects.filter(
                        public_asset_id=resource.public_asset_id, segment_locator=resource.locator)
                    alignments.update(upvotes=upvotes, downvotes=downvotes)
                    if downvotes - upvotes >= 2:
                        alignments.update(is_disabled=True)
            return Response(BlockResourceSerializer(resource, context={'request': request}).data,
                            status=status.HTTP_200_OK)
        if request.data.get('action') == 'attach_project':
            project_id = serializers.IntegerField(min_value=1).run_validation(request.data.get('project_id'))
            resource_id = serializers.IntegerField(min_value=1).run_validation(request.data.get('resource_id'))
            return Response(block_study.attach_project_resource(request.user, block, project_id, resource_id, request))
        serializer = AttachBlockResourceSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        resource = block_study.attach_block_resource(request.user, block, serializer.validated_data, request=request)
        return Response(BlockResourceSerializer(resource, context={'request': request}).data, status=status.HTTP_201_CREATED)

    def patch(self, request, build_id, block_id):
        block = self.get_block(request, build_id, block_id)
        serializer = BlockResourceUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload = serializer.validated_data
        resources = block.resources.filter(~Q(source_kind='library') | Q(created_by=request.user))
        if block.build.created_by_id != request.user.pk:
            resources = resources.filter(created_by=request.user)
        resource = get_object_or_404(resources.exclude(source_kind='marketplace'), pk=payload['resource_id'])
        public_asset_service.validate_public_asset_data(
            {'url': resource.url, 'region_scope': resource.region_scope},
            public_asset_service.get_region_preference(request.user, request),
        )
        target = block
        if 'block_id' in payload:
            target = get_object_or_404(LearningBlock, build=block.build, pk=payload['block_id'])
        moved = target.pk != block.pk
        step_id = payload.get('step_id', None if moved else resource.step_id)
        atom_id = payload.get('atom_id', None if moved else resource.atom_id)
        if step_id is not None and not target.steps.filter(pk=step_id).exists():
            raise ValidationError('步骤不属于目标知识块。')
        if atom_id is not None:
            assignment = BlockStepAtom.objects.filter(step__block=target, atom_id=atom_id).first()
            if assignment is None:
                raise ValidationError('原子点不属于目标知识块。')
            if 'step_id' in payload and step_id is not None and assignment.step_id != step_id:
                raise ValidationError('原子点不属于指定步骤。')
            step_id = assignment.step_id
        resource.block, resource.step_id, resource.atom_id = target, step_id, atom_id
        for field in ('asset_track', 'pedagogical_role', 'locator'):
            if field in payload:
                setattr(resource, field, payload[field])
        resource.save(update_fields=('block', 'step', 'atom', 'asset_track', 'pedagogical_role', 'locator'))
        return Response(BlockResourceSerializer(resource, context={'request': request}).data)

    def delete(self, request, build_id, block_id):
        block = self.get_block(request, build_id, block_id)
        from rest_framework import serializers
        resource_id = serializers.IntegerField(min_value=1).run_validation(request.data.get('resource_id'))
        resources = block.resources.all()
        if block.build.created_by_id != request.user.pk:
            resources = resources.filter(created_by=request.user)
        get_object_or_404(resources.exclude(source_kind='marketplace'), pk=resource_id).delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class TreePublicAssetView(BuildStatusView):
    def get(self, request, build_id):
        build = get_object_or_404(_visible_builds(request.user), pk=build_id)
        region = public_asset_service.get_region_preference(request.user, request)
        catalog = public_asset_service.catalog_candidates_for_build(build, region)
        albums = public_asset_service.album_candidates(build, request.user)
        wiki_assets = {asset.url: asset for asset in catalog if asset.asset_track == 'wiki'}
        wiki_candidates = [
            {'public_asset_id': asset.pk, 'title': asset.title, 'url': asset.url,
             'source_kind': asset.source_kind, 'asset_track': asset.asset_track,
             'region_scope': asset.region_scope, 'summary': asset.description}
            for asset in wiki_assets.values()]
        if not wiki_candidates:
            try:
                from .public_asset_resolvers import search_wikipedia_concepts
            except ModuleNotFoundError as exc:
                if exc.name != f'{__package__}.public_asset_resolvers':
                    raise
            else:
                wiki_candidates = [
                    candidate for candidate in search_wikipedia_concepts(
                        build.subject, lang='en' if region == 'intl' else 'zh', region_pref=region)
                    if public_asset_service.public_asset_allowed(candidate, region)]
        mounted = build.block_resources.filter(is_dismissed=False).filter(~Q(source_kind='library') | Q(created_by=request.user))
        mounted = public_asset_service.filter_resources_for_region(mounted, region)
        summary = {track: 0 for track in ('spine', 'spotlight', 'wiki')}
        for track in mounted.values_list('asset_track', flat=True):
            summary[track] += 1
        summary.update({f'{track}_count': summary[track] for track in ('spine', 'spotlight', 'wiki')})
        return Response({
            'region_pref': region,
            'catalog_assets': PublicAssetCatalogSerializer(catalog, many=True).data,
            'albums': [{'id': row.pk, 'name': row.name, 'title': row.name, 'description': row.description,
                        'url': '/courses'} for row in albums],
            'wiki_candidates': wiki_candidates,
            'mounted_summary': summary,
        })

    def post(self, request, build_id):
        build = get_object_or_404(_visible_builds(request.user), pk=build_id)
        if request.data.get('action') == 'auto_discover':
            from . import public_asset_discovery
            result = public_asset_discovery.auto_discover_and_mount_public_assets(
                build, user=request.user, request=request)
            summary = result.get('mounted_summary', {})
            summary = {**summary, **{
                f'{track}_count': summary.get(f'{track}_count', summary.get(track, 0))
                for track in ('spine', 'spotlight', 'wiki')}}
            return Response({
                'mounted_count': result['mounted_count'],
                'discovered_assets_count': result['discovered_assets_count'],
                'reused_concept_count': result['reused_concept_count'],
                'asset_track': 'spotlight',
                'public_asset': None,
                'mounted_summary': summary,
                'resources': BlockResourceSerializer(
                    result['resources'], many=True, context={'request': request}).data,
            }, status=status.HTTP_200_OK)
        serializer = TreePublicAssetImportSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        result = public_asset_service.import_tree_public_asset(request.user, build, serializer.validated_data, request=request)
        return Response({
            'mounted_count': result['mounted_count'],
            'asset_track': result['asset_track'],
            'public_asset': PublicAssetCatalogSerializer(result['public_asset']).data if result['public_asset'] else None,
            'resources': BlockResourceSerializer(result['resources'], many=True, context={'request': request}).data,
        }, status=status.HTTP_201_CREATED)


class BlockQuizView(BlockResourceView):
    http_method_names = ('post', 'options')

    def post(self, request, build_id, block_id):
        block = self.get_block(request, build_id, block_id)
        serializer = BlockQuizRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload = serializer.validated_data
        from .block_assessments import block_assessment
        return Response(block_assessment(request.user, block, **payload))


TREE_SOURCE_FILE_TYPES = {
    '.pdf': ProjectSource.Type.PDF,
    '.pptx': ProjectSource.Type.PPTX,
    '.docx': ProjectSource.Type.DOCX,
    '.md': 'markdown',
    '.markdown': 'markdown',
    '.txt': ProjectSource.Type.TEXT,
}
TREE_SOURCE_BINARY_TYPES = {ProjectSource.Type.PDF, ProjectSource.Type.PPTX, ProjectSource.Type.DOCX}
TREE_SOURCE_URL_TYPES = {ProjectSource.Type.WEB_URL, ProjectSource.Type.BILIBILI_SERIES, ProjectSource.Type.WEB_REPO}


def _create_project_source(build, user, payload, uploaded):
    filename = uploaded.name if uploaded is not None else ''
    stem, _, extension = filename.rpartition('.')
    source_kind = payload.get('source_kind') or (
        TREE_SOURCE_FILE_TYPES.get(f'.{extension.lower()}', ProjectSource.Type.TEXT) if uploaded else 'markdown'
    )
    source_type = ProjectSource.Type.TEXT if source_kind == 'markdown' else source_kind
    title = payload.get('title') or (stem or filename)[:240]
    url = payload.get('url', '')
    metadata = {key: payload[key] for key in ('title', 'outline_text', 'album_id') if payload.get(key)}
    if source_kind == 'markdown':
        metadata['source_kind'] = 'markdown'
    if filename:
        metadata['filename'] = filename[:500]
    source_file = None
    if source_type in TREE_SOURCE_BINARY_TYPES:
        if uploaded is None:
            raise ValidationError({'file': '请上传要解析的文档。'})
        source_file = uploaded
    elif source_type == ProjectSource.Type.TEXT:
        content = payload.get('content', '')
        if not content and uploaded is not None:
            if uploaded.size > 10 * 1024 * 1024:
                raise ValidationError({'file': '单个文档文件不能超过 10MB。'})
            source_file = uploaded
        elif not content:
            raise ValidationError({'content': '请输入或上传文本内容。'})
        else:
            metadata['text'] = content
    elif uploaded is not None:
        raise ValidationError({'file': '该来源类型不接受文件上传。'})

    if source_file is not None and source_file.size > 25 * 1024 * 1024:
        raise ValidationError({'file': '单个文档文件不能超过 25MB。'})
    if source_type in TREE_SOURCE_URL_TYPES and not url:
        raise ValidationError({'url': '请提供公开 HTTPS 链接。'})
    if source_type == ProjectSource.Type.COURSE_ALBUM and not payload.get('album_id'):
        raise ValidationError({'album_id': '请选择一个站内课程专辑。'})

    if build.project_id is not None:
        scope = ProjectSource.OwnerScope.PROJECT
    elif build.created_by_id is None:
        scope = ProjectSource.OwnerScope.PLATFORM_CORPUS
    else:
        scope = ProjectSource.OwnerScope.STANDALONE_BUILD
    source = ProjectSource.objects.create(
        project_id=build.project_id, user=user, owner_scope=scope, source_type=source_type,
        title=title or ('' if source_type in TREE_SOURCE_URL_TYPES else '主线文档'),
        source_url=url, file=source_file, metadata=metadata,
        mime_type=uploaded.content_type[:120] if uploaded and uploaded.content_type else '',
        file_size=uploaded.size if uploaded else 0,
    )
    source = process_project_source(source.pk)
    if source.status == ProjectSource.Status.FAILED:
        error = source.error_message
        source.delete()
        raise ValidationError(error)
    if not title and source_type == ProjectSource.Type.TEXT and source.toc_tree:
        source.title = source.toc_tree[0]['title'][:240]
        source.save(update_fields=('title', 'updated_at'))
    return source


class TreeSourceView(BuildStatusView):
    def get_build(self, request, build_id, *, write=False, lock=False):
        builds = _visible_builds(request.user)
        if write and not is_platform_admin(request.user):
            builds = builds.filter(created_by=request.user)
        if lock:
            builds = builds.select_for_update(of=('self',))
        return get_object_or_404(builds, pk=build_id)

    def serialize_sources(self, build, sources, *, many=False):
        alignments = defaultdict(list)
        rows = source_alignment.build_alignments(build)
        if not many:
            rows = rows.filter(project_source=sources)
        for row in rows:
            alignments[row.project_source_id].append(row)
        return TreeSourceSerializer(sources, many=many, context={'build': build, 'alignments': alignments}).data


class TreeSourceListView(TreeSourceView):
    parser_classes = (JSONParser, MultiPartParser, FormParser)

    def get(self, request, build_id):
        build = self.get_build(request, build_id)
        sources = source_alignment.linked_sources(build).order_by(
            Case(When(pk=build.primary_source_id, then=0), default=1), '-created_at', '-pk',
        )
        albums = []
        try:
            albums = [
                {'id': row.pk, 'name': row.name, 'description': row.description}
                for row in public_asset_service.album_candidates(build, request.user)
            ]
        except Exception:
            logger.warning('album_candidates failed for build %s', build.pk, exc_info=True)
        return Response({
            'sources': self.serialize_sources(build, sources, many=True),
            'coverage': source_alignment.build_source_coverage_summary(build),
            'albums': albums,
        })

    def post(self, request, build_id):
        build = self.get_build(request, build_id, write=True)
        uploaded = request.FILES.get('file')
        serializer = CreateTreeSourceSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload = serializer.validated_data
        source_id = payload.get('project_source_id')
        if source_id is not None:
            new_fields = ('source_kind', 'title', 'url', 'content', 'outline_text', 'album_id')
            if uploaded is not None or any(payload.get(field) for field in new_fields):
                raise ValidationError({'project_source_id': '关联已有资料时请勿同时提交新资料内容。'})
        else:
            if build.project_id is not None and learner_identity(request.user) is not None:
                raise PermissionDenied('请在本人个人空间中处理项目来源。')
            source_id = _create_project_source(build, request.user, payload, uploaded).pk

        with transaction.atomic():
            build = self.get_build(request, build_id, write=True, lock=True)
            source = get_object_or_404(source_alignment.accessible_sources(build), pk=source_id)
            if source.project_id is not None and learner_identity(request.user) is not None:
                raise PermissionDenied('请在本人个人空间中处理项目来源。')
            if payload['auto_align'] and source.status != ProjectSource.Status.READY:
                raise ValidationError('该主线资料尚未解析就绪，暂时无法执行语义对齐。')
            if source.owner_scope == ProjectSource.OwnerScope.PROJECT:
                source = backfill_source_toc(source)
            build.sources.add(source)
            if payload['is_primary'] and build.primary_source_id != source.pk:
                build.primary_source = source
                build.save(update_fields=('primary_source', 'updated_at'))

        alignment_result = None
        if payload['auto_align']:
            result = source_alignment.align_project_source(build, source)
            alignment_result = {key: result[key] for key in ('used_ai', 'created_count', 'coverage')}
        return Response({
            'source': self.serialize_sources(build, source),
            'coverage': source_alignment.build_source_coverage_summary(build),
            'alignment_result': alignment_result,
        }, status=status.HTTP_201_CREATED)


class TreeSourceDetailView(TreeSourceView):
    def get(self, request, build_id, source_id):
        build = self.get_build(request, build_id)
        source = get_object_or_404(source_alignment.linked_sources(build), pk=source_id)
        return Response(self.serialize_sources(build, source))

    def delete(self, request, build_id, source_id):
        with transaction.atomic():
            build = self.get_build(request, build_id, write=True, lock=True)
            source = get_object_or_404(source_alignment.linked_sources(build), pk=source_id)
            SourceAlignment.objects.filter(build=build, project_source=source).delete()
            if build.primary_source_id == source.pk:
                build.primary_source = None
                build.save(update_fields=('primary_source', 'updated_at'))
            build.sources.remove(source)
        return Response(status=status.HTTP_204_NO_CONTENT)


class TreeSourceAlignView(TreeSourceView):
    http_method_names = ('post', 'options')

    def post(self, request, build_id, source_id):
        build = self.get_build(request, build_id, write=True)
        source = get_object_or_404(source_alignment.linked_sources(build), pk=source_id)
        result = source_alignment.align_project_source(build, source)
        build.refresh_from_db(fields=('primary_source',))
        return Response({
            'source': self.serialize_sources(build, source),
            'used_ai': result['used_ai'],
            'created_count': result['created_count'],
            'coverage': result['coverage'],
            'build_coverage': source_alignment.build_source_coverage_summary(build),
            'alignments': SourceAlignmentSerializer(result['alignments'], many=True).data,
        }, status=status.HTTP_200_OK)


class SourceAlignmentDetailView(TreeSourceView):
    http_method_names = ('patch', 'delete', 'options')

    def patch(self, request, build_id, source_id, alignment_id):
        serializer = SourceAlignmentUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        with transaction.atomic():
            build = self.get_build(request, build_id, write=True, lock=True)
            alignment = get_object_or_404(
                source_alignment.build_alignments(build), project_source_id=source_id, pk=alignment_id,
            )
            alignment.is_verified = serializer.validated_data['is_verified']
            alignment.save(update_fields=('is_verified', 'updated_at'))
        return Response(SourceAlignmentSerializer(alignment).data, status=status.HTTP_200_OK)

    def delete(self, request, build_id, source_id, alignment_id):
        with transaction.atomic():
            build = self.get_build(request, build_id, write=True, lock=True)
            alignment = get_object_or_404(
                source_alignment.build_alignments(build), project_source_id=source_id, pk=alignment_id,
            )
            alignment.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class AtomMicroLessonView(BuildStatusView):
    def _lesson_response(self, build, atom, lesson, citations, learner_level, style):
        if lesson is not None and lesson.pk is not None:
            return Response(AtomMicroLessonSerializer(lesson).data, status=status.HTTP_200_OK)

        tier, label = public_asset_service.compute_atom_difficulty(atom)
        data = {
            'exists': False,
            'atom': atom.pk,
            'build': str(build.pk),
            'difficulty_tier': tier,
            'difficulty_label': label,
            'learner_level': learner_level,
            'style': style,
            'is_source_grounded': bool(citations),
            'citations': citations,
        }
        if lesson is not None:
            data['status'] = lesson.status
            if lesson.failure_reason:
                data.update(failure_reason=lesson.failure_reason, error_message=lesson.error_message)
        return Response(data, status=status.HTTP_200_OK)

    def get(self, request, build_id, atom_id):
        build = get_object_or_404(_visible_builds(request.user), pk=build_id)
        atom = get_object_or_404(TreeAtomPoint, build=build, pk=atom_id)
        serializer = AtomMicroLessonRequestSerializer(data={
            key: request.query_params[key]
            for key in ('learner_level', 'style', 'poll_generation') if key in request.query_params
        })
        serializer.is_valid(raise_exception=True)
        payload = serializer.validated_data
        learner_level = micro_lesson_service.resolve_learner_level(build, payload.get('learner_level'))
        lesson, citations = micro_lesson_service.get_or_generate_micro_lesson(
            build, atom, learner_level=learner_level, style=payload['style'], user=request.user,
            poll_generation=payload['poll_generation'],
        )
        return self._lesson_response(build, atom, lesson, citations, learner_level, payload['style'])

    def post(self, request, build_id, atom_id):
        build = get_object_or_404(_visible_builds(request.user), pk=build_id)
        atom = get_object_or_404(TreeAtomPoint, build=build, pk=atom_id)
        serializer = AtomMicroLessonRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload = serializer.validated_data
        learner_level = micro_lesson_service.resolve_learner_level(build, payload.get('learner_level'))
        lesson, citations = micro_lesson_service.get_or_generate_micro_lesson(
            build,
            atom,
            generate=True,
            regenerate=payload['regenerate'],
            style=payload['style'],
            learner_level=learner_level,
            user=request.user,
        )
        return self._lesson_response(build, atom, lesson, citations, learner_level, payload['style'])
