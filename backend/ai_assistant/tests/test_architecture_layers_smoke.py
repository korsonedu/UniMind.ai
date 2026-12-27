"""Guardrail tests for the four-layer service package layout and legacy module-identity aliases."""
import ast
import importlib
from pathlib import Path
from unittest.mock import patch


# legacy_name -> (subpackage, canonical_module_name)
MIGRATED_MODULES = {
    # L1 facts (12)
    'learning_task_evidence': ('facts', 'learning_task_evidence'),
    'diagnostic_revisions': ('facts', 'diagnostic_revisions'),
    'course_context': ('facts', 'course_context'),
    'external_audio_asr': ('facts', 'external_audio_asr'),
    'external_video_context': ('facts', 'external_video_context'),
    'learning_practice_memory': ('facts', 'learning_practice_memory'),
    'learning_diagnostics': ('facts', 'learning_diagnostics'),
    'teaching_sidecar': ('facts', 'teaching_sidecar'),
    'learning_tasks': ('facts', 'learning_tasks'),
    'learning_library': ('facts', 'learning_library'),
    'learning_recall': ('facts', 'learning_recall'),
    'chat_images': ('facts', 'chat_images'),
    # L2 state (20)
    'bayesian_evidence': ('state.bep', 'bayesian_evidence'),
    'bayesian_evaluation': ('state.bep', 'bayesian_evaluation'),
    'prism_kernel': ('state.prism', 'prism_kernel'),
    'prism_memory': ('state.prism', 'prism_memory'),
    'prism_mapping': ('state.prism', 'prism_mapping'),
    'prism_outcomes': ('state.prism', 'prism_outcomes'),
    'prism_feedback': ('state.prism', 'prism_feedback'),
    'prism_replay': ('state.prism', 'prism_replay'),
    'prism_migration': ('state.prism', 'prism_migration'),
    'ulr_memory': ('state.sdtm', 'ulr_memory'),
    'ulr_profile': ('state.sdtm', 'ulr_profile'),
    'fact_evidence': ('state.sdtm', 'fact_evidence'),
    'task_memory_store': ('state.sdtm', 'task_memory_store'),
    'task_memory_projection': ('state.sdtm', 'task_memory_projection'),
    'revision_memory': ('state.sdtm', 'revision_memory'),
    'memory_core': ('state.sdtm', 'memory_core'),
    'knowledge_build_path': ('state.knowledge', 'knowledge_build_path'),
    'learning_knowledge': ('state.knowledge', 'learning_knowledge'),
    'learning_continuity': ('state.knowledge', 'learning_continuity'),
    'teaching_shadow': ('state.rsi', 'teaching_shadow'),
    # L3 decision (7)
    'ulr_teaching': ('decision', 'ulr_teaching'),
    'prism_gate': ('decision', 'prism_gate'),
    'prism_execution': ('decision', 'prism_execution'),
    'learning_guidance': ('decision', 'learning_guidance'),
    'method_adoption': ('decision', 'method_adoption'),
    'public_methods': ('decision', 'public_methods'),
    'project_learning': ('decision', 'project_learning'),
    # L4 views (7)
    'ulr_artifacts': ('views', 'ulr_artifacts'),
    'guidance_messages': ('views', 'guidance_messages'),
    'language': ('views', 'language'),
    'title_generator': ('views', 'title_generator'),
    'dsh_cards': ('views', 'cards'),
    'dsh_stream': ('views', 'stream'),
    'planner_visuals': ('views', 'planner_visuals'),
    # ULR runtime spine (22)
    'ulr_config': ('runtime', 'ulr_config'),
    'ulr_outbox': ('runtime', 'ulr_outbox'),
    'ulr_structured': ('runtime', 'ulr_structured'),
    'ulr_grading': ('runtime', 'ulr_grading'),
    'ulr_history': ('runtime', 'ulr_history'),
    'ulr_capabilities': ('runtime', 'ulr_capabilities'),
    'ulr_tool_program': ('runtime', 'ulr_tool_program'),
    'ulr_runtime': ('runtime', 'ulr_runtime'),
    'learning_memory_oauth': ('runtime', 'learning_memory_oauth'),
    'project_learning_tools': ('runtime', 'project_learning_tools'),
    'learning_resources': ('runtime', 'learning_resources'),
    'grading_engine': ('runtime', 'grading_engine'),
    'session_tools': ('runtime', 'session_tools'),
    'dsh_scope': ('runtime', 'scope'),
    'dsh_tasks': ('runtime', 'fixed_tasks'),
    'dsh_actions': ('runtime', 'diagnostics_actions'),
    'dsh_generation': ('runtime', 'generation_gateway'),
    'dsh_routing': ('runtime', 'tool_routing'),
    'dsh_service': ('runtime', 'bridge'),
    'dsh_xiaoyu': ('runtime', 'xiaoyu_turn'),
    'chat_dispatch': ('runtime', 'chat_dispatch'),
    'exam_generator_tool_executor': ('runtime', 'exam_generator_tool_executor'),
}


