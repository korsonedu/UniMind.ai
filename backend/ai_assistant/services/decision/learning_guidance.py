"""Cross-domain teaching suggestions from task evidence, not mastery declarations."""
from collections import Counter, defaultdict
from datetime import datetime
from types import SimpleNamespace
from ai_assistant.services.views.guidance_messages import guidance_text


def _time(task):
    return str((task.get('summary') or {}).get('completed_at') or (task.get('summary') or {}).get('created_at') or task['created_at'])


def _supported(task):
    score = task.get('summary') or {}
    return bool(score.get('max_score') and score['total_score'] / score['max_score'] >= .6)


def _fingerprint(task):
    return tuple(''.join(question['text'].split()).casefold() for question in task.get('payload', {}).get('questions', []))


def _chain_root(task, by_id, block_tasks):
    if task['id'] in block_tasks:
        return block_tasks[task['id']]['block']
    while task.get('source_task_id') in by_id:
        task = by_id[task['source_task_id']]
    return task['id']


def path_guidance(state, tasks, *, progress_at, focus_task_id, block_tasks, observations, language='zh-CN'):
    """Decide the next action and the path's review markers from the same eligible attempts."""
    counts = Counter(row['task_id'] for row in observations if row['assistance'] == 'independent')
    by_stage = defaultdict(list)
    for task in tasks:
        if not task.get('is_current', True):
            continue
        if (task['status'] == 'completed' and task['id'] not in block_tasks
                and counts[task['id']] != len(task['payload']['questions'])):
            task = {**task, 'assistance': 'unknown'}
        by_stage[task['stage_id']].append(task)
    stages = state.plan.get('stages', [])
    decisions = {}
    for stage in stages:
        key = stage['id']
        current = key == state.current_stage
        context = SimpleNamespace(plan=state.plan, current_stage=key, status='active',
                                  feedback=state.feedback if current else '', next_action=state.next_action if current else '')
        groups = defaultdict(list)
        by_id = {task['id']: task for task in by_stage[key]}
        for task in by_stage[key]:
            groups[_chain_root(task, by_id, block_tasks)].append(task)
        if any(task['purpose'] != 'diagnostic' for task in by_stage[key]):
            groups = {key: chain for key, chain in groups.items()
                      if any(task['purpose'] != 'diagnostic' or task['status'] != 'completed' for task in chain)}
        # A completed chain cannot certify another task chain in the same stage.
        chains = sorted(groups.values(), key=lambda chain: not any(t['id'] == focus_task_id for t in chain))
        for chain in chains or [[]]:
            decision = teaching_guidance(context, chain, progress_at=progress_at if current else None,
                block_tasks=block_tasks, observations=observations, language=language)
            if decision['status'] in ('remediate', 'recheck'):
                latest = max((task for task in chain if task['status'] == 'completed'), key=_time, default=None)
                if latest:
                    decision['basis_task_id'] = latest['id']
            decisions[key] = decision
            if decision['status'] != 'review':
                break
    review = [key for key, decision in decisions.items() if decision['status'] == 'review']
    target = state.current_stage
    if target in review or target not in decisions:
        target = next((stage['id'] for stage in stages if stage['id'] not in review
                       and all(parent in review for parent in stage.get('prerequisites', []))), target)
    if state.status != 'active' or target not in decisions:
        decision = teaching_guidance(state, [], language=language)
    else:
        decision = decisions[target]
    return {**decision, 'review_stage_ids': review}


