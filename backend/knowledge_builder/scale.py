"""Construction scale presets shared by requirement intake and the build pipeline."""

import re


SCALE_PRESETS = {
    "compact": {
        "min_top_level_modules": 4, "max_top_level_modules": 6,
        "min_leaf_modules": 8, "max_leaf_modules": 14,
        "min_atoms": 25, "max_atoms": 45,
        "min_blocks": 6, "max_blocks": 10,
    },
    "standard": {
        "min_top_level_modules": 4, "max_top_level_modules": 8,
        "min_leaf_modules": 12, "max_leaf_modules": 18,
        "min_atoms": 45, "max_atoms": 65,
        "min_blocks": 6, "max_blocks": 14,
    },
}


def derive_scale_budget(requirements):
    """Resolve a preset and take numeric limits from the server-owned table."""
    supplied = requirements.get("scale_budget")
    preset = supplied.get("preset") if isinstance(supplied, dict) else None
    if preset not in ("compact", "standard"):
        depth = requirements.get("depth_preference")
        scopes = requirements.get("scope_inclusions")
        specific = isinstance(scopes, list) and bool(scopes) and all(
            isinstance(item, str) and item.strip()
            and not re.search(r"完整学科|全科|全部|所有(章节|内容|模块)?|整体|不限|全范围", item)
            for item in scopes
        )
        detailed = (
            isinstance(depth, str)
            and not re.search(r"精简|核心主干|概念与框架", depth)
            and re.search(r"标准|逐步推导|计算|综合迁移|综合应用|进阶", depth)
        )
        preset = "standard" if specific and detailed else "compact"
    return {
        "preset": preset, **SCALE_PRESETS[preset],
        "min_atoms_per_leaf": 2, "max_atoms_per_leaf": 4,
    }