def test_canonical_and_legacy_imports_share_identical_module_object():
    assert len(MIGRATED_MODULES) == 68
    for legacy_name, (subpkg, canon_name) in MIGRATED_MODULES.items():
        canonical = importlib.import_module(f'ai_assistant.services.{subpkg}.{canon_name}')
        legacy = importlib.import_module(f'ai_assistant.services.{legacy_name}')
        assert legacy is canonical, f'{legacy_name}: legacy alias must point to canonical module object'
        expected_suffix = Path('services', *subpkg.split('.'), f'{canon_name}.py')
        assert Path(legacy.__file__).as_posix().endswith(expected_suffix.as_posix())


def test_patch_on_legacy_alias_targets_canonical_module():
    from ai_assistant.services.runtime import bridge as canonical_bridge, ulr_config as canonical_config
    from ai_assistant.services.views import cards as canonical_cards
    with patch('ai_assistant.services.ulr_config.ulr_enabled', return_value=True):
        assert canonical_config.ulr_enabled() is True
    with patch('ai_assistant.services.dsh_cards.build_tool_card', return_value={'ok': True}):
        assert canonical_cards.build_tool_card('x', {}) == {'ok': True}
    with patch('ai_assistant.services.dsh_service.permitted_tools', return_value=[]):
        assert canonical_bridge.permitted_tools(None, None) == []


def test_teaching_sidecar_hashes_real_canonical_source_bytes():
    from ai_assistant.services.facts import teaching_sidecar
    from ai_assistant.services.decision import project_learning
    from ai_assistant.services.runtime import bridge, fixed_tasks
    from ai_assistant.services.state.prism import prism_kernel

    for rel, mod in (
        ('ai_assistant/services/prism_kernel.py', prism_kernel),
        ('ai_assistant/services/teaching_sidecar.py', teaching_sidecar),
        ('ai_assistant/services/project_learning.py', project_learning),
        ('ai_assistant/services/dsh_tasks.py', fixed_tasks),
        ('ai_assistant/services/dsh_service.py', bridge),
    ):
        real_bytes = Path(mod.__file__).read_bytes()
        assert teaching_sidecar._source_bytes(rel) == real_bytes
        assert not real_bytes.startswith(b'"""Compatibility alias')
        assert len(real_bytes) > 500


def test_project_learning_split_enforces_one_way_decision_to_state_dependency():
    from ai_assistant.services.decision import project_learning
    from ai_assistant.services.state import project_state

    from ai_assistant.services.facts import learning_library, learning_receipts

    assert project_learning.message_receipts is project_state.message_receipts is learning_receipts.message_receipts
    assert learning_library.unconfirmed_progress_ids is learning_receipts.unconfirmed_progress_ids
    state_source = Path(project_state.__file__).read_text(encoding='utf-8')
    assert 'decision.project_learning' not in state_source
    assert 'services.project_learning' not in state_source
    for attr in (
        'LearningConflict', 'learning_data', 'activity_snapshot',
        'project_context', 'model_project_context', 'turn_project_context',
        'model_learning_data', 'compact_learning', 'current_project',
    ):
        assert getattr(project_learning, attr) is getattr(project_state, attr)


def test_learning_recall_split_enforces_one_way_view_to_fact_dependency():
    from ai_assistant.services.facts import learning_recall, source_reader
    from ai_assistant.services.views import recall_projection

    fact_source = Path(source_reader.__file__).read_text(encoding='utf-8')
    assert 'services.views' not in fact_source
    assert learning_recall.read_learning_source is source_reader.read_learning_source
    assert learning_recall.record_recall_sources is source_reader.record_recall_sources
    assert learning_recall.recall is recall_projection.recall
    assert learning_recall.RECALL_TOOL is recall_projection.RECALL_TOOL
    assert learning_recall.SOURCE_TOOL is source_reader.SOURCE_TOOL


