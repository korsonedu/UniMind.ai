"""Small model-visible groups; discovery only reveals already authorized tools."""
import re

from ai_engine.tool_router import classify_intent_keywords

from ai_assistant.services.learning_experiments import (
    EXPERIMENT_BUILDERS, EXERCISE_REQUEST, LESSON_EXPERIMENT_PREFIXES, VISUAL_DEMO_REQUEST,
)
from .ulr_continuation import CONTINUATION_NAME, SHORT_ACCEPTANCES, short_reply


_DRAWING_NOUN = r'(?:chart|diagram|graph|sketch)'
_DRAWING_CONDITION = r'if (?:useful|helpful|it helps)'
NON_REQUIRED_DRAWING = re.compile(
    r'(?:不用|不必|无需|不要|别)\s*(?:重新|重|再)?画|只用文字'
    r"|\b(?:(?:do not|don['’]t|no need to)\s+(?:re)?(?:draw|plot|sketch)|no (?:chart|graph|sketch))\b"
    rf'|\b{_DRAWING_NOUN}(?: is (?:fine|okay|optional))? (?:only )?{_DRAWING_CONDITION}\b'
    rf'|\b{_DRAWING_CONDITION},? +(?:please +)?(?:plot|sketch|(?:draw|include|show|use) +(?:\w+ +){{0,3}}{_DRAWING_NOUN})\b',
    re.IGNORECASE,
)


GROUPS = {
    'workbench': ('项目资料', '检索和阅读本轮选中的项目资料。',
                  ('search_workbench_sources', 'read_workbench_source_chunks')),
    'recall': ('继续学习与回顾', '找回学习记忆，并按来源读取旧问答、讲稿、作答、错题或复习记录。',
               ('recall_learning', 'read_learning_source')),
    'project': ('目标学习与跟进', '读取当前项目；规划阶段、查公开资源、记录实际学习反馈、调整与主动跟进。', (
        'read_learning_project', 'plan_learning_project', 'record_learning_progress',
        'set_learning_followup', 'find_learning_resources', 'manage_learning_resources', 'manage_learning_strategies')),
    'knowledge': ('知识地图与证据路径', '组织带来源知识单元、有向前置关系与目标深度；登记检查任务并更新贝叶斯证据。', (
        'read_learning_project', 'manage_learning_knowledge', 'manage_learning_tasks', 'plan_learning_project', 'record_learning_progress',
        'manage_learning_resources', 'find_learning_resources')),
    'tasks': ('项目任务与成果复盘', '规划可开始的阶段并准备本人项目开放任务或题库练习，读取原作答、评价标准和结果，安排补救与换题检验。无需先建知识地图。', (
        'read_learning_project', 'manage_learning_tasks', 'record_learning_progress', 'set_learning_followup',
        'get_practice_questions', 'lookup_question', 'plan_learning_project')),
    'interactive': ('交互讲题', '取题并编写交互实验，在同一分组内完成题目讲解和可操作实验。', (
        'get_practice_questions', 'lookup_question', 'search_knowledge_tree', 'compose_learning_component',
        'build_learning_experiment', 'read_learning_experiment', 'read_session_tool')),
    'authoring': ('编写交互与计算工具', '当用户想亲手操作内容、改变条件并观察结果，或修订这种演示时使用；无需用户说出工具或卡片名称。也可注册会话计算工具。', (
        'compose_learning_component', 'build_learning_experiment', 'read_learning_experiment',
        'register_session_tool', 'read_session_tool')),
    'presentation': ('教学展示与回复选项', '展示公式推导、解题步骤、函数采样图和回复选项，不改变学生数据。', ('present_learning_visual',)),
    'resources': ('课程与知识来源', '查课程、视频讲稿、文章及知识点。', (
        'search_courses', 'search_asr', 'search_articles', 'read_web_article', 'search_knowledge_tree')),
    'practice': ('题目与复习', '查错题、题目、到期复习、练习题和同类题，准备首次诊断作答卡。', (
        'get_user_wrong_questions', 'lookup_question', 'get_due_reviews',
        'get_practice_questions', 'search_similar_questions', 'search_knowledge_tree', 'run_diagnostic')),
    'progress': ('学习进度与结果', '查实际学习时段、统计、最近练习、历史成绩和学习概况。', (
        'get_learning_stats', 'get_learning_sessions', 'get_recent_practice_result',
        'get_exam_history', 'get_report_card', 'get_knowledge_mastery_map')),
    'mastery': ('掌握度与薄弱点', '查掌握图谱、薄弱知识点、Memorix 分析和到期复习。', (
        'search_knowledge_tree', 'get_user_weak_points', 'get_knowledge_mastery_map',
        'get_knowledge_difficulty_analysis', 'get_due_reviews', 'get_learning_stats')),
}
ULR_READ_TOOL_PRIORITY = {name: index for index, name in enumerate((
    'search_knowledge_tree', 'search_courses', 'search_asr', 'lookup_question',
))}
ULR_CONVERSATION_READ_TOOLS = ('search_knowledge_tree', 'lookup_question')
ULR_CONVERSATION_RECALL_TOOLS = ('get_user_wrong_questions', 'read_learning_source', 'recall_learning')
COURSE_READ_REQUEST = re.compile(r'讲稿|讲义|课件|\btranscript\b|\blecture notes\b', re.I)
CONCEPT_QUESTION = re.compile(
    r'^\s*(?:(?:请问|请|帮我)\s*)?(?:什么是|解释|\b(?:what (?:is|are)|define|explain)\b)'
    r'|(?:是什么|是什么意思)[\s?？。.!！]*$', re.I,
)
PRACTICE_QUESTION = re.compile(
    r'题库|题[目干号]|(?:这|上|原)(?:道|一)?题|第\s*[0-9一二三四五六七八九十]+\s*题'
    r'|\b(?:exercise|question (?:bank|number)|this (?:problem|question))\b', re.I,
)
ULR_MEMORY_RECALL = re.compile(
    r'回忆|我(?:的)?(?:学习)?(?:偏好|习惯)|\bmy (?:learning |study )?(?:preferences|habits)\b', re.I,
)
PERSONAL_WRONG_QUESTIONS = re.compile(
    r'(?:我|最近|上次|之前).{0,12}(?:错题|(?:做|答)错的题)'
    r'|\b(?:my (?:recent )?wrong answers|questions i (?:got|answered) wrong)\b', re.I,
)


