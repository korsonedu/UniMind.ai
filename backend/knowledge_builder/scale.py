"""Construction scale presets shared by requirement intake and the build pipeline."""

import re


MAX_BLOCKS_HARD_CAP = 40
SCALE_PRESETS = {
    "compact": {
        "min_top_level_modules": 3, "max_top_level_modules": 6,
        "min_blocks": 10, "max_blocks": 24,
    },
    "standard": {
        "min_top_level_modules": 4, "max_top_level_modules": 8,
        "min_blocks": 20, "max_blocks": 36,
    },
}


def derive_scale_budget(requirements):
    """Resolve the scale from confirmed scope and depth using server-owned limits."""
    # Intake can suggest scope and depth before the learner answers. Preserve its compact preset.
    supplied = requirements.get("scale_budget")
    confirmed = supplied.get("preset") if isinstance(supplied, dict) else None
    scopes = requirements.get("scope_inclusions")
    specific = isinstance(scopes, list) and bool(scopes) and all(
        isinstance(item, str) and item.strip()
        and not re.search(r"完整学科|全科|全部|所有(章节|内容|模块)?|整体|不限|全范围", item)
        for item in scopes
    )
    depth = requirements.get("depth_preference")
    detailed = (
        isinstance(depth, str)
        and not re.search(r"精简|核心主干|概念与框架", depth)
        and re.search(r"标准|推导|计算|综合迁移|综合应用|进阶", depth)
    )
    preset = "standard" if confirmed != "compact" and specific and detailed else "compact"
    return {"preset": preset, **SCALE_PRESETS[preset]}
