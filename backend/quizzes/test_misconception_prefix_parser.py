import json
from hashlib import sha256
from unittest.mock import Mock

import pytest
from django.test import SimpleTestCase

from quizzes.models import MisconceptionCatalog
from quizzes.services.misconception_diagnosis import (
    CORE_SUBJECT_MISCONCEPTIONS,
    DIAGNOSIS_SYSTEM_INSTRUCTION,
    MisconceptionEntry,
    build_static_catalog_prefix,
    diagnose_single_error,
    normalize_diagnosis_answer,
    normalize_diagnosis_options,
)


@pytest.mark.parametrize('raw', [[0, -2, 2], {'A': 0, 'B': -2, 'C': 2}])
def test_zero_is_a_valid_numeric_option(raw):
    choices = normalize_diagnosis_options(raw)

    assert choices['A'] == '0'
    assert normalize_diagnosis_answer(0, choices) == 'A'


def test_prefix_uses_builtin_entries_when_database_access_is_unavailable():
    prefix = build_static_catalog_prefix('金融431')

    assert prefix.scope_key == '金融431'
    assert prefix.entries == tuple(sorted(
        (entry for entry in CORE_SUBJECT_MISCONCEPTIONS if entry.subject == '金融431'),
        key=lambda entry: entry.misconception_id,
    ))


class TestPrefixWithoutDatabase(SimpleTestCase):
    def test_django_unit_test_uses_builtin_entries(self):
        prefix = build_static_catalog_prefix('金融431')

        self.assertTrue(prefix.entries)
        self.assertEqual({entry.subject for entry in prefix.entries}, {'金融431'})


@pytest.mark.django_db
def test_prefix_loads_active_subject_rows_from_database_with_stable_bytes():
    MisconceptionCatalog.objects.all().delete()
    assert build_static_catalog_prefix('通用数学').entries
    MisconceptionCatalog.objects.bulk_create([
        MisconceptionCatalog(code='math_b', subject='高中数学', name='数学乙'),
        MisconceptionCatalog(code='finance', subject='金融431', name='金融', topic='现金流'),
        MisconceptionCatalog(code='general', subject='通用数学', name='通用数学'),
        MisconceptionCatalog(code='math_a', subject='高中数学', name='数学甲', topic='函数'),
        MisconceptionCatalog(code='inactive', subject='高中数学', name='已停用', is_active=False),
    ])

    math = build_static_catalog_prefix(' 高中数学 ')
    finance = build_static_catalog_prefix('金融431')
    physics = build_static_catalog_prefix('物理')
    full = build_static_catalog_prefix('未知科目')

    assert math == build_static_catalog_prefix('高中数学')
    assert math.catalog_text == '\n'.join([
        'Misconception catalog (scope: 高中数学, 3 entries):',
        '[1] 数学甲 (函数)',
        '[2] 数学乙',
        '[3] 通用数学',
    ])
    assert math.system_message == f'{math.catalog_text}\n\n{DIAGNOSIS_SYSTEM_INSTRUCTION}'
    assert math.catalog_sha256 == sha256(math.catalog_text.encode('utf-8')).hexdigest()
    assert math.prefix_sha256 == sha256(math.system_message.encode('utf-8')).hexdigest()
    assert [entry.misconception_id for entry in finance.entries] == ['finance']
    assert [entry.misconception_id for entry in physics.entries] == ['general']
    assert full.scope_key == 'all'
    assert [entry.misconception_id for entry in full.entries] == ['general', 'finance', 'math_a', 'math_b']
    assert build_static_catalog_prefix(None) == full

    MisconceptionCatalog.objects.all().update(is_active=False)
    assert not build_static_catalog_prefix().entries


@pytest.fixture
def math_prefix():
    return build_static_catalog_prefix('高中数学', catalog=[
        MisconceptionEntry('math_transform', '不等式变形出错', '高中数学', '不等式'),
        MisconceptionEntry('math_sign', '运算符号出错', '高中数学', '代数'),
        MisconceptionEntry('fractions', '分数相加时未通分', '通用数学', '分数'),
    ])


