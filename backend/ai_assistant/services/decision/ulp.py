"""ULP v7: choose a teaching intervention from observations, not a course name."""

from datetime import timedelta

from django.utils import timezone
from django.utils.dateparse import parse_datetime

POLICY = 'ulp-v7.16'


def next_activity(checks, assisted, review=None, *, alternative=''):
    """Keep the learner's decision explicit. Text judgements require a reviewer."""
    def choose(module, responsibility, reason, cue=''):
        return {'module': module, 'responsibility': responsibility, 'reason': reason, 'cue': cue}

    gaps = [check for check in checks if not check['correct']]
    if gaps:
        if gaps[0].get('kind') == 'quote':
            return choose('revise', '核对引文，再检查判断', '材料中没有找到这段原话。', gaps[0]['cue'])
        return choose('contrast', gaps[0]['label'], '计算结果与材料不符，先核对这一项。', gaps[0]['cue'])
    if checks and checks[0].get('kind') == 'quote':
        return choose('verify', '试着找一个符合引文、却不支持你结论的反例',
                      '已在原文中找到引句。还需要检查它能否支持你的判断。')
    if review:
        if review['evidence'] == 'measure':
            return choose('contrast', '构造总次数相同、参与人数不同的两组记录，再修改原句',
                          '先分清次数和人数。')
        if review['evidence'] == 'causality':
            return choose('contrast', '提出一项能区分两种解释的比较，写明还不能排除什么',
                          '前后发生的变化，可能有多种解释。', alternative)
        if review['evidence'] == 'revise':
            return choose('revise', '说明材料能支持的结论和仍需核实的条件', '看看哪一句超出了材料能证明的范围。')
        if review['decision'] == 'revise':
            return choose('revise', '写出建议以及会让你改变建议的条件', '建议还需要依据。')
        if review['decision'] == 'pending':
            return choose('verify', '检查你的建议依赖哪些条件', '对证据范围的判断合理。')
    if review and assisted is None:
        return choose('transfer', '在新材料上独立判断', '这份报告已通过复核。本次作答方式尚未说明。')
    if review and assisted is False:
        return choose('complete', '换一份材料检验自己的判断', '这份报告的计算、论证和建议均符合要求。')
    if assisted:
        return choose('transfer', '在新材料上独立判断', '计算正确。下一次试着自己判断哪些数据最关键。')
    return choose('verify', '检查结论的依据与建议的条件', '两项计算都正确。再检查一下，数字能支持你写的每个结论吗？')


def due_review(state, block):
    review = state['reviews'].get(block)
    if not review or not review['due_at']:
        return None
    now = timezone.now()
    if state['deadline'] and timezone.localdate(now).isoformat() > state['deadline']:
        return None
    return review if parse_datetime(review['due_at']) <= now else None


def last_teaching_turn(state):
    # The last visible reply may be an aside, a hint or a pause.
    row = state['history'][-1]
    return row.get('paused_task') or row['turn']


def teaching_context(state, block_id, intent, text, evidence):
    blocks = state['blocks']
    block = blocks[block_id]
    history = state['history']
    prior = [row for row in history if row['turn']['block'] == block_id]
    options = {
        'open': ['explain', 'contrast', 'simulate', 'diagnose', 'verify', 'produce', 'consolidate'],
        'show': ['explain', 'contrast'],
        'try': ['verify'],
        'reply': ['feedback', 'diagnose', 'contrast', 'explain', 'simulate', 'produce', 'verify', 'consolidate'],
    }
    allowed = options[intent]
    candidates = [block_id]
    pending = None
    if intent in ('reply', 'show') and history:
        previous = last_teaching_turn(state)
        if previous['block'] == block_id and previous['prompt']:
            pending = previous
    if intent == 'reply':
        allowed.append('pause')
        if pending:
            allowed.append('resume')
        candidates.extend(block['parents'] + block['children'])
    elif intent == 'show' and prior and prior[-1]['intent'] == 'show':
        candidates.extend(i for i in block['parents'] if blocks[i]['status'] != 'supported')
    review = due_review(state, block_id) if intent == 'try' or (intent == 'reply' and not pending) else None
    return {'goal': state['goal'], 'requirements': state['requirements'], 'current': block_id,
            'allowed': allowed, 'request': intent, 'student': text, 'last_observation': evidence,
            'pending_task': pending,
            'bridges': [v for v in state['bridges'].values() if v['from'] == block_id][:8],
            'recheck': {k: review[k] for k in ('criterion', 'prompt')} if review else None,
            'candidates': [{**blocks[i], 'points': blocks[i]['points'][:6], 'pitfalls': blocks[i]['pitfalls'][:3]}
                           for i in candidates[:10]]}


def answer_quote(task, proposal, text):
    if proposal.get('task_relation', 'answer') != 'answer':
        return ''
    if task['module'] == 'verify' and proposal.get('criterion_status') != 'valid':
        return ''
    quote = proposal.get('evidence_quote', '').strip()
    return quote if quote in text else ''


