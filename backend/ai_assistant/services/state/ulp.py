"""Rebuild the current unit from project-owned, versioned learner events."""
import json
from hashlib import sha256
from pathlib import Path

from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rest_framework.exceptions import ValidationError

from ai_assistant.models import ProjectLearningEvent, ProjectSource, ProjectSourceChunk
from knowledge_builder.source_corpus import NONREADABLE_SOURCE_CONTENT

UNIT = json.loads((Path(__file__).parents[2] / 'data' / 'ulp_evidence.json').read_text())
MATERIALS = UNIT['materials']


def readable_chunks(project):
    return ProjectSourceChunk.objects.filter(
        source__project=project, source__user_id=project.user_id,
        source__owner_scope=ProjectSource.OwnerScope.PROJECT, source__status=ProjectSource.Status.READY,
        source__is_selected=True, source__source_type__in=['text', 'pdf', 'docx', 'pptx'],
    ).exclude(content__regex=NONREADABLE_SOURCE_CONTENT).order_by('source_id', 'chunk_index')


def reading_unit(chunk):
    version = sha256(chunk.content.encode()).hexdigest()
    return {
        'version': f'reading-1:{chunk.source_id}:{chunk.pk}:{version}',
        'title': '原文能支持你的判断吗？',
        'rubric': ['引文能否直接支持你的主张？', '哪些条件还需要额外证据？'],
        'materials': [{
            'title': f'{chunk.source.title} · {chunk.locator_label}', 'context': chunk.content,
            'prompt': '从这段材料提出一个判断。引用一句原文，说明它能支持什么、还不能推出什么。',
            'rows': [], 'alternative': '',
            'hint': '把原文明确说出的事实和你自己补充的解释分开，再看两者之间缺少哪一步。',
            'example': '例如，记录显示客流增加，不能据此断言顾客更满意。还需要满意度调查或其他独立证据。',
            'reflection': '如果去掉你没有引用的背景，这个结论仍然成立吗？',
        }],
    }


def records(project, unit=UNIT):
    return ProjectLearningEvent.objects.filter(project=project, kind='ulp_activity',
        content__unit=unit['version']).order_by('pk')


def _reviews(project, attempts, *, cutoff=None):
    shared = {e.pk: e for e in attempts if e.content.get('workspace_id') and e.content['action'] == 'submit'}
    if not shared:
        return
    events = project.learning_events.filter(kind='ulp_review', content__unit=UNIT['version']).order_by('pk')
    if cutoff:
        events = events.filter(created_at__lte=cutoff)
    for event in events:
        row = event.content
        attempt = shared.get(row['attempt'])
        if (attempt and attempt.content['unit'] == row['unit'] and attempt.created_at <= event.created_at
                and attempt.content['workspace_id'] == row.get('workspace_id')
                and (not row.get('quote') or row['quote'] in attempt.content['report'])):
            yield event


def verified_submissions(project, cutoff):
    from decimal import InvalidOperation
    from ai_assistant.services.facts.ulp import check_answers
    from users.workspaces.access import membership_for

    submissions = list(project.learning_events.filter(kind='ulp_activity', content__action='submit',
        created_at__lte=cutoff).order_by('pk'))
    units = {UNIT['version']: UNIT}
    chunks = {e.content['chunk'] for e in submissions if e.content.get('chunk')}
    member = membership_for(project.user)
    if chunks and not member:
        for chunk in readable_chunks(project).filter(pk__in=chunks).select_related('source'):
            unit = reading_unit(chunk)
            units[unit['version']] = unit
    reviews = {e.content['attempt']: e for e in _reviews(project, submissions, cutoff=cutoff)}
    for event in submissions:
        data = event.content
        unit = units.get(data['unit'])
        if not unit or not 0 <= data['material'] < len(unit['materials']):
            continue
        if data.get('workspace_id') and (not member or member.workspace_id != data['workspace_id']):
            continue
        try:
            checks = check_answers(unit['materials'][data['material']], data['answers'])
        except (InvalidOperation, ValidationError):
            continue
        if checks == data['checks']:
            yield event, unit, reviews.get(event.pk)