def teaching_guidance(state, tasks, *, progress_at=None, focus_task_id=None, language='zh-CN',
                      block_tasks=None, observations=(), legacy=False):
    block_tasks = block_tasks or {}
    stage_ids = {stage['id'] for stage in state.plan.get('stages', [])}
    tasks = [task for task in tasks if task['stage_id'] in stage_ids]
    all_tasks = tasks
    tasks = [task for task in tasks if task['stage_id'] == state.current_stage]
    by_id = {task['id']: task for task in all_tasks}
    focus = by_id.get(focus_task_id)
    if not focus and tasks and tasks[0]['id'] in block_tasks:
        focus = tasks[0]
    if focus and focus['stage_id'] == state.current_stage:
        root = _chain_root(focus, by_id, block_tasks)
        tasks = [task for task in tasks if _chain_root(task, by_id, block_tasks) == root]
    result = {'status': 'start', 'feedback': '', 'next_action': state.next_action,
              'task_id': None, 'stage_id': state.current_stage, 'reason': '', 'stalled': False}
    if state.status != 'active':
        return {**result, 'status': 'inactive', 'feedback': state.feedback,
                'next_action': guidance_text('恢复学习后再根据实际情况继续。', language) if state.status == 'paused' else guidance_text('与小宇核对当前目标和接下来的学习。', language),
                'reason': guidance_text('保留用户当前安排，不因任务完成自动恢复或结束目标。', language)}
    if not tasks:
        return {**result, 'feedback': state.feedback, 'next_action': state.next_action or guidance_text('先明确一段可开始的学习，并准备一个能了解起点的任务。', language),
                'reason': guidance_text('还没有实际任务结果；可以先做起点检查，不要求先建知识地图。', language)}
    activities = [datetime.fromisoformat(_time(task)) for task in tasks if task.get('summary')]
    if progress_at and (not activities or progress_at > max(activities)) and state.feedback:
        return {**result, 'status': 'continue', 'feedback': state.feedback, 'next_action': state.next_action,
                'reason': guidance_text('后续对话已有新的实际观察，沿最近教学反馈继续。', language)}
    processing = [task for task in tasks if task['status'] == 'processing']
    if processing:
        task = processing[-1]
        return {**result, 'status': 'awaiting', 'task_id': task['id'], 'stage_id': task['stage_id'],
                'next_action': guidance_text('等待这次评价完成，再根据原作答继续；不用重复提交。', language),
                'reason': guidance_text('评价尚未完成，不能当作学习成果。', language)}
    failed = [task for task in tasks if task['status'] in ('failed', 'partial')]
    if failed:
        task = failed[-1]
        return {**result, 'status': 'retry', 'task_id': task['id'], 'stage_id': task['stage_id'],
                'next_action': guidance_text('先恢复这次未完成的评价，已成功的部分继续保留。', language),
                'reason': guidance_text('评价失败或部分完成不代表答错，也不触发重复记分。', language)}
    completed = sorted((task for task in tasks if task['status'] == 'completed'), key=_time)
    ready = sorted((task for task in tasks if task['status'] == 'ready'), key=lambda task: task['created_at'], reverse=True)
    if not legacy and not ready and any(task['status'] == 'unavailable' for task in tasks):
        return {**result, 'feedback': state.feedback,
                'next_action': guidance_text('有任务内容当前不可用，请和小宇重新安排，已有成绩继续保留。', language)}
    if focus and focus['id'] in block_tasks and focus['stage_id'] == state.current_stage:
        group = block_tasks[focus['id']]
        if ready:
            task = min(ready, key=lambda item: (-block_tasks[item['id']]['round'], block_tasks[item['id']]['position']))
            return {**result, 'status': 'continue', 'task_id': task['id'],
                    'next_action': guidance_text('继续本轮检测，下一题是“{0}”。', language, task['title'])}
        rounds = {block_tasks[task['id']]['round'] for task in completed}
        checks = sorted((row for row in observations if row.get('builder_block_id') == group['block']
                         and row['event_id'] in rounds), key=lambda row: row['at'])
        if not checks or checks[-1]['event_id'] != max(rounds):
            return {**result, 'status': 'recheck',
                    'next_action': guidance_text('本轮检测缺少可核实的完整记录，请先核对作答。', language)}
        if checks[-1]['outcome'] == 'failure':
            return {**result, 'status': 'remediate',
                    'next_action': guidance_text('先复盘本轮检测未通过的知识点，再重新练习。', language)}
        if len(checks) < 2 or any(row['outcome'] != 'success' or row['assistance'] != 'independent' for row in checks[-2:]):
            return {**result, 'status': 'recheck',
                    'next_action': guidance_text('本轮检测已通过，请换一组题独立复测。', language)}
        return {**result, 'status': 'review',
                'next_action': guidance_text('已连续通过两轮独立检测，按计划复习本块。', language)}
    if not completed:
        task = next((task for task in ready if task.get('purpose') == 'diagnostic'), ready[0] if ready else None)
        return {**result, 'task_id': task['id'] if task else None, 'stage_id': task['stage_id'] if task else state.current_stage,
                'next_action': guidance_text('先完成“{0}”，了解起点和需要哪些帮助。', language, task['title']) if task else guidance_text('现有任务内容不可用，先和小宇重新准备。', language),
                'reason': guidance_text('尚无作答结果；安排起点检查，不预先判断掌握。', language)}
    latest = completed[-1]
    score = latest['summary']
    feedback = guidance_text('最近完成“{0}”，本次评价 {1}/{2}。', language, latest['title'], score['total_score'], score['max_score'])
    if score.get('label_source') == 'model_rubric_grade':
        feedback += guidance_text('这是模型依据标准的评价，尚未独立复核。', language)
    result.update(feedback=feedback, stage_id=latest['stage_id'])
    by_id = {task['id']: task for task in tasks}
    same_stage = [task for task in completed if task['stage_id'] == latest['stage_id'] and (
        (task.get('node_id') == latest['node_id'] and task.get('mode') == latest.get('mode')) if latest.get('node_id') else _chain_root(task, by_id, {}) == _chain_root(latest, by_id, {}))]

    recent = same_stage[-2:]
    if not _supported(latest):
        stalled = len(recent) == 2 and all(not _supported(task) for task in recent)
        child = next((task for task in ready if task.get('source_task_id') == latest['id']), None)
        return {**result, 'status': 'remediate', 'task_id': child['id'] if child else latest['id'], 'stage_id': child['stage_id'] if child else latest['stage_id'], 'stalled': stalled,
                'next_action': guidance_text('先询问最具体的卡点，换一种讲解方式并缩小任务，再准备一次检查。', language) if stalled else guidance_text('先对照原作答和评价标准解释缺口，再准备更小的同类任务。', language),
                'reason': guidance_text('连续两次任务出现缺口，优先改变教学策略。', language) if stalled else guidance_text('当前成果存在缺口，不能用完成题数代替理解。', language)}
    if latest.get('purpose') == 'diagnostic':
        child = next((task for task in ready if task.get('source_task_id') == latest['id']), None)
        return {**result, 'status': 'continue', 'task_id': child['id'] if child else None,
                'stage_id': child['stage_id'] if child else latest['stage_id'],
                'next_action': guidance_text('根据起点继续“{0}”，结合讲解与实际任务了解表现。', language, child['title']) if child else guidance_text('根据这次起点表现准备一段针对性讲解与任务，再检查能否独立运用。', language),
                'reason': guidance_text('起点任务用于选择教学起点，单次结果不直接判定掌握。', language)}
    independent = [task for task in same_stage if _supported(task) and task['assistance'] == 'independent']
    distinct = {key for task in independent if (key := _fingerprint(task))}
    if latest['assistance'] != 'independent' or len(distinct) < 2:
        child = next((task for task in ready if task.get('source_task_id') == latest['id'] and task.get('purpose') == 'recheck'), None)
        return {**result, 'status': 'recheck', 'task_id': child['id'] if child else None,
                'next_action': guidance_text('回顾必要讲解后，准备不同的任务再检查；如实记录作答时获得的帮助。', language),
                'reason': guidance_text('有提示、逐步引导、帮助未知或只有一次支持观察，都不足以推断稳定独立表现。', language)}
    remaining = [task for task in all_tasks if task['status'] == 'ready']
    task = next((task for task in remaining if task['stage_id'] != latest['stage_id']), ready[0] if ready else None)
    return {**result, 'status': 'continue' if task else 'review', 'task_id': task['id'] if task else None,
            'stage_id': task['stage_id'] if task else latest['stage_id'],
            'next_action': guidance_text('可以继续“{0}”，保留之后的复习与换情境检查。', language, task['title']) if task else guidance_text('本轮已有不同任务的支持观察，和小宇约定延迟复测或下一阶段；整个目标仍需另行核对。', language),
            'reason': guidance_text('同阶段已有不同任务的独立支持观察，只作为推进教学的建议，不自动标记掌握。', language)}
