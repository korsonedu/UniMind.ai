"""Install the authored lessons on the explicitly selected 431 preview build."""

from uuid import UUID

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from knowledge_builder.comparison_stage import comparison_anatomy_script
from knowledge_builder.models import AtomMicroLesson, KnowledgeTreeBuild, TreeAtomPoint
from knowledge_builder.preview_431_lessons import PREVIEW_431_LESSONS
from knowledge_builder.preview_431_money_system_and_supply import PREVIEW_431_SYSTEM_AND_SUPPLY_LESSONS


PREVIEW_PROJECT = '金融431·货银核心（示例预览）'
ENTRY_BLOCK = 'B001c'
LESSONS_BY_BLOCK = {ENTRY_BLOCK: PREVIEW_431_LESSONS, **PREVIEW_431_SYSTEM_AND_SUPPLY_LESSONS}


class Command(BaseCommand):
    help = 'Seed the three curated preview blocks in the existing 431 preview project.'

    def add_arguments(self, parser):
        parser.add_argument('--build-id', required=True, type=UUID, help='Exact canonical preview build UUID.')

    @transaction.atomic
    def handle(self, *args, **options):
        build = KnowledgeTreeBuild.objects.select_for_update().filter(
            pk=options['build_id'],
            project__name=PREVIEW_PROJECT,
            status=KnowledgeTreeBuild.Status.COMPLETED,
            grounding_mode=KnowledgeTreeBuild.GroundingMode.CANONICAL_IMPORT,
        ).first()
        if build is None:
            raise CommandError(f'The build must be a completed canonical build in {PREVIEW_PROJECT!r}.')

        if not build.blocks.filter(code=ENTRY_BLOCK, is_entry_block=True).exists():
            raise CommandError(f'The preview build must have {ENTRY_BLOCK} as an entry block.')
        atoms_by_block = {code: {} for code in LESSONS_BY_BLOCK}
        assignments = build.atoms.filter(
            block_assignment__step__block__build=build,
            block_assignment__step__block__code__in=LESSONS_BY_BLOCK,
        ).values_list('block_assignment__step__block__code', 'code', 'pk')
        for block_code, atom_code, atom_id in assignments:
            atoms_by_block[block_code][atom_code] = atom_id

        content_by_atom = {}
        for block_code, lessons in LESSONS_BY_BLOCK.items():
            atoms = atoms_by_block[block_code]
            if atoms.keys() != lessons.keys():
                raise CommandError(f'The preview build must contain the {len(lessons)} curated atoms in {block_code}.')
            content_by_atom.update({atoms[code]: content for code, content in lessons.items()})

        list(TreeAtomPoint.objects.select_for_update().filter(pk__in=content_by_atom).order_by('pk').values_list('pk', flat=True))
        slot = {'build_id': build.pk, 'learner_level': AtomMicroLesson.LearnerLevel.NOVICE, 'style': 'intuition'}
        existing = {
            lesson.atom_id: lesson
            for lesson in AtomMicroLesson.objects.filter(atom_id__in=content_by_atom, **slot)
        }
        changed = 0
        for atom_id, content in content_by_atom.items():
            stage_script = comparison_anatomy_script(content['visuals'][0]['payload'], content['hook_summary'])
            if stage_script is None:
                raise CommandError(f'The authored comparison stage for atom {atom_id} failed validation.')
            fields = {
                **content,
                'difficulty_tier': AtomMicroLesson.DifficultyTier.L2,
                'stage_script': stage_script,
                'needs_refresh': False,
                'stale_reason': '',
                'is_source_grounded': False,
                'grounded_source_ids': [],
                'citations': [],
                'status': AtomMicroLesson.Status.READY,
                'error_message': '',
            }
            lesson = existing.get(atom_id)
            if lesson is None:
                AtomMicroLesson.objects.create(
                    atom_id=atom_id, version=AtomMicroLesson.next_version(atom_id), **slot, **fields,
                )
            elif any(getattr(lesson, key) != value for key, value in fields.items()):
                for key, value in fields.items():
                    setattr(lesson, key, value)
                lesson.version = AtomMicroLesson.next_version(atom_id)
                lesson.save(update_fields=[*fields, 'version', 'updated_at'])
            else:
                continue
            changed += 1

        self.stdout.write(f'{", ".join(LESSONS_BY_BLOCK)}: {len(content_by_atom)} ready micro-lessons, {changed} changed.')
