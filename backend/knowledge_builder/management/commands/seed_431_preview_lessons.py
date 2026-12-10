"""Install the authored lessons on the explicitly selected 431 preview build."""

from uuid import UUID

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from knowledge_builder.models import AtomMicroLesson, KnowledgeTreeBuild
from knowledge_builder.preview_431_lessons import PREVIEW_431_LESSONS


PREVIEW_PROJECT = '金融431·货银核心（示例预览）'
ENTRY_BLOCK = 'B001c'


class Command(BaseCommand):
    help = 'Seed the B001c micro-lessons in the existing 431 preview project.'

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

        atoms = {
            atom.code: atom
            for atom in build.atoms.filter(
                block_assignment__step__block__build=build,
                block_assignment__step__block__code=ENTRY_BLOCK,
                block_assignment__step__block__is_entry_block=True,
            )
        }
        if atoms.keys() != PREVIEW_431_LESSONS.keys():
            raise CommandError(f'The preview build must contain the seven curated atoms in entry block {ENTRY_BLOCK}.')

        existing = {
            lesson.atom_id: lesson
            for lesson in AtomMicroLesson.objects.select_for_update().filter(atom__in=atoms.values())
        }
        changed = 0
        for code, content in PREVIEW_431_LESSONS.items():
            atom = atoms[code]
            fields = {
                **content,
                'build_id': build.pk,
                'difficulty_tier': AtomMicroLesson.DifficultyTier.L2,
                'style': 'intuition',
                'is_source_grounded': False,
                'grounded_source_ids': [],
                'citations': [],
                'status': AtomMicroLesson.Status.READY,
                'error_message': '',
            }
            lesson = existing.get(atom.pk)
            if lesson is None:
                AtomMicroLesson.objects.create(atom=atom, **fields)
            elif any(getattr(lesson, key) != value for key, value in fields.items()):
                for key, value in fields.items():
                    setattr(lesson, key, value)
                lesson.version += 1
                lesson.save(update_fields=[*fields, 'version', 'updated_at'])
            else:
                continue
            changed += 1

        self.stdout.write(f'{ENTRY_BLOCK}: {len(atoms)} ready micro-lessons, {changed} changed.')
