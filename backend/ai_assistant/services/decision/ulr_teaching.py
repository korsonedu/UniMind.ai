"""Versioned decisions for the first ULR teaching flow."""
import re

from core.utils import get_content_institution_id
from quizzes.models import Question
from users.feature_access import has_learning_feature
from ai_assistant.models import AIChatMessage, ProjectLearning, TaskMemoryFrame
from ai_assistant.services.decision import rsi_policy
from ai_assistant.services.views.cards import build_tool_card
from ai_assistant.services.facts.learning_task_evidence import verified_task_events
from ai_assistant.services.facts.learning_tasks import available_project_tasks
from ai_assistant.services.decision.project_learning import assert_learning_turn, current_project
from ai_assistant.services.runtime.ulr_capabilities import create_recheck


PROJECT_WORK = re.compile(
    r'学习路径|学习计划|项目计划|阶段计划|学习安排|(?:调整|制定|生成|推进|修改|更新).{0,8}(?:路径|安排|计划|项目)'
    r'|(?:开始|进入|推进|下一).{0,6}阶段|补救|出.{0,6}新题|换题|再出一'
    r'|\b(?:(?:learning|study|project) (?:path|plan)|(?:next|first) stage|remedial|new (?:question|exercise))\b', re.I)


def continues_exercise(message):
    """An implicit follow-up must refer to the exercise or continue the previous step."""
    if PROJECT_WORK.search(message):
        return False
    if message.strip().rstrip('。.!').casefold() in ('继续', '继续这次学习', '我交了', '我已经完成了', 'continue', 'go on', "i'm done"):
        return True
    return bool(re.search(r'提示|这道题|这题|原题|答案|作答|交卷|提交|做完|答完|评阅|批改|复盘|复测'
                          r'|\b(?:hint|recheck|submitted|finished|graded|grading|my answer|this question)\b', message, re.I))


def selected_task(user, chat_context, current):
    """Resolve an explicit selection, or resume an unfinished exercise in the owned project."""
    activity = current.metadata.get('learning_activity') or {}
    if activity:
        task_id = activity.get('task', {}).get('id')
    else:
        if not continues_exercise(current.content) or any(current.metadata.get(key) for key in (
                'course_context', 'note_attachments', 'note_selection', 'chat_images', 'external_video_context')):
            return None
        previous = AIChatMessage.objects.filter(user=user, bot=current.bot, conversation_id=current.conversation_id,
            role='assistant', pk__lt=current.pk).order_by('-pk').values_list('metadata', flat=True).first() or {}
        if previous.get('ulr_teaching', {}).get('action') not in (None, 'wait', 'respond_to_hint_request'):
            return None
        task_id = previous.get('ulr_task_id')
    if not task_id or not has_learning_feature(user, 'quiz.exam'):
        return None
    project, _ = current_project(user, chat_context, require_project=bool(activity))
    if not project:
        return None
    task = available_project_tasks(project).select_related('exam', 'project__learning').filter(pk=task_id).first()
    if activity or not task or not task.exam_id:
        return task
    if task.purpose != 'diagnostic' and current_teaching_stage(task, task.project.learning) and supports_objective_evidence(user, task):
        return task
    return None


def supports_objective_evidence(user, task):
    if not task or len(task.question_ids) != 1:
        return False
    snapshot = task.question_snapshot.get(str(task.question_ids[0]), {})
    return (snapshot.get('q_type') == 'objective' and bool(snapshot.get('kp_id'))
            and snapshot.get('institution_id') == get_content_institution_id(user)
            and Question.objects.filter(pk=task.question_ids[0], institution_id=snapshot['institution_id']).exists())


def current_teaching_stage(task, state):
    return (state.planning_enabled and state.status == 'active' and task.stage_id == state.current_stage
            and task.knowledge_version_id == (state.plan.get('knowledge_path') or {}).get('version_id'))


def objective_teaching_task(task, review):
    """Decide whether a selected objective exercise still has a hint or recheck decision to make."""
    if not current_teaching_stage(task, task.project.learning) or task.purpose == 'diagnostic':
        return False
    if not review or review['status'] in ('pending', 'grading'):
        return True
    if not review.get('results'):
        return False
    result, = review['results']
    return task.purpose == 'recheck' or (task.assistance == 'hint' and result['score'] == result['max_score'])


