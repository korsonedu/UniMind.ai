"""The 431 preview command publishes complete lessons for every act."""

import io

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from ai_assistant.models import ConversationProject
from knowledge_builder.management.commands.seed_431_preview_lessons import PREVIEW_PROJECT
from knowledge_builder.micro_lesson_service import get_or_generate_micro_lesson
from knowledge_builder.models import AtomMicroLesson, BlockStepAtom, KnowledgeTreeBuild


@pytest.mark.django_db
def test_preview_431_seed_covers_each_act_and_is_repeatable(user):
    project = ConversationProject.objects.create(user=user, name=PREVIEW_PROJECT)
    build = KnowledgeTreeBuild.objects.create(
        project=project, created_by=user, subject='431货币银行学',
        status=KnowledgeTreeBuild.Status.COMPLETED,
        grounding_mode=KnowledgeTreeBuild.GroundingMode.CANONICAL_IMPORT,
    )
    block = build.blocks.create(code='B001c', short_title='货币产生职能', is_entry_block=True)
    module = build.modules.create(code='M01', title='货币与货币制度')
    acts = [
        ('解释货币为何产生', ('MBK-0002',)),
        ('界定货币及其一般等价物属性', ('MBK-0001', 'MBK-0003')),
        ('比较货币形态及流通基础', ('MBK-0004', 'MBK-0005')),
        ('按交易情境区分货币职能', ('MBK-0006', 'MBK-0007')),
    ]
    atoms = {}
    for step_index, (title, codes) in enumerate(acts, 1):
        step = block.steps.create(step_index=step_index, step_title=title)
        for position, code in enumerate(codes):
            atom = build.atoms.create(module=module, code=code, name=title, granularity_minutes=4)
            BlockStepAtom.objects.create(step=step, atom=atom, membership_type='core', position=position)
            atoms[code] = atom

    old = AtomMicroLesson.objects.create(atom=atoms['MBK-0002'], build=build, version=4, hook_summary='旧示例')
    untouched = build.atoms.create(module=module, code='MBK-0008', name='本块之外', granularity_minutes=4)

    call_command('seed_431_preview_lessons', '--build-id', str(build.pk))

    old.refresh_from_db()
    assert old.version == 5
    assert not AtomMicroLesson.objects.filter(atom=untouched).exists()
    for code, atom in atoms.items():
        lesson, citations = get_or_generate_micro_lesson(build, atom)
        assert lesson.status == AtomMicroLesson.Status.READY
        assert lesson.hook_summary and lesson.narration_script and lesson.pitfalls
        assert lesson.visuals[0]['payload']['rows']
        assert lesson.citations == citations == []
        assert all(term['term'] in lesson.narration_script for term in lesson.key_terms), code
        check = lesson.quick_check
        options = {option['key'] for option in check['options']}
        assert check['answer'] in options == set(check['option_feedback'])
        assert all(check['option_feedback'].values())

    assert 'n(n−1)/2' in old.narration_script
    assert 'n−1' in old.narration_script
    assert old.quick_check['answer'] == 'B'
    output = io.StringIO()
    call_command('seed_431_preview_lessons', '--build-id', str(build.pk), stdout=output)
    old.refresh_from_db()
    assert old.version == 5
    assert '7 ready micro-lessons, 0 changed' in output.getvalue()


@pytest.mark.django_db
def test_preview_431_seed_cannot_write_to_another_project(user):
    project = ConversationProject.objects.create(user=user, name='金融431·货银核心')
    build = KnowledgeTreeBuild.objects.create(
        project=project, created_by=user, status=KnowledgeTreeBuild.Status.COMPLETED,
        grounding_mode=KnowledgeTreeBuild.GroundingMode.CANONICAL_IMPORT,
    )

    with pytest.raises(CommandError, match='completed canonical build'):
        call_command('seed_431_preview_lessons', '--build-id', str(build.pk))