def read_unit(project, index, unit=UNIT):
    materials = unit['materials']
    events = list(records(project, unit))
    available = {0}
    for event in events:
        if event.content['action'] == 'submit':
            available.add(event.content['material'] + 1)
    if index not in available or not 0 <= index < len(materials):
        raise ValidationError('请先完成当前材料。')
    rows = [event for event in events if event.content['material'] == index]
    reviews = {}
    for event in _reviews(project, rows):
        row = event.content
        review = {k: row[k] for k in ('evidence', 'decision', 'note', 'quote')}
        review['earlier'] = reviews.get(row['attempt'])
        reviews[row['attempt']] = review
    attempts = []
    assistance = []
    if index == 0 and project.learning_events.filter(kind='ulp_activity', content__action='teach',
            content__practice_unit=unit['version']).exists():
        assistance.append('coach')
    help_text = []
    draft = None
    sealed = None
    for event in rows:
        data = event.content
        action = data['action']
        if action == 'help':
            assistance.append(data['support'])
            help_text.append(data['issued'])
        elif action == 'seal':
            sealed = data['report']
        elif action == 'submit':
            review = reviews.get(event.pk)
            attempts.append({
                'id': event.pk, 'previous': data.get('previous'), 'at': event.created_at, 'report': data['report'],
                'answers': data['answers'], 'checks': data['checks'], 'assisted': data['assisted'],
                'self_reported': data['self_reported'], 'shared': bool(data.get('workspace_id')),
                'review': review, 'support': data['support'],
            })
            sealed = None
        draft = {key: data.get(key) for key in ('answers', 'report')}
    item = materials[index]
    return {
        'unit': unit['version'], 'title': unit['title'], 'index': index,
        'material': {**{k: item[k] for k in ('title', 'context', 'prompt')},
                     'rows': [{k: row[k] for k in ('label', 'before', 'after')} for row in item['rows']]},
        'available': [m['title'] for i, m in enumerate(materials) if i in available],
        'revision': rows[-1].pk if rows else 0, 'draft': draft, 'sealed': sealed,
        'editing': not rows or rows[-1].content['action'] != 'submit',
        'report_first': index > 0 and not attempts and not sealed,
        'support': assistance, 'help_text': help_text, 'attempts': attempts,
    }


def teaching_source_scope(project, build, blocks):
    from django.db.models import F
    from django.db.models.functions import StrIndex

    refs, sources, anchors = {}, {}, {}
    for pk, quote, title, label, source_id, updated, chunk_id, position in build.source_alignments.filter(
            block_id__in=blocks, is_verified=True, source_chunk__in=readable_chunks(project),
            project_source_id=F('source_chunk__source_id')).exclude(excerpt_quote='').annotate(
                position=StrIndex('source_chunk__content', 'excerpt_quote')).filter(position__gt=0).values_list(
                'block_id', 'excerpt_quote', 'project_source__title', 'locator',
                'project_source_id', 'project_source__updated_at', 'source_chunk_id', 'position'):
        if pk not in sources:
            sources[pk] = {'title': title, 'locator': label, 'quote': quote[:700]}
            anchors[pk] = {'sourceId': str(source_id), 'chunkId': chunk_id, 'locator': label, 'updated': updated.isoformat(),
                           'span': [position - 1, min(len(quote), 700)]}
            refs[str(pk)] = [str(source_id), updated.isoformat(), sha256(quote.encode()).hexdigest()]
    return sources, {'source_anchors': anchors, 'source_refs': refs, 'legacy_sources': bool(refs) or build.source_alignments.exists()}


def teaching_events(project, unit):
    return records(project, {'version': unit}).exclude(content__has_key='conversation_id', message__isnull=True)


def sources_current(refs, state):
    if refs is None:
        return not state['legacy_sources']
    return all(state['source_refs'].get(key) == ref for key, ref in refs.items())


