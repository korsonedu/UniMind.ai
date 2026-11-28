"""Publish a curated mother tree through the regular graph persistence path."""

from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

from knowledge_builder.canonical_431 import load_431_directory
from knowledge_builder.canonical_ir import load_and_validate_canonical_ir
from knowledge_builder.exceptions import InvariantViolationError
from knowledge_builder.models import KnowledgeTreeBuild
from knowledge_builder.pipeline import _persist, create_build


class Command(BaseCommand):
    help = 'Import a canonical mother-tree IR JSON file or a 431 v3 source directory.'

    def add_arguments(self, parser):
        parser.add_argument('--input', required=True, help='IR JSON file, canonical_ir.json directory, or 431 v3 source directory.')
        parser.add_argument('--subject', help='Override the subject declared by the input.')
        audience = parser.add_mutually_exclusive_group(required=True)
        audience.add_argument('--public', action='store_true', help='Publish a globally visible tree.')
        audience.add_argument('--owner', help='Assign the private tree to this user by username.')
        parser.add_argument('--force', action='store_true', help='Publish another version of an existing canonical tree.')

    def handle(self, *args, **options):
        if options['public'] and options['owner']:
            raise CommandError('Choose either --public or --owner.')
        owner = None
        if not options['public']:
            user_model = get_user_model()
            try:
                owner = user_model._default_manager.get_by_natural_key(options['owner'])
            except user_model.DoesNotExist as exc:
                raise CommandError(f'User {options["owner"]!r} does not exist.') from exc

        path = Path(options['input'])
        try:
            if path.is_dir():
                json_path = path / 'canonical_ir.json'
                payload = json_path.read_bytes() if json_path.is_file() else load_431_directory(path)
            else:
                payload = path.read_bytes()
            result = load_and_validate_canonical_ir(payload)
        except (OSError, ValueError, KeyError, StopIteration, InvariantViolationError) as exc:
            raise CommandError(f'Cannot import {path}: {exc}') from exc

        if options['subject'] is not None:
            result.subject = options['subject']
        result.subject = result.subject.strip()

        with transaction.atomic():
            # A lock scoped to the import name also covers the initial version,
            # when no row exists to lock.
            if connection.vendor == 'postgresql':
                key = f'kb-canonical:{owner.pk if owner else "public"}:{result.subject}'
                with connection.cursor() as cursor:
                    cursor.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))', [key])
            previous = KnowledgeTreeBuild.objects.filter(
                subject=result.subject, created_by=owner, project__isnull=True,
                status=KnowledgeTreeBuild.Status.COMPLETED,
                grounding_mode=KnowledgeTreeBuild.GroundingMode.CANONICAL_IMPORT,
            ).defer('checkpoint').order_by('-created_at', '-pk').first()
            if previous and not options['force']:
                raise CommandError(f'A canonical tree already exists for {result.subject!r}. Use --force to publish another version.')
            try:
                build = create_build(
                    result.subject, created_by=owner, archetype_override=result.archetype,
                    grounding_mode=KnowledgeTreeBuild.GroundingMode.CANONICAL_IMPORT,
                    build_track=KnowledgeTreeBuild.BuildTrack.CANONICAL,
                )
                if previous:
                    build.parent_build = previous
                    build.version = previous.version + 1
                    build.save(update_fields=['parent_build', 'version'])
                _persist(build, result)
            except InvariantViolationError as exc:
                raise CommandError(str(exc)) from exc

        self.stdout.write(f'build.id={build.pk}')
