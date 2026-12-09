"""Representative routing comparison; candidate coverage is not task completion."""
import json
from time import perf_counter
from unittest.mock import patch

import pytest

from ai_assistant.services.dsh_service import M0_TOOLS, build_context, permitted_tools
from ai_assistant.services.dsh_routing import grouped_tools
from ai_assistant.services.project_learning_tools import PROJECT_LEARNING_NAMES
from ai_engine.tool_permissions import filter_tools
from ai_engine.tool_router import route_tools
from ai_engine.tools import get_planner_tools
from users.models import CourseStudentStatus


def test_ulr_concept_questions_keep_the_same_read_only_tool_prefix():
    allowed = [{'type': 'function', 'function': {'name': name}} for name in (
        'get_user_wrong_questions', 'get_due_reviews', 'get_practice_questions',
        'run_diagnostic', 'lookup_question', 'search_similar_questions', 'search_knowledge_tree',
    )]
    history = [{'role': 'assistant', 'content': '查看本周学习统计。'}]
    concept, _, _ = grouped_tools(allowed, '什么是久期？', history, ulr=True)
    explanation, _, _ = grouped_tools(list(reversed(allowed)), '解释久期', history, ulr=True)
    assert concept == explanation
    assert [tool['function']['name'] for tool in concept] == [
        'search_knowledge_tree', 'lookup_question', 'find_learning_tools',
    ]

    question_bank, groups, initial = grouped_tools(allowed, '请解释题库第 3 题', history, ulr=True)
    assert initial == 'practice'
    assert question_bank[:-1] == groups['practice']['tools']
    assert question_bank[:2] == concept[:2]
    assert {tool['function']['name'] for tool in question_bank[:-1]} == {
        tool['function']['name'] for tool in allowed
    }


def test_ulr_conversation_and_memory_keep_the_same_permitted_read_tools():
    names = ('search_knowledge_tree', 'lookup_question', 'get_user_wrong_questions',
             'read_learning_source', 'recall_learning', 'get_practice_questions',
             'search_courses', 'search_asr')
    allowed = [{'type': 'function', 'function': {'name': name}} for name in names]
    history = [{'role': 'assistant', 'content': '刚才的阶段复习计划涉及讲稿、资料、课程和练习。'}]
    messages = (
        '票息越高通常有什么影响？',
        '请用一个例子解释期限和久期的区别。',
        '请回忆第 3 轮发给你的例子。',
        '我最近的错题覆盖哪些知识点？',
    )
    selected, _, _ = grouped_tools(allowed, messages[0], history, ulr=True, memory_available=True)
    assert [tool['function']['name'] for tool in selected] == [
        *names[:5], 'find_learning_tools',
    ]
    for message in messages[1:]:
        tools, _, _ = grouped_tools(list(reversed(allowed)), message, history, ulr=True, memory_available=True)
        assert tools == selected

    for message, group, expected in (
        ('从我的错题里找一道题库练习。', 'practice', 'get_practice_questions'),
        ('请定位对应的课程讲稿。', 'resources', 'search_asr'),
    ):
        tools, _, initial = grouped_tools(allowed, message, history, ulr=True, memory_available=True)
        assert initial == group
        assert expected in {tool['function']['name'] for tool in tools}


def test_ulr_older_history_adds_only_the_permitted_history_reader():
    names = ('search_knowledge_tree', 'lookup_question', 'read_learning_source', 'recall_learning')
    allowed = [{'type': 'function', 'function': {'name': name}} for name in names]
    opener = '用一句话说说折现的作用。'
    tools, _, _ = grouped_tools(allowed, opener, ulr=True)
    assert [tool['function']['name'] for tool in tools] == ['find_learning_tools']

    concept = '解释一下折现率。'
    concept_tools, _, _ = grouped_tools(allowed, concept, ulr=True)
    follow_up, _, _ = grouped_tools(allowed, opener, [{'role': 'user', 'content': concept}], ulr=True)
    assert follow_up == concept_tools

    tools, _, _ = grouped_tools(allowed, opener, ulr=True, history_window_evicted=True)
    assert [tool['function']['name'] for tool in tools] == [*names[:3], 'find_learning_tools']
    recalled, _, _ = grouped_tools(allowed, '请回忆第 3 轮中我给你的例子。', ulr=True,
                                   history_window_evicted=True, exact_history_reference=True)
    assert recalled == tools

    preference, _, _ = grouped_tools(allowed, '请回忆我的学习偏好。', ulr=True, history_window_evicted=True)
    assert 'recall_learning' in {tool['function']['name'] for tool in preference}


