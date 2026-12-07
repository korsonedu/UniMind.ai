import pytest

from knowledge_builder.scale import MAX_BLOCKS_HARD_CAP, derive_scale_budget


@pytest.mark.parametrize(('requirements', 'preset'), [
    ({}, 'compact'),
    ({'scope_inclusions': ['完整学科'], 'depth_preference': '进阶'}, 'compact'),
    ({'scope_inclusions': ['基础机制'], 'depth_preference': '概念与框架'}, 'compact'),
    ({'scope_inclusions': ['基础机制'], 'depth_preference': '标准'}, 'standard'),
    ({'scope_inclusions': ['基础机制'], 'depth_preference': '推导'}, 'standard'),
    ({'scope_inclusions': ['基础机制'], 'depth_preference': '进阶'}, 'standard'),
    ({'scope_inclusions': ['基础机制'], 'depth_preference': '进阶',
      'scale_budget': {'preset': 'compact'}}, 'compact'),
    ({'scale_budget': {'preset': 'standard'}}, 'compact'),
])
def test_scale_preset_uses_scope_and_depth(requirements, preset):
    assert derive_scale_budget(requirements)['preset'] == preset


def test_build_uses_server_block_budget():
    budget = derive_scale_budget({
        'scope_inclusions': ['基础机制'], 'depth_preference': '进阶',
        'scale_budget': {'preset': 'standard', 'max_blocks': 200, 'max_atoms': 2},
    })
    assert budget == {
        'preset': 'standard', 'min_top_level_modules': 4, 'max_top_level_modules': 8,
        'min_blocks': 20, 'max_blocks': 36,
    }
    assert budget['max_blocks'] < MAX_BLOCKS_HARD_CAP == 40
