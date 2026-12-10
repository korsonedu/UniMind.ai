from importlib import import_module

import pytest
from django.apps import apps
from django.db import connection


@pytest.fixture
def seeded_misconception_catalog(db):
    # Transactional tests can flush the rows installed by data migrations.
    migration = import_module('quizzes.migrations.0062_seed_core_misconception_catalog')
    migration.seed_core_misconception_catalog(apps, connection.schema_editor())