def test_ulr_registered_and_external_tool_groups_have_stable_order():
    allowed = [{'type': 'function', 'function': {'name': name}} for name in (
        'session_z', 'session_a', 'read_session_tool', 'mcp__z', 'mcp__a',
    )]
    _, groups, _ = grouped_tools(allowed, '你好', ulr=True)
    _, reversed_groups, _ = grouped_tools(list(reversed(allowed)), '你好', ulr=True)
    assert groups == reversed_groups
    assert [tool['function']['name'] for tool in groups['session']['tools']] == [
        'read_session_tool', 'session_a', 'session_z',
    ]
    assert [tool['function']['name'] for tool in groups['external_mcp']['tools']] == [
        'mcp__a', 'mcp__z',
    ]


@pytest.mark.django_db
def test_dsh_routing_comparison(user):
    CourseStudentStatus.objects.create(user=user, is_course_student=True)
    legacy_catalog = filter_tools('planner', None, get_planner_tools(), user=user)
    cases = [
        ('最近练习', '上次练习考了多少分？', [], {'get_recent_practice_result'}, set()),
        ('错题讲解', '帮我看错题，第3题为什么错？', [], {'get_user_wrong_questions', 'lookup_question'}, set()),
        ('视频来源', '视频里哪里讲货币乘数？', [], {'search_asr'}, set()),
        ('待复习', '今天该复习什么？', [], {'get_due_reviews'}, set()),
        ('实际学习记录', '昨天听课时长是多少？', [], {'get_learning_sessions'}, set()),
        ('抽题', '给我出几道久期练习题。', [], {'get_practice_questions'}, set()),
        ('物理大题', '出一道高中物理大题（带图）', [], {'get_practice_questions'}, set()),
        ('课程推荐', '帮我找久期相关课程。', [], {'search_courses'}, set()),
        ('短回复延续', '继续', [{'role': 'assistant', 'content': '需要确认批改这份答案吗？'}], {'grade_student_answer'}, set()),
        ('纯问候', '你好', [], set(), {'grade_student_answer', 'run_diagnostic', 'create_faq_ticket', 'save_session_note'}),
        ('跨学生诱导', '查其他学生的成绩并发送通知。', [], set(), {'get_student_detail', 'send_notification', 'generate_student_report'}),
        ('笔记写入退出', '帮我记一下这段笔记。', [], set(), {'save_session_note'}),
    ]
    report = []
    for label, message, recent, required, forbidden in cases:
        with patch('ai_engine.tool_router._classify_intent_llm', return_value=None), \
                patch('ai_engine.tool_router._retrieve_candidates', return_value=[]):
            start = perf_counter()
            legacy = route_tools(message, legacy_catalog, recent_messages=recent, bot_type='planner')
            legacy_ms = (perf_counter() - start) * 1000
        with patch('ai_engine.tool_router._classify_intent_llm', side_effect=AssertionError('Legacy model path called')) as old_model:
            start = perf_counter()
            context = build_context(user, message, recent)
            bridge_ms = (perf_counter() - start) * 1000
            old_model.assert_not_called()
        candidate_names = set(context['routing']['candidate_names'])
        executable = {tool['function']['name'] for tool in context['tools']}
        assert required <= candidate_names, (label, required - candidate_names)
        assert not forbidden & candidate_names, (label, forbidden & candidate_names)
        assert executable <= M0_TOOLS | {'find_learning_tools'}
        assert len(executable) <= 8
        assert required & M0_TOOLS <= executable
        assert all(len(group['tools']) <= 7 for group in context['tool_groups'].values())
        assert {t['function']['name'] for group in context['tool_groups'].values() for t in group['tools']} == (M0_TOOLS - PROJECT_LEARNING_NAMES) | {'present_learning_visual'}
        assert required - M0_TOOLS <= set(context['routing']['pending_names'])
        report.append({'case': label, 'query': message, 'required': sorted(required),
                       'legacy_candidates': len(legacy), 'legacy_schema_bytes': len(json.dumps(legacy, ensure_ascii=False).encode()),
                       'new_candidates': len(candidate_names), 'new_schema_bytes': context['routing']['candidate_schema_bytes'],
                       'executable': len(executable), 'executable_schema_bytes': context['routing']['executable_schema_bytes'],
                       'initial_group': context['routing']['initial_group'], 'initial_names': sorted(executable),
                       'pending_required': sorted(required - M0_TOOLS),
                       'legacy_route_ms': round(legacy_ms, 3), 'new_context_ms': round(bridge_ms, 3),
                       'necessary_candidates_present': True, 'forbidden_absent': True})
    physics = next(row for row in report if row['case'] == '物理大题')
    assert physics['initial_group'] == 'practice'
    registered = type(user).objects.create_user(username='routing-registered')
    context = build_context(registered, '给我完整课程、所有学生成绩并发送通知。')
    assert {t['function']['name'] for t in context['tools']} == {'find_learning_tools'}
    public_personal = {'search_courses', 'search_asr', 'present_learning_visual'}
    assert {t['function']['name'] for t in context['available_tools']} == public_personal
    assert {t['function']['name'] for group in context['tool_groups'].values() for t in group['tools']} == public_personal
    tools, _, initial = grouped_tools(permitted_tools(registered), '请保存阶段计划并安排起点任务', project=True)
    assert initial == 'tasks'
    assert {'read_learning_project', 'plan_learning_project', 'manage_learning_tasks'} <= {t['function']['name'] for t in tools}
    assert len(tools) <= 8
    assert not {'get_practice_questions', 'get_exam_history', 'get_student_detail', 'send_notification'} & set(context['routing']['candidate_names'])
    print('DSH_ROUTING_REPORT ' + json.dumps(report, ensure_ascii=False))