def ulr_tool_sort_key(tool):
    name = tool['function']['name']
    control_tool = name in {'find_learning_tools', CONTINUATION_NAME}
    return control_tool, ULR_READ_TOOL_PRIORITY.get(name, len(ULR_READ_TOOL_PRIORITY)), name


def micro_lesson_tools(allowed, message):
    """Narrow an authorized block turn to the action explicitly selected in the lesson."""
    if message.startswith(LESSON_EXPERIMENT_PREFIXES):
        return [t for t in allowed if t['function']['name'] in EXPERIMENT_BUILDERS], 'authoring'

    if message.startswith('【讲给小宇听】\n知识块：'):
        header, separator, _ = message.partition('\n\n【我的解释】\n')
    elif message.startswith('【Explain it to XiaoYu】\nBlock: '):
        header, separator, _ = message.partition('\n\n【My explanation】\n')
    else:
        return None
    if not separator:
        return None

    # A student's own example may mention exercises, tools or IDs. Only the card reference
    # above the explanation belongs to the handoff. The executor checks ownership again.
    reference = re.fullmatch(r'(?:实验 ID：|Experiment ID: )([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})',
                             header.splitlines()[-1])
    reader = next((t for t in allowed if t['function']['name'] == 'read_learning_experiment'), None)
    if not reference or not reader:
        return [], 'teach_back'
    parameters = {'type': 'object', 'additionalProperties': False, 'required': ['experiment_id'],
                  'properties': {'experiment_id': {'type': 'string', 'enum': [reference[1]]}}}
    return [{**reader, 'function': {**reader['function'], 'parameters': parameters}}], 'teach_back'