def visible_teaching_event(data, state):
    if sources_current(data.get('source_refs'), state):
        return data
    # Keep the learner's own words and the event cursor, never the withdrawn answer or its derivatives.
    return {'intent': data['intent'], 'text': data['text'], 'withheld': True, 'turn': {
        'block': data['turn']['block'], 'module': 'feedback', 'message': '这条历史讲解的资料依据已无法核实。',
        'prompt': '', 'aid': 'none', 'feedback': 'end', 'variation': ''}}


def teaching_state(project, build_id):
    """Project-owned ready blocks, active path evidence and the last teaching exchange."""
    from django.shortcuts import get_object_or_404
    from ai_assistant.models import ProjectLearning
    from knowledge_builder.models import BlockStepAtom
    from .knowledge.learning_knowledge import knowledge_state

    build = get_object_or_404(project.knowledge_tree_builds, pk=build_id, created_by=project.user,
                              status__in=['COMPLETED', 'STREAMING'])
    learning = ProjectLearning.objects.filter(project=project).first()
    graph = knowledge_state(project, learning) if learning else {}
    aligned = str((graph.get('builder') or {}).get('build_id')) == str(build.pk)
    nodes = {pk: node for node in graph.get('nodes', []) if aligned for pk in node.get('builder_block_ids', [])}
    blocks = {}
    for block in build.blocks.filter(materialization_status='ready'):
        node = nodes.get(block.pk, {})
        blocks[block.pk] = {
            'id': block.pk, 'title': block.short_title, 'question': block.core_question,
            'summary': block.narrative_summary, 'points': [], 'pitfalls': [], 'parents': [], 'children': [],
            'status': node.get('block_status', {}).get(block.pk, node.get('learning_status', 'unassessed')), 'node': node.get('id'),
            'source': None, 'entry': block.is_entry_block,
        }
    if not blocks:
        raise ValidationError('图谱正在准备第一个知识块。')
    for pk, name, elements, pitfalls in BlockStepAtom.objects.filter(
            step__block_id__in=blocks, atom__build=build).order_by('step__step_index', 'position').values_list(
                'step__block_id', 'atom__name', 'atom__key_elements', 'atom__common_misconceptions'):
        blocks[pk]['points'].extend(str(v) for v in elements or [name])
        blocks[pk]['pitfalls'].extend(str(v) for v in pitfalls or [])
    sources, scope_info = teaching_source_scope(project, build, blocks)
    for pk, source in sources.items():
        blocks[pk]['source'] = source
    for a, b in build.block_edges.filter(is_retained=True, edge_kind='unidirectional').values_list('from_block_id', 'to_block_id'):
        if a in blocks and b in blocks:
            blocks[a]['children'].append(b)
            blocks[b]['parents'].append(a)
    bridges = {}
    for pk, a, b, reason in build.cross_block_interfaces.filter(
            from_block_id__in=blocks, to_block_id__in=blocks, block_edge__is_retained=True,
            from_atom__build=build, to_atom__build=build).values_list(
                'pk', 'from_block_id', 'to_block_id', 'bridge_explanation'):
        if b in blocks[a]['children']:
            bridges[pk] = {'id': pk, 'from': a, 'to': b, 'title': blocks[b]['title'], 'use': reason}
    version = graph.get('version_id') if aligned else None
    scope = f"ulp-live:{build.pk}:{build.checkpoint.get('teaching_version', build.version)}"
    events = teaching_events(project, scope)
    recent = list(events.reverse()[:12])
    reviews = {}
    for data in events.filter(content__review__block__isnull=False).values_list('content', flat=True):
        review = data.get('review') if sources_current(data.get('source_refs'), scope_info) else None
        if review and review['block'] in blocks:
            reviews[review['block']] = {**review, 'source_refs': data.get('source_refs', {})}
    suggested = next((pk for rec in graph.get('recommendations', []) for pk, n in nodes.items()
                      if pk in blocks and rec['node_id'] == n['id']
                      and (rec['mode'] == 'transfer' or blocks[pk]['status'] != 'supported')), None)
    entry = next((i for i, block in blocks.items() if block['entry']), next(iter(blocks)))
    return {**scope_info, 'unit': scope, 'version': version, 'goal': build.subject,
            'requirements': {k: build.requirements.get(k) for k in ('baseline_level', 'intent_mode', 'custom_note')},
            'blocks': blocks, 'suggested': suggested or entry, 'bridges': bridges, 'reviews': reviews,
            'deadline': learning.plan.get('deadline') if aligned and learning.planning_enabled else None,
            'history': [visible_teaching_event(r.content, scope_info) for r in reversed(recent)],
            'revision': recent[0].pk if recent else 0}


