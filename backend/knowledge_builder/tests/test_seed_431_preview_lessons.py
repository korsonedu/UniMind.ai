"""The 431 preview command publishes complete lessons for every act."""

import io

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from ai_assistant.models import ConversationProject
from knowledge_builder.management.commands.seed_431_preview_lessons import PREVIEW_PROJECT
from knowledge_builder.micro_lesson_service import get_or_generate_micro_lesson
from knowledge_builder.models import AtomMicroLesson, BlockStepAtom, KnowledgeTreeBuild
from knowledge_builder.stage_registry import CURRENT_STAGE_PROTOCOL


@pytest.mark.django_db
def test_preview_431_seed_covers_each_act_and_is_repeatable(user):
    project = ConversationProject.objects.create(user=user, name=PREVIEW_PROJECT)
    build = KnowledgeTreeBuild.objects.create(
        project=project, created_by=user, subject='431货币银行学',
        status=KnowledgeTreeBuild.Status.COMPLETED,
        grounding_mode=KnowledgeTreeBuild.GroundingMode.CANONICAL_IMPORT,
    )
    module = build.modules.create(code='M01', title='货币与货币制度')
    blocks = {
        'B001a': ('货币统计口径', [
            ('按流动性建立货币分层', ('MBK-0012',)),
            ('确定中国现金与存款归属', ('MBK-0013',)),
            ('比较货币指标并解释超额货币', ('MBK-0014', 'MBK-0142')),
        ]),
        'B001b': ('货币制度演变', [
            ('建立制度比较维度', ('MBK-0009',)),
            ('比较金属本位的比价与兑换安排', ('MBK-0010', 'MBK-0011')),
            ('识别数字货币的发行主体与法律属性', ('MBK-0015',)),
        ]),
        'B001c': ('货币产生职能', [
            ('解释货币为何产生', ('MBK-0002',)),
            ('界定货币及其一般等价物属性', ('MBK-0001', 'MBK-0003')),
            ('比较货币形态及流通基础', ('MBK-0004', 'MBK-0005')),
            ('按交易情境区分货币职能', ('MBK-0006', 'MBK-0007')),
        ]),
    }
    atoms = {}
    for block_code, (block_title, acts) in blocks.items():
        block = build.blocks.create(code=block_code, short_title=block_title, is_entry_block=block_code == 'B001c')
        for step_index, (title, codes) in enumerate(acts, 1):
            step = block.steps.create(step_index=step_index, step_title=title)
            for position, code in enumerate(codes):
                atom = build.atoms.create(module=module, code=code, name=title, granularity_minutes=4)
                BlockStepAtom.objects.create(step=step, atom=atom, membership_type='core', position=position)
                atoms[code] = atom

    old = AtomMicroLesson.objects.create(
        atom=atoms['MBK-0002'], build=build, style='intuition', version=4, hook_summary='旧示例',
    )
    other_style = AtomMicroLesson.objects.create(
        atom=atoms['MBK-0002'], build=build, version=3, hook_summary='另一种风格的旧微课',
    )
    old_gresham = AtomMicroLesson.objects.create(
        atom=atoms['MBK-0010'], build=build, style='intuition', version=2,
        visuals=[{'type': 'comparison_table', 'payload': {'columns': ['比较维度', '银币', '金币'], 'rows': [
            {'比较维度': '法定比价', '银币': '—', '金币': '—'},
        ]}}],
    )
    untouched = build.atoms.create(module=module, code='MBK-0008', name='预览块之外', granularity_minutes=4)

    call_command('seed_431_preview_lessons', '--build-id', str(build.pk))

    old.refresh_from_db()
    old_gresham.refresh_from_db()
    assert old.version == 5
    assert old_gresham.version == 3
    other_style.refresh_from_db()
    assert other_style.version == 3
    assert other_style.hook_summary == '另一种风格的旧微课'
    assert len(atoms) == AtomMicroLesson.objects.filter(build=build, style='intuition').count() == 15
    assert not AtomMicroLesson.objects.filter(atom=untouched).exists()
    for code, atom in atoms.items():
        lesson, citations = get_or_generate_micro_lesson(build, atom, style='intuition')
        assert lesson.status == AtomMicroLesson.Status.READY
        assert lesson.stage_script['protocol_version'] == CURRENT_STAGE_PROTOCOL
        assert lesson.stage_script['prefer_micro_lesson_view'] is True
        assert lesson.stage_script['stages'][0]['kind'] == 'diagram_anatomy'
        assert 0 < len(lesson.hook_summary) <= 50
        assert lesson.narration_script and lesson.pitfalls
        decision = lesson.scenario_decision
        assert 0 < len(decision['prompt']) <= 35
        assert 2 <= len(decision['options']) <= 3
        assert sum(option['is_optimal'] for option in decision['options']) == 1
        assert all(0 < len(option['label']) <= 20 and 0 < len(option['feedback']) <= 60
                   for option in decision['options'])
        table = lesson.visuals[0]['payload']
        assert table['rows']
        columns = table['columns']
        value_columns = columns[1:] if columns[0] == '比较维度' else columns
        for row in table['rows']:
            assert len(row['cells']) == len(value_columns)
            assert all(4 <= len(cell) <= 10 for cell in [row['dimension'], *row['cells']])
        assert lesson.citations == citations == []
        assert all(term['term'] in lesson.narration_script for term in lesson.key_terms), code
        check = lesson.quick_check
        options = {option['key'] for option in check['options']}
        assert check['answer'] in options == set(check['option_feedback'])
        assert all(check['option_feedback'].values())

    assert 'n(n−1)/2' in old.narration_script
    assert 'n−1' in old.narration_script
    assert old.quick_check['answer'] == 'B'
    optimal = next(option for option in old_gresham.scenario_decision['options'] if option['is_optimal'])
    assert '银币' in optimal['label']
    assert any('金币' in column for column in old_gresham.visuals[0]['payload']['columns'])
    output = io.StringIO()
    call_command('seed_431_preview_lessons', '--build-id', str(build.pk), stdout=output)
    old.refresh_from_db()
    old_gresham.refresh_from_db()
    assert old.version == 5
    assert old_gresham.version == 3
    assert AtomMicroLesson.objects.filter(build=build).count() == 16
    assert '15 ready micro-lessons, 0 changed' in output.getvalue()


@pytest.mark.django_db
def test_preview_431_seed_cannot_write_to_another_project(user):
    project = ConversationProject.objects.create(user=user, name='金融431·货银核心')
    build = KnowledgeTreeBuild.objects.create(
        project=project, created_by=user, status=KnowledgeTreeBuild.Status.COMPLETED,
        grounding_mode=KnowledgeTreeBuild.GroundingMode.CANONICAL_IMPORT,
    )

    with pytest.raises(CommandError, match='completed canonical build'):
        call_command('seed_431_preview_lessons', '--build-id', str(build.pk))
