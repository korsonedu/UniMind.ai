"""L3 policy for tool exposure on lightweight reading turns."""
import re

from ai_engine.observability import log_ai_operation


READ_TOOLS = frozenset({
    'lookup_question', 'search_knowledge_tree', 'search_courses', 'search_articles',
    'search_asr', 'read_web_article', 'read_learning_source', 'recall_learning',
    'search_workbench_sources', 'read_workbench_source_chunks',
})
# Only commands in the student's current message can open these capabilities.
REQUEST_PREFIX = (
    r'(?:(?:那就|然后|顺便|再|请(?:你)?|可以|能(?:不能|否)?|帮我|给我|为我|麻烦(?:你)?|我想|我要'
    r'|(?:please|can you|could you)\b)\s*)*'
)
PLAN_REQUEST = re.compile(
    REQUEST_PREFIX + r'(?:(?:系统(?:地)?学(?:习|一下)|(?:建(?:立|个)?|创建|新建|开(?:个|启))\s*(?:一个)?(?:学习)?项目)'
    r'|(?:制[定订]|拟定|做|规划|安排|生成)\s*(?:一[份个套]|长期|系统(?:性)?|我的|详细的|新的|[\d一二三四五六七八九十]+[天周月年]的?)*\s*(?:学习|复习)?(?:计划|路线)'
    r'|(?:make|create|build|draft|design|write)\s+(?:me\s+)?(?:a\s+)?(?:study|learning|revision)\s+(?:plan|project)'
    r'|help me (?:study|learn) systematically)', re.I,
)
KNOWLEDGE_REQUEST = re.compile(
    REQUEST_PREFIX + r'(?:(?:建|建立|构建|创建|生成|绘制|整理)\s*(?:一[个份张])?\s*(?:知识)?(?:母树|知识树|图谱|地图)'
    r'|(?:build|create|generate|draw)\s+(?:a\s+)?knowledge (?:map|tree|graph))', re.I,
)
PRACTICE_REQUEST = re.compile(
    REQUEST_PREFIX + r'(?:(?:出|来|做|刷|准备|生成|找|挑|推荐|给(?:我)?)\s*'
    r'(?:[\d一二两三四五六七八九十几多]+\s*(?:道|个|套|组)\s*(?:关于[^，,。！？]{1,36}的)?)?'
    r'(?:练习题|习题|题目|测验|小测|练习|题(?=吧|考考我|练习|[，,。！？?\s]|$))'
    r'|(?:quiz|test) me\b'
    r'|(?:give|generate|write|find|create|make|prepare)\s+(?:me\s+)?(?:a|some|\d+|one|two|three|a few|several)\s+'
    r'(?:(?:practice|quiz)\s+)?(?:questions?|exercises?|quiz(?:zes)?)\b)', re.I,
)


def quick_qa_tools(message):
    # Quoted excerpts and code blocks are reference material, not authorization.
    unquoted = re.sub(r'```.*?(?:```|\Z)|“[^”]*”|「[^」]*」', '', message, flags=re.S)
    clauses = [clause.strip() for line in unquoted.splitlines() if not line.lstrip().startswith('>')
               for clause in re.split(r'[。！？!?;；，,]+', line)]
    scopes = {
        label for label, pattern in (
            ('plan', PLAN_REQUEST), ('knowledge', KNOWLEDGE_REQUEST), ('practice', PRACTICE_REQUEST),
        ) if any(pattern.match(clause) for clause in clauses)
    }
    allowed = set(READ_TOOLS)
    if scopes:
        allowed.add('read_learning_project')
    if 'plan' in scopes:
        allowed.update({'plan_learning_project', 'find_learning_resources'})
    if 'knowledge' in scopes:
        allowed.add('manage_learning_knowledge')
    if 'practice' in scopes:
        allowed.update({'get_practice_questions', 'search_similar_questions', 'manage_learning_tasks'})
    log_ai_operation('assistant.chat.quick_qa_policy', True, 0, metadata={
        'policy_version': '1', 'reason': ','.join(sorted(scopes)) or 'reading_question',
    })
    return allowed