def test_objective_prompt_and_parser_keep_one_choice_and_valid_rank_order(math_prefix):
    payload = {
        'ranked_indices': [3, 3, 99, 1, True, '2', 2.0, 0, -1, 1],
        'catalog_match': True,
        'confidence': ' High ',
        'error_derivation': '1/3 + 1/4 被写成 2/7。',
        'error_operation': '分数相加时直接相加分母。',
        'alternative_hypothesis': '误读了加号。',
        'distinguishing_probe': '请问你会怎样计算 1/3 + 1/4？',
        'first_error_quote': '不应采用的推测引文',
        'reason_for_top1': '结果为 2/7。',
    }
    llm = Mock(return_value=f'```JSON\n{json.dumps(payload, ensure_ascii=False)}\n```')

    result = diagnose_single_error(
        subject='高中数学', topic='有理数', question='1/3 + 1/4 等于多少？',
        options={'a': '7/12', 'b': '2/7', 'c': '1/7', 'd': '1/12'},
        correct_answer='7/12', student_answer=' b ', prefix=math_prefix, llm_call=llm,
    )

    llm.assert_called_once()
    system_message, user_message = llm.call_args.args[0]
    assert system_message == {'role': 'system', 'content': math_prefix.system_message}
    assert user_message['role'] == 'user'
    assert all(part in user_message['content'] for part in (
        'Subject: 高中数学', 'Topic: 有理数', 'Question: 1/3 + 1/4 等于多少？',
        'A: 7/12\nB: 2/7\nC: 1/7\nD: 1/12', 'Correct option: A',
        "Student's selected wrong option: B", 'distinguishing_probe', 'suspected_choice',
    ))
    assert result['catalog_fingerprint'] == math_prefix.catalog_sha256
    assert result['ranked_codes'] == ['fractions', 'math_sign']
    assert result['misconception_code'] == 'fractions'
    assert result['misconception_name'] == '分数相加时未通分'
    assert result['subject'] == '通用数学'
    assert result['topic'] == '分数'
    assert result['catalog_match'] is True
    assert result['confidence'] == 'high'
    assert result['evidence_level'] == 'suspected_choice'
    assert result['first_error_quote'] == ''
    assert result['distinguishing_probe'] == payload['distinguishing_probe']
    assert result['reason_for_top1'] == payload['reason_for_top1']


@pytest.mark.parametrize(('match', 'ranks'), [(False, [1]), (True, [-1]), ('true', [1])])
def test_open_errors_keep_concrete_diagnosis_without_catalog_label(math_prefix, match, ranks):
    details = {
        'error_derivation': '将题干中的区间端点抄错。',
        'error_operation': '遗漏题干中规定的端点。',
        'alternative_hypothesis': '解题结束后把结果抄错。',
        'distinguishing_probe': '你最初抄下的端点值是多少？',
    }
    result = diagnose_single_error(
        question='区间是什么？', subject='高中数学', topic='区间', prefix=math_prefix,
        llm_call=lambda _: json.dumps(dict(details, catalog_match=match, ranked_indices=ranks)),
    )

    assert result['misconception_code'] == result['misconception_name'] == ''
    assert result['catalog_match'] is False
    assert result['subject'] == '高中数学'
    assert result['topic'] == '区间'
    assert {field: result[field] for field in details} == details


@pytest.mark.parametrize(('q_type', 'context', 'has_work'), [
    ('subjective', {}, True),
    ('objective', {'student_work': '不等式两边同除 −1 后方向不变。'}, True),
    ('objective', {'feedback': '核对符号。'}, False),
    ('objective', {'analysis': '除以 −1 后应反向。'}, False),
])
def test_worked_diagnosis_has_verified_evidence_and_checks_error_quote(math_prefix, q_type, context, has_work):
    answer = '不等式两边同除 −1 后方向不变。'
    llm = Mock(return_value=json.dumps({
        'first_error_quote': answer, 'confidence': 1, 'error_operation': '不等式两边同除负数时漏改方向。',
    }))
    result = diagnose_single_error(
        question='解不等式', student_answer=answer, q_type=q_type,
        prefix=math_prefix, llm_call=llm, **context,
    )

    user_message = llm.call_args.args[0][1]['content']
    assert f'Student work: {answer if has_work else ""}\n' in user_message
    assert 'first_error_quote' in user_message
    assert result['evidence_level'] == 'verified_work'
    assert result['first_error_quote'] == (answer if has_work else '')
    assert result['confidence'] == 'low'