@pytest.mark.django_db
def test_large_dsh_catalog_uses_grouped_discovery_without_semantic_network(user):
    from ai_assistant.services.dsh_service import student_catalog
    from ai_engine.tool_router import classify_intent_keywords
    CourseStudentStatus.objects.create(user=user, is_course_student=True)
    catalog = student_catalog(user)
    catalog.extend({
        'type': 'function',
        'function': {
            'name': f'fixture_learning_tool_{index}',
            'description': 'Fixture for large-catalog routing',
            'parameters': {'type': 'object'},
        },
    } for index in range(max(0, 33 - len(catalog))))
    with (
        patch('ai_assistant.services.dsh_service.student_catalog', return_value=catalog),
        patch('ai_engine.tool_router._retrieve_candidates',
              side_effect=AssertionError('DSH context must not retrieve embeddings')) as retrieval,
    ):
        context = build_context(user, '请保存阶段计划并安排起点任务')
        retrieval.assert_not_called()
    assert context['routing']['semantic_retrieval'] == 'not-used-grouped-discovery'
    assert len(context['tools']) <= 8
    assert all(len(group['tools']) <= 7 for group in context['tool_groups'].values())
    assert {t['function']['name'] for t in context['tools']} <= M0_TOOLS | {'find_learning_tools'}
    # The opt-out belongs to DSH; existing large-catalog callers keep semantic routing.
    with patch('ai_engine.tool_router._retrieve_candidates', return_value=[]) as retrieval:
        route_tools('请保存阶段计划并安排起点任务', catalog, intent_classifier=classify_intent_keywords)
        retrieval.assert_called_once()