def grouped_tools(allowed, message, recent_messages=None, project=False, *, ulr=False,
                  memory_available=False, history_window_evicted=False, exact_history_reference=False,
                  reading_only=False):
    if (recent_messages and len(recent_messages) >= 2
            and recent_messages[-2]['role'] == 'user' and recent_messages[-1]['role'] == 'assistant'
            and short_reply(message) in SHORT_ACCEPTANCES):
        # This only selects tools to show. The model still receives the actual reply and its context.
        message = recent_messages[-2]['content']
    definitions = {t['function']['name']: t for t in allowed}
    groups = {key: {'title': title, 'description': description,
                   'tools': [definitions[name] for name in names if name in definitions]}
              for key, (title, description, names) in GROUPS.items()}
    groups = {key: group for key, group in groups.items() if group['tools']}
    if 'manage_learning_tasks' not in definitions:
        groups.pop('tasks', None)
    if reading_only:
        groups = {key: group for key, group in groups.items() if key in ('workbench', 'recall', 'resources')}
    can_build = EXPERIMENT_BUILDERS & definitions.keys()
    if not can_build:
        groups.pop('interactive', None)
        if 'authoring' in groups:
            groups['authoring'].update(title='会话计算工具与实验读取',
                description='读取已有实验，或注册和读取当前对话的会话计算工具。')
    if 'read_session_tool' in definitions:
        groups['session'] = {'title': '当前对话的计算工具', 'description': '调用本对话已经注册的计算工具，或读取源码和版本。',
            'tools': [definitions['read_session_tool'], *[tool for name, tool in definitions.items() if name.startswith('session_')]]}
    mcp_tools = [tool for name, tool in definitions.items() if name.startswith('mcp__')]
    if mcp_tools:
        groups['external_mcp'] = {
            'title': '已连接的外部工具 (MCP)',
            'description': '调用学生在设置中连接的外部 MCP 工具（如 Notion、Obsidian、GitHub、网盘、飞书、Zotero、Anki 等）。',
            'tools': mcp_tools,
        }
    if ulr:
        for group in groups.values():
            group['tools'].sort(key=ulr_tool_sort_key)
    course_read = ulr and COURSE_READ_REQUEST.search(message)
    concept_read = ulr and not project and CONCEPT_QUESTION.search(message) and not PRACTICE_QUESTION.search(message)
    # Ordinary ULR turns route from the current request. Short acceptances
    # already reuse the previous user request above.
    routing_history = None if ulr else recent_messages
    intent = classify_intent_keywords(message, routing_history, bot_type='planner')
    promote_visual = not NON_REQUIRED_DRAWING.search(message)
    if concept_read and intent == 'general':
        intent = 'qa'
    initial = {'resource': 'resources', 'learning_sessions': 'progress', 'analysis': 'progress',
               'planning': 'mastery', 'quiz': 'practice', 'error_review': 'practice',
               'qa': 'practice', 'grading': 'practice', 'coach': 'progress'}.get(intent, '')
    if any(word in message for word in ('薄弱', '掌握率', '掌握度', '难度分析', '稳定性')):
        initial = 'mastery'
    if course_read and initial in ('', 'practice', 'resources'):
        initial = 'resources'
    if any(word in message for word in ('诊断', '初始评估')):
        initial = 'practice'
    if any(word in message for word in ('公式推导', '解题步骤', '选项卡')) or (promote_visual and '函数图' in message):
        initial = 'presentation'
    exercise_request = EXERCISE_REQUEST.search(message)
    if 'authoring' in groups and not exercise_request and any(word in message for word in ('计算工具', '会话工具', '交互实验', '注册工具')):
        initial = 'authoring'
    if 'interactive' in groups and not exercise_request and '交互' in message and '题' in message:
        initial = 'interactive'
    if project and any(word in message for word in ('知识地图', '知识单元', '先修', '贝叶斯', '证据路径', '学习路径', '知识结构', '图谱', 'learning path', 'knowledge graph')):
        initial = 'knowledge'
    if (project and initial not in ('interactive', 'authoring', 'presentation', 'practice', 'knowledge', 'progress')
            and not (ulr and initial == 'resources')):
        initial = 'project'
    if any(word in message for word in ('学习目标', '阶段计划', '跟进', '暂停学习', '恢复学习', '学习安排')):
        initial = 'project'
    if project and initial not in ('interactive', 'authoring', 'presentation', 'knowledge') and any(word in message for word in ('任务', '原作答', '评价', '成果', '复盘', '补救', '复测', '提交')):
        initial = 'tasks'
    if can_build and not exercise_request and promote_visual and (VISUAL_DEMO_REQUEST.search(message)
            or ulr and any(word in message for word in ('排序卡', '配对卡'))):
        initial = 'interactive' if '题' in message else 'authoring'
    if 'external_mcp' in groups and not exercise_request and any(word in message.lower() for word in (
        'notion', 'obsidian', 'github', 'google drive', 'onedrive', 'dropbox', 'zotero', 'anki',
        '飞书', '钉钉', '语雀', 'flomo', 'readwise', '外部工具', 'mcp',
    )):
        initial = 'external_mcp'
    if 'recall' in groups and ((ulr and ULR_MEMORY_RECALL.search(message)) or any(word in message.lower() for word in (
        '上次学', '上次讲', '之前学', '之前讲', '接着学', '接着上次', '学习记忆', 'continue studying', 'last session',
        '上次聊', '之前聊', '上次说', '上次提到', '对话历史', 'earlier conversation', 'previous conversation',
        'past conversation', 'conversation history', 'what we discussed',
    ))):
        initial = 'recall'
    if 'read_web_article' in definitions and 'https://' in message:
        initial = 'resources'
    elif 'workbench' in groups and not project and initial not in ('interactive', 'authoring', 'recall', 'external_mcp'):
        initial = 'workbench'
    initial = initial if initial in groups else ''
    selected = list(groups[initial]['tools']) if initial else []
    if ulr and not project:
        shared_memory = memory_available and 'recall' in groups
        history_reader = history_window_evicted and 'read_learning_source' in definitions
        ordinary_qa = (intent == 'qa' and not PRACTICE_QUESTION.search(message)
                       or intent == 'error_review' and concept_read)
        personal_wrong_questions = (
            'recall' in groups and PERSONAL_WRONG_QUESTIONS.search(message)
            and (initial == 'recall' or initial == 'practice' and intent == 'error_review')
        )
        recent_concept = not initial and any(
            row.get('role') == 'user' and not PRACTICE_QUESTION.search(text := row.get('content', ''))
            and classify_intent_keywords(text, bot_type='planner') == 'qa'
            for row in recent_messages or ()
        )
        if ((not initial and (shared_memory or history_reader or recent_concept))
                or initial == 'practice' and ordinary_qa
                or initial == 'recall' and (shared_memory or exact_history_reference)
                or personal_wrong_questions):
            read_tools = ULR_CONVERSATION_READ_TOOLS
            if shared_memory:
                read_tools += ULR_CONVERSATION_RECALL_TOOLS
            elif personal_wrong_questions:
                read_tools += ('get_user_wrong_questions', 'read_learning_source')
            elif history_reader:
                read_tools += ('read_learning_source',)
            selected = [definitions[name] for name in read_tools if name in definitions]
    elif not ulr and intent == 'general' and initial in ('', 'project') and can_build and promote_visual:
        # Keep a first-round choice for open-ended goals within the eight-tool budget.
        builders = [tool for name, tool in definitions.items() if name in EXPERIMENT_BUILDERS]
        selected = [*selected[:7 - len(builders)], *builders]
    if groups:
        selected.append(discovery_tool(groups))
    return selected, groups, initial


def discovery_tool(groups):
    return {'type': 'function', 'function': {
        'name': 'find_learning_tools',
        'description': '需要的学习能力不在当前工具中时，选择一个分组。它会替换当前分组；其他已取得的结果继续可用。' +
                       '；'.join(f"{key}：{group['description']}" for key, group in groups.items()),
        'parameters': {'type': 'object', 'properties': {'group': {'type': 'string', 'enum': list(groups)}},
                       'required': ['group'], 'additionalProperties': False},
    }}
