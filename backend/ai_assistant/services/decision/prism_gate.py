"""Ground turn-specific bindings, resolve precedence and gate unresolved plans."""
from ai_assistant.services.state.prism.prism_bindings import (
    canonical_bindings, condition_domains, bindings_for, bind_decision,
)


def clarification(user, bot, identity):
    from ai_assistant.models import AIChatMessage
    from ai_assistant.services.state.prism.prism_memory import context, mode
    if mode() != 'active' or not identity or not bot or bot.bot_type != 'planner':
        return ''
    question = AIChatMessage.objects.filter(user=user, bot=bot, role='user', pk=identity.get('message_id'),
        conversation_id=identity.get('conversation_id')).select_related('user', 'bot').first()
    if not question:
        return ''
    conflicts = context(question).get('decision', {}).get('conflicts', {})
    metadata = {**question.metadata}
    if conflicts:
        metadata['prism_clarification'] = True
    else:
        metadata.pop('prism_clarification', None)
    if metadata != question.metadata:
        question.metadata = metadata
        question.save(update_fields=['metadata'])
    if not conflicts:
        return ''
    from ai_assistant.services.language import message_language
    english = message_language(question) == 'en'
    names = {'layout': ('呈现方式', 'presentation'), 'depth': ('讲解深度', 'explanation depth'), 'anchor': ('材料定位', 'reference style')}
    labels = {'diagram': ('图解', 'a diagram'), 'worked_example': ('分步算例', 'a worked example'),
        'hint': ('提示', 'hints'), 'full': ('完整讲解', 'a full explanation'),
        'formula': ('关系式', 'the formula'), 'timestamp': ('课程时间点', 'a course timestamp')}
    index = int(english)
    options = ['{}：{}'.format(names.get(key, ('讲解安排', 'explanation'))[index],
        ' / '.join(labels.get(value, (value, value))[index] for value in values)) for key, values in conflicts.items()]
    return ("I have different preferences recorded for this task. Which would you like this time?\n" if english else
        '这次任务有不同的有效讲解约定。你希望这次采用哪一种？\n') + '\n'.join(options)