def observation(state, intent, proposal, text):
    if intent == 'open':
        return None
    previous = last_teaching_turn(state)
    if intent == 'show':
        return {'result': 'help', 'condition': 'assisted', 'focus': previous['prompt'] or previous['message']}
    quote = answer_quote(previous, proposal, text)
    if intent != 'reply' or proposal['result'] == 'unobserved' or not quote:
        return None
    # A verification turn records the conditions in the app, never a claim of mastery.
    condition = 'unknown'
    if previous.get('aid') in ('demo', 'partial', 'clue'):
        condition = 'assisted'
    elif previous['module'] == 'verify' and previous.get('aid') == 'none':
        condition = 'no_in_app_hint'
    result = proposal['result']
    work = proposal.get('work', [])
    if work:
        if all(part['basis'] == 'provided' for part in work):
            return None
        if any(part['basis'] in ('provided', 'guided') for part in work):
            condition = 'assisted'
        elif condition == 'no_in_app_hint' and any(part['basis'] == 'unknown' for part in work):
            condition = 'unknown'
        # Mixed findings guide the next turn but cannot grade the whole skill.
        if any(part['result'] != result for part in work):
            result = 'unclear'
    return {'result': result, 'condition': condition, 'focus': proposal['focus'], 'quote': quote,
            'checked': condition == 'no_in_app_hint' and result in ('gap', 'progress'),
            **({'work': work} if work else {})}


def teach(state, proposal, context):
    if proposal['module'] == 'resume':
        return dict(last_teaching_turn(state))
    turn = {k: proposal[k] for k in ('module', 'block', 'message', 'prompt', 'aid', 'feedback', 'variation')}
    # An explanation can draw on a prerequisite without moving the learner out of the exercise.
    relation = proposal.get('task_relation')
    if context.get('pending_task') and not turn['prompt'] and relation in ('help', 'aside', 'solution'):
        turn['block'] = context['current']
        if relation == 'solution':
            turn['aid'] = 'demo'
    node = state['blocks'][turn['block']]
    turn.update(title=node['title'], node=node['node'], status=node['status'])
    if turn['module'] == 'verify':
        bridge = state['bridges'].get(proposal['bridge_id'])
        if bridge:
            turn.update(bridge_id=bridge['id'], transfer_title=bridge['title'])
        turn.update(criterion=proposal['criterion'], retention_goal=proposal['retention_goal'])
        if (context['recheck'] and turn['block'] == context['current']
                and (context['request'] == 'try' or proposal.get('practice_relation') == 'same_skill')):
            prior = state['reviews'][turn['block']]
            turn.update(retention_goal=prior['goal'], recheck_of=prior['last_at'])
    return turn


def schedule_review(state, user_id, evidence, submitted_at):
    """Use Memorix for timing only. Never update formal grades or the user's training profile."""
    if not evidence or not evidence.get('checked'):
        return None
    from quizzes.memorix.optimizer import W_INIT_D
    from quizzes.memorix.service import load_optimizer

    task = last_teaching_turn(state)
    goal = task.get('retention_goal', '').strip()
    if (task['module'] != 'verify' or task['aid'] != 'none' or not goal
            or evidence['result'] not in ('gap', 'progress')):
        return None
    prior = state['reviews'].get(task['block'])
    passed = evidence['result'] == 'progress'
    if prior:
        if not prior['due_at'] or task.get('recheck_of') != prior['last_at'] or submitted_at < parse_datetime(prior['due_at']):
            return None
    elif not passed or not any(goal in value for value in (state['goal'], state['requirements']['custom_note'] or '')):
        return None

    optimizer = load_optimizer(user_id)
    if prior:
        elapsed = (submitted_at - parse_datetime(prior['last_at'])).total_seconds() / 86400
        stability, difficulty = prior['stability'], prior['difficulty']
        recall = optimizer.predict_retrievability(stability, elapsed, use_ema=True)
        stability, difficulty = optimizer.update_stability(grade=3 if passed else 1, stability=stability,
            difficulty=difficulty, retrievability=recall, use_ema=True)
    else:
        weights = optimizer.serving_weights()
        stability, difficulty = float(weights[2]), float(weights[W_INIT_D])
    days = max(1, round(optimizer.schedule_next_review(stability, difficulty, use_ema=True)))
    due = submitted_at + timedelta(days=days)
    if state['deadline'] and timezone.localdate(due).isoformat() > state['deadline']:
        due = None
    return {'block': task['block'], 'criterion': task['criterion'], 'prompt': task['prompt'], 'goal': goal,
            'quote': evidence['quote'], 'bridge_id': task.get('bridge_id'), 'last_at': submitted_at.isoformat(),
            'stability': float(stability), 'difficulty': float(difficulty), 'due_at': due.isoformat() if due else None}
