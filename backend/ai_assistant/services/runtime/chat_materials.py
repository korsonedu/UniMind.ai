"""Resolve a user-selected excerpt from the same authorized data at lookup and send."""
from hashlib import sha256
from uuid import UUID

from django.db.models import Q
from rest_framework import serializers
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError

from ai_assistant.models import AIChatMessage, ProjectSource, ProjectStudioArtifact
from courses.access import visible_courses_for
from knowledge_builder.build_state import visible_builds
from knowledge_builder.models import TreeAtomPoint
from users.feature_access import has_learning_feature
from .workbench_grounding import is_personal_space


class Document(serializers.Serializer):
    title = serializers.CharField(max_length=240)
    text = serializers.CharField(max_length=12000)
    truncated = serializers.BooleanField(default=False)


class Reference(serializers.Serializer):
    kind = serializers.ChoiceField(choices=['对话', '分支', '资料', '知识点', '学习成果', '课程'])
    id = serializers.CharField(max_length=64)
    version = serializers.CharField(max_length=64)
    chunk_id = serializers.IntegerField(min_value=1, max_value=2 ** 63 - 1, required=False)
    offset = serializers.IntegerField(min_value=0, max_value=2 ** 31 - 1, required=False)


class Origin(serializers.Serializer):
    message = serializers.IntegerField(min_value=1, max_value=2 ** 63 - 1)
    action = serializers.ChoiceField(choices=['branch', 'edit', 'explain', 'regenerate', 'reply'])
    basis = serializers.ChoiceField(choices=['original', 'latest'], required=False)
    excerpt = serializers.CharField(max_length=3000, required=False, allow_blank=True)


class Passage(serializers.Serializer):
    sourceId = serializers.CharField(max_length=36)
    updated = serializers.CharField(max_length=48)
    chunkId = serializers.IntegerField(min_value=1, max_value=2 ** 63 - 1, required=False)
    quote = serializers.CharField(max_length=3000, required=False)
    pageNumber = serializers.IntegerField(min_value=1, required=False)
    region = serializers.ListField(child=serializers.FloatField(min_value=0, max_value=1), min_length=4, max_length=4, required=False)


class ChatMaterials(serializers.Serializer):
    passage = Passage(required=False)
    temporary_note_ids = serializers.ListField(child=serializers.IntegerField(min_value=1, max_value=2 ** 63 - 1), max_length=30, required=False)
    documents = Document(many=True, max_length=3, required=False)
    references = Reference(many=True, max_length=5, required=False)
    origin = Origin(required=False)


def lookup(user, kind, term='', pk=None, chunk_id=None, offset=0):
    if kind in ('对话', '分支', '重要观点'):
        rows = AIChatMessage.objects.filter(user=user, bot__is_xiaoyu=True).exclude(content='[Thinking...]')
        if kind == '分支':
            branches = rows.filter(metadata__chat_materials__origin__action='branch').values('conversation_id')
            rows = rows.filter(conversation_id__in=branches)
        if kind == '重要观点':
            rows = rows.filter(metadata__important=True)
        rows = rows.filter(role__in=['user', 'assistant'] if term or pk or kind == '重要观点' else ['user'])
        rows = rows.order_by('-pk')
        title = body = 'content'
    elif kind == '课程':
        if not has_learning_feature(user, 'course.video'):
            return
        rows = visible_courses_for(user)
        title, body = 'title', 'description'
    elif not is_personal_space(user):
        return
    elif kind == '知识点':
        rows = TreeAtomPoint.objects.filter(build__in=visible_builds(user).filter(created_by=user)).select_related(
            'build', 'block_assignment__step')
        title, body = 'name', 'goal_statement'
    elif kind in ('资料', '学习成果'):
        if kind == '学习成果' and (not pk or pk.startswith('outcome-')):
            from ai_assistant.models import ProjectLearningEvent
            events = ProjectLearningEvent.objects.filter(project__user=user, kind='complete',
                content__has_key='summary').exclude(content__has_key='exclude_from_recall')
            if pk:
                key = pk.removeprefix('outcome-')
                if not key.isascii() or not key.isdigit() or not 0 < int(key) < 2**63:
                    return
                events = events.filter(pk=int(key))
            if term:
                events = events.filter(Q(content__summary__goal__icontains=term) |
                                       Q(content__summary__stages__icontains=term) | Q(project__name__icontains=term))
            if has_learning_feature(user, 'quiz.exam'):
                for event in events[:5]:
                    summary = event.content['summary']
                    title = summary['goal']
                    lines = ['结项记录 · ' + event.created_at.date().isoformat(), title]
                    for stage in summary['stages']:
                        score = '暂无评分' if stage.get('score') is None else f"{stage['score']}/{stage['max_score']}"
                        lines.append(stage['title'] + ' · ' + score)
                    text = '\n'.join(lines)[:3000]
                    yield {'kind': kind, 'id': f'outcome-{event.pk}', 'project_id': event.project_id,
                           'title': title, 'text': text, 'version': sha256(text.encode()).hexdigest()}
            if pk:
                return
        model = ProjectSource if kind == '资料' else ProjectStudioArtifact
        rows = model.objects.filter(user=user, project__user=user, status='ready')
        if kind == '资料':
            rows = rows.filter(source_type__in=['pdf', 'docx', 'pptx', 'text'])
        title, body = 'title', 'summary' if kind == '资料' else 'content_markdown'
    else:
        raise ValidationError('请选择引用类型。')
    if pk:
        try:
            key = UUID(pk) if kind in ('资料', '学习成果') else int(pk)
            if isinstance(key, int) and not 0 < key < 2 ** 63:
                raise ValueError
            rows = rows.filter(pk=key)
        except (ValueError, OverflowError) as exc:
            raise ValidationError('引用标识无效。') from exc
    if term:
        condition = Q(**{title + '__icontains': term}) | Q(**{body + '__icontains': term})
        if kind == '资料':
            condition |= Q(pk__in=rows.filter(chunks__content__icontains=term).values('pk'))
        rows = rows.filter(condition)
    for row in rows[:10]:
        extra = {}
        if kind in ('对话', '分支', '重要观点'):
            if row.role == 'assistant':
                from .ulr_history import require_origin
                try:
                    require_origin(user, row.bot_id, row.pk)
                except (PermissionDenied, ValidationError, NotFound):
                    continue
            extra['conversation_id'] = str(row.conversation_id)
        name, text = getattr(row, title)[:120], getattr(row, body) or ''
        if kind in ('资料', '学习成果'):
            extra['project_id'] = row.project_id
        if kind == '知识点':
            extra['project_id'] = row.build.project_id
            extra['build_id'] = str(row.build_id)
            if hasattr(row, 'block_assignment'):
                extra['block_id'] = row.block_assignment.step.block_id
        if kind == '资料':
            chunks = row.chunks.order_by('chunk_index')
            hit = chunks.filter(pk=chunk_id).first() if chunk_id else (
                chunks.filter(content__icontains=term).first() if term else None)
            if chunk_id and not hit:
                continue
            if hit:
                text = hit.content
                extra.update(chunk_id=hit.pk, locator=hit.locator_label)
            else:
                text = '\n'.join(chunks.values_list('content', flat=True)[:5])
        if kind == '学习成果' and row.source_ids:
            available = row.project.workbench_sources.filter(user=user, status='ready', pk__in=row.source_ids)
            if available.count() != len(set(row.source_ids)) or available.filter(updated_at__gt=row.updated_at).exists():
                continue
        start = max(0, text.lower().find(term.lower()) - 60) if term else offset
        if start:
            extra['offset'] = start
        text = text[start:start + 3000]
        version = name + '\n' + text
        if kind in ('资料', '学习成果'):
            version += f"\n{row.updated_at.isoformat()}:{extra.get('chunk_id', '')}"
        yield {**extra, 'kind': kind, 'title': name, 'text': text, 'id': str(row.pk),
               'version': sha256(version.encode()).hexdigest()}