def teaching_history(project, state):
    events = teaching_events(project, state['unit']).filter(pk__lte=state['revision'])
    for data in events.reverse().values_list('content', flat=True).iterator(chunk_size=32):
        yield visible_teaching_event(data, state)


def block_evidence(project, state, block):
    # A reply belongs to the task the learner saw, even when the next turn changes blocks.
    rows = teaching_events(project, state['unit']).filter(
        pk__lte=state['revision'], content__block=block,
        content__observation__result__in=['gap', 'progress', 'unclear'],
    ).reverse()

    def latest_visible(events):
        for obs, refs in events.values_list('content__observation', 'content__source_refs').iterator(chunk_size=16):
            if sources_current(refs, state):
                return {'observation': obs, 'source_refs': refs or {}}
        return {}

    latest = latest_visible(rows)
    obs = latest.get('observation')
    if obs and (not obs.get('checked') or obs['result'] == 'unclear'):
        latest['previous_check'] = latest_visible(rows.filter(
            content__observation__checked=True, content__observation__condition='no_in_app_hint',
            content__observation__result__in=['progress', 'gap']))
    return latest


def teaching_progress(project, build_id, deadline):
    build = project.knowledge_tree_builds.filter(pk=build_id, created_by=project.user,
                                                 status__in=['COMPLETED', 'STREAMING']).first()
    if not build:
        return {}
    unit = f"ulp-live:{build.pk}:{build.checkpoint.get('teaching_version', build.version)}"
    events = teaching_events(project, unit)
    if not events.exists():
        return {}
    ready = build.blocks.filter(materialization_status='ready').values_list('pk', flat=True)
    _, scope = teaching_source_scope(project, build, ready)
    progress, due = {}, {}
    resume = None
    # The student's answer can concern a different block from the teacher's next step.
    for pk, version, shown, answered, result, condition, checked, reviewed, review_at, refs in events.values_list(
            'pk', 'content__version_id',
            'content__turn__block', 'content__block', 'content__observation__result',
            'content__observation__condition', 'content__observation__checked', 'content__review__block',
            'content__review__due_at', 'content__source_refs').iterator():
        if not sources_current(refs, scope):
            resume = None
            continue
        resume = (shown, pk)
        progress.setdefault(shown, {'status': 'exploring'})
        if result:
            stage = progress.setdefault(answered, {'status': 'exploring'})
            if build.is_interest_learning and result in ('progress', 'gap'):
                stage['status'] = 'explored'
            stage.setdefault('ulp', 'practice')
            # Keep the displayed result and its source together across subsequent hints.
            if result in ('progress', 'gap') and condition == 'no_in_app_hint' and (checked or review_at):
                stage['ulp'] = 'applied' if result == 'progress' else 'practice'
                stage['ulp_observation'] = {'event_id': pk, 'version_id': version,
                                            'result': result, 'condition': condition}
        if reviewed is not None:
            due[reviewed] = parse_datetime(review_at) if review_at else None
    if resume and resume[0] in ready:
        progress[resume[0]]['ulp_resume'] = {'unit': unit, 'revision': resume[1]}
    now = timezone.now()
    if not deadline or timezone.localdate(now).isoformat() <= deadline:
        for block, when in due.items():
            if when and when <= now and block in progress:
                progress[block]['ulp_review_due'] = True
    return progress