def test_direct_diagnosis_parses_only_json_objects(math_prefix):
    with pytest.raises(ValueError, match='must be a JSON object'):
        diagnose_single_error(question='解不等式', prefix=math_prefix, llm_call=lambda _: '[]')
    with pytest.raises(json.JSONDecodeError):
        diagnose_single_error(question='解不等式', prefix=math_prefix, llm_call=lambda _: '说明：{}')


@pytest.mark.parametrize(('payload', 'required_field'), [
    ({}, 'error_operation'),
    ({'error_operation': '   '}, 'error_operation'),
    ({'error_operation': '把两种概念混为一谈。'}, 'distinguishing_probe'),
    ({'error_operation': '把两种概念混为一谈。', 'distinguishing_probe': '\n '}, 'distinguishing_probe'),
])
def test_direct_diagnosis_requires_concrete_error_and_choice_probe(math_prefix, payload, required_field):
    with pytest.raises(ValueError, match=required_field):
        diagnose_single_error(question='解不等式', prefix=math_prefix, llm_call=lambda _: json.dumps(payload))


@pytest.fixture
def choice_llm():
    return Mock(return_value=json.dumps({
        'error_operation': 'The student treats the two approaches as interchangeable.',
        'distinguishing_probe': 'How would you choose between the two approaches?',
    }))


def test_plain_objective_list_labels_use_position_without_removing_content(math_prefix, choice_llm):
    diagnose_single_error(
        question='Choose a method.', options=['Asset', 'Discounted', 'C. Other', 'A company'],
        correct_answer='Asset', student_answer='Discounted', prefix=math_prefix, llm_call=choice_llm,
    )

    user_message = choice_llm.call_args.args[0][1]['content']
    assert 'A: Asset\nB: Discounted\nC: Other\nD: A company' in user_message
    assert 'Correct option: A' in user_message
    assert "Student's selected wrong option: B" in user_message


@pytest.mark.parametrize(('answer', 'option_key'), [('D-company', 'C'), (' d ', 'D')])
def test_objective_answers_match_exact_option_text_before_label_prefix(math_prefix, answer, option_key, choice_llm):
    diagnose_single_error(
        question='What is true about risk?',
        options={'A': 'd', 'B': 'A portfolio diversifies risk', 'C': 'D-company', 'D': 'Every asset is risk-free'},
        correct_answer='A portfolio diversifies risk', student_answer=answer, prefix=math_prefix, llm_call=choice_llm,
    )

    user_message = choice_llm.call_args.args[0][1]['content']
    assert 'Correct option: B' in user_message
    assert f"Student's selected wrong option: {option_key}" in user_message


def test_default_diagnosis_calls_ai_engine_with_json_format(monkeypatch, math_prefix):
    payload = {
        'ranked_indices': [1], 'catalog_match': True,
        'error_operation': '去括号时漏乘负号。', 'distinguishing_probe': '展开括号后各项的符号是什么？',
    }
    engine_call = Mock(return_value={
        'choices': [{'message': {'content': json.dumps(payload)}}],
        'model': 'mock-model',
    })
    monkeypatch.setattr('ai_engine.service.AIEngine.call_ai', engine_call)

    result = diagnose_single_error(question='解不等式', prefix=math_prefix)

    engine_call.assert_called_once()
    assert engine_call.call_args.kwargs['operation'] == 'quizzes.misconception_diagnosis'
    assert engine_call.call_args.kwargs['max_tokens'] == 16384
    assert engine_call.call_args.kwargs['_response_format'] == {'type': 'json_object'}
    assert result['model_used'] == 'mock-model'