def test_step_formatting_lives_in_views_layer():
    from ai_assistant.services import tool_executor
    from ai_assistant.services.views import step_formatting

    assert tool_executor.generate_step_label is step_formatting.generate_step_label
    assert tool_executor.extract_step_actions is step_formatting.extract_step_actions
    assert tool_executor.summarize_tool_result is step_formatting.summarize_tool_result


FROZEN_FLAT_LEGACY_AND_WORKER_FILES = frozenset({
    '__init__',
    # Browser-worker subprocess & static-asset bundle (pending worker root migration)
    'learning_experiments',
    'learning_experiment_preview',
    'learning_experiment_review',
    'learning_worker',
    'session_tool_worker',
    # Sample fixture
    'function_sample',
    # Legacy / dual-track modules frozen for sunset (no new flat services allowed)
    'chat_service',
    'dsh_runtime',
    'experience_applicator',
    'experience_extractor',
    'experience_router',
    'memory_analyzer',
    'memory_service',
    'memory_system',
    'mutar_variants',
    'practice',
    'prompt_adapter',
    'tenant_memory',
    'tool_executor',
    'trajectory_recorder',
})


def test_service_modules_do_not_import_each_other_in_both_directions():
    """Include local imports and resolve the old flat aliases before comparing edges."""
    root = Path(__file__).resolve().parents[1] / 'services'
    prefix = 'ai_assistant.services.'
    aliases = {prefix + old: f'{prefix}{package}.{name}'
               for old, (package, name) in MIGRATED_MODULES.items()}
    files = {prefix + '.'.join(path.relative_to(root).with_suffix('').parts): path
             for path in root.rglob('*.py') if path.stem != '__init__'}
    edges = set()
    for module, path in files.items():
        if module in aliases:
            continue
        for node in ast.walk(ast.parse(path.read_bytes(), filename=str(path))):
            if isinstance(node, ast.ImportFrom):
                base = importlib.util.resolve_name('.' * node.level + (node.module or ''), module.rpartition('.')[0])
                targets = [base] if base in files else [f'{base}.{item.name}' for item in node.names]
            elif isinstance(node, ast.Import):
                targets = [item.name for item in node.names]
            else:
                continue
            for target in targets:
                target = aliases.get(target, target)
                if target in files and target != module:
                    edges.add((module, target))
    assert not sorted((a, b) for a, b in edges if a < b and (b, a) in edges)


def test_upward_service_imports_do_not_grow():
    from collections import Counter

    root = Path(__file__).resolve().parents[1] / 'services'
    layers = ['facts', 'state', 'decision', 'views']
    limits = Counter({('facts', 'state'): 24, ('facts', 'decision'): 4,
                      ('state', 'decision'): 9, ('decision', 'views'): 3})
    actual = Counter()
    for index, layer in enumerate(layers):
        for path in (root / layer).rglob('*.py'):
            for node in ast.walk(ast.parse(path.read_bytes())):
                if not isinstance(node, ast.ImportFrom) or not (node.module or '').startswith('ai_assistant.services.'):
                    continue
                target = node.module.split('.')[2]
                if path.name == 'learning_recall.py' and node.module == 'ai_assistant.services.views.recall_projection':
                    continue  # Compatibility facade, covered separately.
                if target in layers[index + 1:]:
                    actual[layer, target] += 1
    assert not (actual - limits)


def test_service_rules_do_not_import_http_views():
    services = Path(__file__).resolve().parents[1] / 'services'
    for path in services.rglob('*.py'):
        source = path.read_text(encoding='utf-8')
        for view in ('ai_assistant.views', 'ai_assistant.views_projects', 'knowledge_builder.views'):
            assert f'from {view} import' not in source, path


def test_no_unregistered_flat_service_modules():
    """Enforce PR Redline #1: new services must live in facts/state/decision/views/runtime."""
    services_dir = Path(__file__).resolve().parents[1] / 'services'
    flat_names = {p.stem for p in services_dir.glob('*.py')}
    allowed = set(MIGRATED_MODULES) | FROZEN_FLAT_LEGACY_AND_WORKER_FILES
    unexpected = sorted(flat_names - allowed)
    assert not unexpected, (
        f'New flat modules found in ai_assistant/services/: {unexpected}. '
        'Place new services under facts/, state/, decision/, views/, or runtime/.'
    )