def resolve(user, bot_id, materials):
    result = {}
    if passage := materials.get('passage'):
        try:
            source_id = UUID(passage['sourceId'])
        except ValueError as exc:
            raise ValidationError('资料标识无效。') from exc
        source = ProjectSource.objects.filter(pk=source_id, user=user, project__user=user, status='ready').first()
        if not source or not is_personal_space(user) or source.updated_at != serializers.DateTimeField().run_validation(passage['updated']):
            raise PermissionDenied('原资料已变更或不可用，请重新选择。')
        if 'region' in passage:
            x, y, width, height = passage['region']
            if (not width or not height or x + width > 1.000001 or y + height > 1.000001
                    or 'quote' in passage or 'chunkId' in passage):
                raise ValidationError('请重新框选区域。')
            if source.source_type not in ('pdf', 'image') or passage.get('pageNumber', 1) > max(1, source.unit_count):
                raise ValidationError('请重新选择原页。')
        elif not passage.get('quote') or not source.chunks.filter(pk=passage.get('chunkId'), content__contains=passage['quote']).exists():
            raise ValidationError('未在原文中找到所选文字。')
        result['passage'] = {**passage, 'title': source.title}
    if documents := materials.get('documents'):
        result['documents'] = documents
    if origin := materials.get('origin'):
        row = AIChatMessage.objects.filter(user=user, bot_id=bot_id, pk=origin['message']).first()
        if not row:
            raise ValidationError('原消息已不存在。')
        if row.role == 'assistant':
            from .ulr_history import require_origin
            require_origin(user, bot_id, row.pk)
        excerpt = origin.get('excerpt') or ''
        at = max(0, row.content.find(excerpt) - 800) if excerpt else 0
        result['origin'] = {**origin, 'role': row.role, 'content': row.content[at:at + 4000]}
        if row.role == 'assistant' and origin['action'] in ('explain', 'regenerate', 'reply'):
            prompt = AIChatMessage.objects.filter(user=user, bot_id=bot_id, conversation_id=row.conversation_id,
                                                   pk__lt=row.pk, role='user').order_by('-pk').first()
            if prompt:
                result['origin']['question'] = prompt.content[:4000]
    for ref in materials.get('references', []):
        found = next(lookup(user, ref['kind'], pk=ref['id'], chunk_id=ref.get('chunk_id'),
                            offset=ref.get('offset', 0)), None)
        if not found or found['version'] != ref['version']:
            raise PermissionDenied('引用已更新或不可用，请重新选择。')
        result.setdefault('references', []).append(found)
    return result
