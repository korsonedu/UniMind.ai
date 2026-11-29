import os
import subprocess
import sys
from pathlib import Path

from django.conf import settings
from django.db import connection
from django.db.migrations.executor import MigrationExecutor


LEGACY = ('knowledge_builder', '0007_atommicrolesson_treesourcedocument_sourcealignment')
UNIFIED = ('knowledge_builder', '0010_cascade_deleted_source_chunks')
PRE_L1_WORKBENCH = ('ai_assistant', '0057_merge_workbench_and_rsi')


def test_l1_migration_preserves_sources_alignments_and_cached_citations(tmp_path):
    env = {**os.environ, 'DB_ENGINE': 'django.db.backends.sqlite3', 'DB_NAME': str(tmp_path / 'legacy.sqlite3')}
    subprocess.run(
        [sys.executable, '-m', 'knowledge_builder.tests.test_l1_source_migration'],
        cwd=Path(__file__).resolve().parents[2], env=env, check=True,
    )


def exercise_l1_source_migration():
    historical = MigrationExecutor(connection).migrate([LEGACY, PRE_L1_WORKBENCH]).apps

    def rows(app_label, name):
        return historical.get_model(app_label, name).objects

    owner = rows(*settings.AUTH_USER_MODEL.split('.')).create(username='legacy-owner')
    builds = rows('knowledge_builder', 'KnowledgeTreeBuild')
    build = builds.create(subject='货币与信用', created_by_id=owner.pk)
    block = rows('knowledge_builder', 'LearningBlock').create(build_id=build.pk, code='B1')
    module = rows('knowledge_builder', 'TreeModule').create(build_id=build.pk, code='M1')
    atom = rows('knowledge_builder', 'TreeAtomPoint').create(
        build_id=build.pk, module_id=module.pk, code='A1', granularity_minutes=4,
    )
    docs = rows('knowledge_builder', 'TreeSourceDocument')
    docs.create(build_id=build.pk, title='附录', source_kind='text')
    child = dict(node_id='s2', parent_id='s1', title='信用工具', locator='1.2',
                 summary='信用工具摘要', char_count=8, url='https://example.com/section', children=[])
    root = dict(node_id='s1', parent_id=None, title='货币与信用', locator='第一章',
                summary='货币和信用', char_count=5, url='', children=[child])
    source = docs.create(
        build_id=build.pk, created_by_id=owner.pk, title='教材', source_kind='markdown',
        file_key='handbook.md', is_primary=True, parse_status='ready', toc_tree=[root],
        raw_sections={'s1': '货币和信用', 's2': '票据是常见的信用工具。'},
    )
    public_build = builds.create(subject='公开树')
    docs.create(build_id=public_build.pk, title='公共语料', source_kind='text')
    docs.create(build_id=public_build.pk, title='编辑上传的公共语料', source_kind='text', created_by_id=owner.pk)
    alignment_rows = rows('knowledge_builder', 'SourceAlignment')
    alignment = alignment_rows.create(
        source_document_id=source.pk, block_id=block.pk, atom_id=atom.pk, source_node_id='s2',
        is_verified=True, locator='1.2', excerpt_quote='票据是常见的信用工具。',
    )
    block_alignment = alignment_rows.create(source_document_id=source.pk, block_id=block.pk, source_node_id='s1')
    lesson = rows('knowledge_builder', 'AtomMicroLesson').create(
        build_id=build.pk, atom_id=atom.pk, grounded_source_ids=[alignment.pk],
        citations=[{'alignment_id': alignment.pk, 'source_id': source.pk}],
    )

    historical = MigrationExecutor(connection).migrate([UNIFIED]).apps
    migrated_build = rows('knowledge_builder', 'KnowledgeTreeBuild').get(pk=build.pk)
    migrated_source = migrated_build.primary_source
    assert set(migrated_build.sources.values_list('title', flat=True)) == {'教材', '附录'}
    assert migrated_source.source_type == 'text'
    assert migrated_source.owner_scope == 'standalone_build'
    assert migrated_source.user_id == owner.pk
    assert migrated_source.created_at == source.created_at
    assert migrated_source.metadata['filename'] == 'handbook.md'
    assert migrated_source.toc_tree == [root]
    platform = rows('ai_assistant', 'ProjectSource').get(title='公共语料')
    assert (platform.owner_scope, platform.user_id, platform.project_id) == ('platform_corpus', None, None)
    public_source = rows('ai_assistant', 'ProjectSource').get(title='编辑上传的公共语料')
    assert (public_source.owner_scope, public_source.user_id) == ('platform_corpus', owner.pk)

    migrated_align = rows('knowledge_builder', 'SourceAlignment').get(pk=alignment.pk)
    assert migrated_align.build_id == build.pk
    assert migrated_align.project_source_id == migrated_source.pk
    assert migrated_align.source_chunk.section_node_id == 's2'
    assert migrated_align.source_chunk.heading_path == '货币与信用 > 信用工具'
    assert migrated_align.source_chunk.content == migrated_align.excerpt_quote
    assert migrated_align.is_verified
    assert rows('knowledge_builder', 'SourceAlignment').get(pk=block_alignment.pk).source_chunk.section_node_id == 's1'
    migrated_lesson = rows('knowledge_builder', 'AtomMicroLesson').get(pk=lesson.pk)
    assert migrated_lesson.grounded_source_ids == [alignment.pk]
    assert migrated_lesson.citations == [{
        'alignment_id': alignment.pk, 'source_id': str(migrated_source.pk),
        'project_source_id': str(migrated_source.pk), 'source_chunk_id': migrated_align.source_chunk_id,
        'heading_path': '货币与信用 > 信用工具',
    }]


if __name__ == '__main__':
    import django

    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'school_system.settings')
    django.setup()
    exercise_l1_source_migration()
