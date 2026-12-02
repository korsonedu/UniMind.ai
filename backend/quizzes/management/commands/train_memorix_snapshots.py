"""Management command to train and publish Memorix-KT v3 institution snapshots."""
import json
from django.core.management.base import BaseCommand

from quizzes.memorix.snapshot_trainer import train_all_institutions


class Command(BaseCommand):
    help = "Train, holdout-validate, and atomically publish Memorix-KT v3 snapshots."

    def add_arguments(self, parser):
        parser.add_argument("--institution-id", type=int, default=None, help="Train only one institution ID")
        parser.add_argument("--min-students", type=int, default=20)
        parser.add_argument("--min-interactions", type=int, default=500)
        parser.add_argument("--dry-run", action="store_true", help="Evaluate holdout gate without saving snapshot")

    def handle(self, *args, **options):
        result = train_all_institutions(
            institution_id=options["institution_id"],
            min_students=options["min_students"],
            min_interactions=options["min_interactions"],
            dry_run=options["dry_run"],
        )
        self.stdout.write(json.dumps(result, indent=2, ensure_ascii=False))