def record_decision(user, chat_context, current, task_id):
    """Commit only alongside the successful turn. Formal answers use the existing grading ledger."""
    task = selected_task(user, chat_context, current)
    if not supports_objective_evidence(user, task) or str(task.pk) != task_id:
        return {}, None
    state = ProjectLearning.objects.select_for_update().get(project=task.project)
    if not current_teaching_stage(task, state):
        return {}, None
    assert_learning_turn(task.project, current)
    rows = verified_task_events(task.project, task.knowledge_version_id)['events']
    evidence = next((event.content for event, source, _ in rows if source.pk == task.pk), None)
    if not evidence:
        if not task.exam_id and task.purpose != 'recheck' and ('提示' in current.content or 'hint' in current.content.casefold().split()):
            return {'action': 'respond_to_hint_request', 'presentation': 'unknown'}, None
        return {}, None
    if task.purpose == 'recheck':
        offer = AIChatMessage.objects.filter(user=user, bot=current.bot, role='assistant',
            metadata__ulr_teaching__recheck_task_id=str(task.pk), metadata__ulr_teaching__action='offer_recheck'
        ).order_by('pk').values_list('metadata', flat=True).first()
        linked = {key: offer['ulr_teaching'][key] for key in ('strategy', 'source_result_id')} if offer else {}
        return {'action': 'record_recheck_result', 'result_id': evidence['result_id'],
            'assistance': evidence['assistance'], 'outcome': evidence['outcome'], **linked}, None
    if evidence['assistance'] != 'hint' or evidence['outcome'] != 'success':
        return {}, None

    previous = AIChatMessage.objects.filter(user=user, bot=current.bot, role='assistant',
        metadata__ulr_teaching__source_result_id=evidence['result_id'],
        metadata__ulr_teaching__action__in=('wait', 'no_question', 'offer_recheck', 'already_submitted'),
    ).order_by('-pk').values_list('metadata', flat=True).first()
    prior = previous['ulr_teaching'] if previous else None
    frame_id, program_digest = None, ''
    if not prior:
        frame_id = current.metadata.get('sdtm_frame_id') or (
            current.metadata.get('learning_snapshot') or {}).get('memory_frame_id')
        program_digest = current.metadata.get('sdtm_program_digest') or ''
        frames = TaskMemoryFrame.objects.filter(memory__project=task.project, memory__owner=user)
        frame = frames.filter(pk=frame_id).values_list('pk', 'program__digest').first() if frame_id else None
        if not frame:
            frame = frames.order_by('-revision').values_list('pk', 'program__digest').first()
        if frame:
            frame_id, program_digest = frame
    strategy, log = rsi_policy.select_recheck_timing(task.project, task, current,
        source_result_id=evidence['result_id'], prior_decision=prior,
        sdtm_frame_id=frame_id, sdtm_program_digest=program_digest)
    remaining = max(0, prior['remaining_turns'] - 1) if prior else rsi_policy.RECHECK_DELAYS[strategy]
    decision = {'strategy': strategy, 'source_result_id': evidence['result_id'], 'remaining_turns': remaining}
    if log and rsi_policy.policy_mode(task.project_id) != 'off':
        decision.update(decision_id=log.pk, selection_mode=log.selection_mode, propensity=log.propensity)
    recheck = task.followup_tasks.filter(purpose='recheck').order_by('created_at', 'pk').first()
    if recheck is None and remaining:
        return {**decision, 'action': 'wait'}, None
    if recheck is None:
        recheck = create_recheck(task)
    if recheck is None:
        return {**decision, 'action': 'no_question'}, None
    if recheck.exam_id:
        return {**decision, 'action': 'already_submitted', 'recheck_task_id': str(recheck.pk)}, None
    href = f'/xiaoyu?project={task.project_id}&learning_task={recheck.pk}'
    card = build_tool_card('manage_learning_tasks', {'title': recheck.title, 'href': href})
    return {**decision, 'action': 'offer_recheck', 'recheck_task_id': str(recheck.pk), 'presentation': 'unknown'}, card
