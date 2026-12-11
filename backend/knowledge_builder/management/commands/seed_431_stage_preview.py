"""Install the authored 431 stage preview as a private workspace project."""

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from ai_assistant.models import ConversationProject
from knowledge_builder.canonical_ir import IR_VERSION, load_and_validate_canonical_ir, validate_result_storage
from knowledge_builder.models import AtomMicroLesson, KnowledgeTreeBuild
from knowledge_builder.pipeline import _persist, create_build
from knowledge_builder.preview_431_stages import (
    PREVIEW_431_BLOCKS, PREVIEW_431_EDGES, PREVIEW_431_STAGES, PREVIEW_KEY, PREVIEW_PROJECT,
)
from knowledge_builder.stage_registry import CURRENT_STAGE_PROTOCOL, validate_and_normalize_stages


def _preview_graph():
    module = {'code': 'money', 'title': '货币银行学'}
    return load_and_validate_canonical_ir({
        'version': IR_VERSION,
        'subject': PREVIEW_PROJECT,
        'modules': [module],
        'atoms': [
            {'code': code, 'name': block['title'], 'module_code': module['code'], 'kind': '理论',
             'goal_statement': block['goal'], 'point_question': block['question']}
            for code, block in PREVIEW_431_BLOCKS.items()
        ],
        'blocks': [
            {'code': code, 'short_title': block['title'], 'core_question': block['question']}
            for code, block in PREVIEW_431_BLOCKS.items()
        ],
        'block_edges': PREVIEW_431_EDGES,
        'plans': {
            code: {
                'steps': [{'step_title': block['title'], 'core_atoms': [code]}],
                'narrative_summary': f'{block["title"]}。{block["summary"]}。',
            }
            for code, block in PREVIEW_431_BLOCKS.items()
        },
    })


class Command(BaseCommand):
    help = 'Create or refresh the private 431 Focus Mode stage preview for an existing user.'

    def add_arguments(self, parser):
        parser.add_argument('--owner', required=True, help='Username of the preview project owner.')

    @transaction.atomic
    def handle(self, *args, **options):
        users = get_user_model()._default_manager
        try:
            owner = users.select_for_update().get(**{users.model.USERNAME_FIELD: options['owner']})
        except users.model.DoesNotExist as exc:
            raise CommandError('The preview project owner does not exist.') from exc

        builds = KnowledgeTreeBuild.objects.filter(
            project__name=PREVIEW_PROJECT, project__user=owner, created_by=owner,
            requirements__stage_preview=PREVIEW_KEY,
        ).select_related('project').select_for_update(of=('self',))
        try:
            build = builds.get()
        except KnowledgeTreeBuild.DoesNotExist:
            if ConversationProject.objects.filter(user=owner, name=PREVIEW_PROJECT).exists():
                raise CommandError(f'A project named {PREVIEW_PROJECT!r} already exists without this preview.')
            graph = _preview_graph()
            validate_result_storage(graph)
            project = ConversationProject.objects.create(user=owner, name=PREVIEW_PROJECT)
            build = create_build(
                graph.subject, created_by=owner, project=project,
                requirements={'stage_preview': PREVIEW_KEY}, build_track=KnowledgeTreeBuild.BuildTrack.CANONICAL,
                grounding_mode=KnowledgeTreeBuild.GroundingMode.CANONICAL_IMPORT,
            )
            _persist(build, graph)

        atoms = {
            atom.code: atom for atom in build.atoms.filter(
                code__in=PREVIEW_431_STAGES, block_assignment__step__block__build=build,
            ).select_related('block_assignment__step__block').select_for_update(of=('self',)).order_by('pk')
        }
        for code, raw in PREVIEW_431_STAGES.items():
            script = validate_and_normalize_stages(raw)
            if script is None or len(script['stages']) != len(raw['stages']):
                raise CommandError(f'The authored stage script for {code} failed validation.')
            atom = atoms.get(code)
            if atom is None or atom.block_assignment.step.block.code != code:
                raise CommandError(f'The preview {code} no longer has its authored atom.')
            slot = {
                'build': build, 'atom': atom,
                'learner_level': AtomMicroLesson.LearnerLevel.NOVICE, 'style': 'intuition',
            }
            fields = {
                'difficulty_tier': AtomMicroLesson.DifficultyTier.L2,
                'status': AtomMicroLesson.Status.READY,
                'hook_summary': PREVIEW_431_BLOCKS[code]['takeaway'],
                'is_source_grounded': False,
                'grounded_source_ids': [],
                'citations': [],
                'error_message': '',
                'stage_script': {**script, 'protocol_version': CURRENT_STAGE_PROTOCOL},
                'needs_refresh': False,
                'stale_reason': '',
            }
            lesson = AtomMicroLesson.objects.filter(**slot).first()
            if lesson is None:
                AtomMicroLesson.objects.create(version=AtomMicroLesson.next_version(atom.pk), **slot, **fields)
            elif any(getattr(lesson, field) != value for field, value in fields.items()):
                for field, value in fields.items():
                    setattr(lesson, field, value)
                lesson.version = AtomMicroLesson.next_version(atom.pk)
                lesson.save(update_fields=[*fields, 'version', 'updated_at'])

        self.stdout.write(f'project.id={build.project_id} build.id={build.pk} B001b/B001c ready')
