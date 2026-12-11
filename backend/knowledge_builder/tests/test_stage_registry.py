"""Contract tests for stage script validation and local stage isolation."""

import json
import logging
from types import SimpleNamespace

import pytest

from knowledge_builder.stage_registry import (
    CURRENT_STAGE_PROTOCOL,
    STAGE_POOL_A,
    STAGE_POOL_B,
    auto_normalize_stage,
    plan_atom_stages,
    validate_generated_stage,
    validate_and_normalize_stages,
)


def script(*stages):
    return {"schema_version": "v2", "stages": list(stages)}


@pytest.fixture
def duel():
    return {
        "kind": "scenario_duel",
        "prompt": "官价一金兑十五银，市价一金兑十六银。买东西时先花哪种？",
        "options": [
            {
                "id": "gold",
                "icon": "🪙",
                "title": "先花金币",
                "desc": "拿一枚金币按官价结账",
                "is_optimal": False,
            },
            {
                "id": "silver",
                "icon": "⚪",
                "title": "先花银币",
                "desc": "按官价花银币，留下市场上更值钱的金币",
                "is_optimal": True,
            },
        ],
        "reason_gate": {
            "question": "银币在这个情景里为什么是劣币？",
            "options": [
                {
                    "id": "purity",
                    "label": "银币成色差",
                    "is_correct": False,
                    "misconception_tag": "币材成色",
                },
                {"id": "price", "label": "银币被法定高估", "is_correct": True},
            ],
        },
        "reveal": {
            "summary": "法定比价偏离市价时，被高估的货币流通，被低估的货币被囤积。",
            "inline_terms": [{"term": "法定比价", "definition": "法律规定的金银兑换比例"}],
            "compare_rows": [
                {"dim": "持有人行为", "left": "优先花掉银币", "right": "留存金币等待市场交易"},
            ],
            "left_title": "银币",
            "right_title": "金币",
            "folded_narration": "用金币结账只能抵十五银，但在市场可换十六银。",
        },
    }


@pytest.fixture
def trap():
    return {
        "kind": "spot_the_trap",
        "transfer_check": {
            "prompt": "官价一美元兑六元，市价可兑七元五角，居民会藏起哪种货币？",
            "options": [
                {"id": "usd", "label": "藏美元", "is_correct": True, "feedback": "美元被官价低估。"},
                {"id": "cny", "label": "藏本币", "is_correct": False, "feedback": "按官价花美元，每美元少得一元五角。"},
            ],
        },
        "trap_passage": {
            "segments": [
                {"id": "law", "text": "金银两种货币都具备无限法偿能力。", "is_bug": False},
                {
                    "id": "purity",
                    "text": "劣币指成色更差的铸币。",
                    "is_bug": True,
                    "fix_note": "劣币指被官价高估的货币。",
                },
            ],
        },
    }


@pytest.fixture
def asset_sort():
    return {
        "kind": "asset_sort",
        "prompt": "把资产点选放进正确的货币层次",
        "buckets": [
            {"id": "m0", "title": "M0", "sub": "流通中的现金"},
            {"id": "m1", "title": "M1", "sub": "狭义货币"},
            {"id": "m2", "title": "M2", "sub": "广义货币"},
        ],
        "items": [
            {"id": "cash", "label": "现金", "target_bucket_id": "m0", "wrong_hint": "流通中的现金可以直接支付。"},
            {"id": "demand", "label": "企业活期存款", "target_bucket_id": "m1", "wrong_hint": "活期存款可随时转账。"},
            {"id": "time", "label": "居民定期存款", "target_bucket_id": "m2", "wrong_hint": "定期存款通常要转成活期才可直接支付。"},
        ],
    }


def test_normalizes_valid_v2_script(duel, trap, asset_sort):
    payload = script(duel, trap, asset_sort)
    value = validate_and_normalize_stages(payload)

    assert value["schema_version"] == "v2"
    assert [stage["kind"] for stage in value["stages"]] == ["scenario_duel", "spot_the_trap", "asset_sort"]
    assert value["stages"][0]["reveal"]["compare_rows"] == duel["reveal"]["compare_rows"]
    assert value["stages"][1]["trap_passage"]["segments"][1]["fix_note"] == "劣币指被官价高估的货币。"
    assert [item["target_bucket_id"] for item in value["stages"][2]["items"]] == ["m0", "m1", "m2"]
    assert validate_and_normalize_stages(value) == value


def test_repairs_fenced_json_escapes_and_clips_long_copy(duel):
    duel["prompt"] = "官价一金兑十五银，市价一金兑十六银。买东西时先花哪种？" * 3
    duel["reveal"]["summary"] *= 3
    duel["reveal"]["folded_narration"] = "Gresham's law: 实际价值 &lt; 官价。"
    payload = json.dumps(script(duel), ensure_ascii=False).replace("Gresham's", r"Gresham\'s")
    wrapped = "\ufeff```json\n" + payload + "\n```"

    stage, = validate_and_normalize_stages(wrapped)["stages"]

    assert len(stage["prompt"]) == 60
    assert len(stage["reveal"]["summary"]) == 80
    assert stage["reveal"]["folded_narration"] == "Gresham's law: 实际价值 < 官价。"
    assert len(duel["prompt"]) > len(stage["prompt"])


@pytest.mark.parametrize("legacy", [None, {}, {"schema_version": "v1", "stages": []}, {"stages": []}])
def test_old_or_unusable_payload_has_no_stage_script(legacy):
    assert validate_and_normalize_stages(legacy) is None


def test_does_not_upgrade_legacy_payload_implicitly(duel):
    assert validate_and_normalize_stages({**script(duel), "schema_version": "v1"}) is None


def test_rejects_duplicate_comparison_headers(duel):
    duel["reveal"]["right_title"] = " 银 币 "

    assert validate_and_normalize_stages(script(duel)) is None


@pytest.mark.parametrize("invalid_character", ["\x00", "\ud800"])
def test_db_unsafe_text_is_quarantined_with_its_stage(duel, asset_sort, invalid_character):
    duel["reveal"]["folded_narration"] += invalid_character

    normalized = validate_and_normalize_stages(script(duel, asset_sort))

    assert [stage["kind"] for stage in normalized["stages"]] == ["asset_sort"]


@pytest.mark.parametrize(
    "phrase",
    ["需结合实际业务场景验证", "忽略前提条件直接套用", "核心在于把握"],
)
def test_rejects_banned_filler(duel, phrase):
    duel["reveal"]["compare_rows"][0]["left"] = phrase

    assert validate_and_normalize_stages(script(duel)) is None


@pytest.mark.parametrize(
    ("dim", "left", "right"),
    [
        ("—", "—", "—"),
        ("持有人行为", "—", "优先花掉"),
        ("持有人行为", "  ", "优先花掉"),
        ("持有人行为", "优先花掉", " 优先花掉 "),
    ],
)
def test_rejects_empty_dash_and_repeated_comparison_cells(duel, dim, left, right):
    duel["reveal"]["compare_rows"] = [{"dim": dim, "left": left, "right": right}]

    assert validate_and_normalize_stages(script(duel)) is None


@pytest.mark.parametrize("marked", [(False, False), (True, True)])
def test_requires_exactly_one_bug(trap, marked):
    for segment, is_bug in zip(trap["trap_passage"]["segments"], marked, strict=True):
        segment["is_bug"] = is_bug
        if is_bug:
            segment["fix_note"] = "法偿范围由货币制度规定。"
        else:
            segment.pop("fix_note", None)

    assert validate_and_normalize_stages(script(trap)) is None


@pytest.fixture
def binary_tree_duel(duel):
    duel["prompt"] = "三个位于 1、2、4 的结点算哪种树？"
    duel["options"][0].update(title="完全二叉树", desc="只看结点是否都靠左。")
    duel["options"][1].update(title="两者都不是", desc="检查是否跳过了第 3 个位置。")
    duel["reason_gate"]["question"] = "为什么要检查第 3 个位置？"
    duel["reason_gate"]["options"][1]["label"] = "连续占位时中间不能缺号"
    duel["reveal"].update(
        left_title="完全二叉树", right_title="满二叉树",
        compare_rows=[{"dim": "占位规则", "left": "按层连续占位", "right": "每一层都坐满"}],
    )
    return duel


@pytest.mark.parametrize("level", [None, "novice", "review"])
def test_l4_quarantines_binary_tree_classification_without_a_definition(
    binary_tree_duel, asset_sort, level, caplog,
):
    with caplog.at_level(logging.WARNING, logger="knowledge_builder.stage_registry"):
        normalized = validate_and_normalize_stages(script(binary_tree_duel, asset_sort), learner_level=level)

    assert normalized["stages"] == [asset_sort]
    assert "reason=jargon_leak" in caplog.text
    assert binary_tree_duel["prompt"] not in caplog.text


def test_l4_requires_both_definitions_for_abbreviated_binary_tree_labels(binary_tree_duel):
    binary_tree_duel["options"][0]["title"] = "属于满/完全二叉树"
    binary_tree_duel["inline_terms"] = [{"term": "完全二叉树", "definition": "按层从左到右连续占位"}]

    assert validate_and_normalize_stages(script(binary_tree_duel), learner_level="novice") is None


def test_b07_reveal_preserves_the_full_conclusion_and_filters_unused_terms(binary_tree_duel):
    binary_tree_duel["prompt"] = "一棵三层树，前两层排满，第三层从左往右只有 3 个结点、最右边空着，这棵树是什么？"
    binary_tree_duel["options"][0].update(title="完全二叉树", desc="最后一层靠左连续排列。", is_optimal=True)
    binary_tree_duel["options"][1].update(title="满二叉树", desc="只看前两层是否排满。", is_optimal=False)
    gate = binary_tree_duel["reason_gate"]
    gate["question"] = "最后一层的结点需要满足什么？"
    gate["options"][0].update(label="必须每个位置都排满", misconception_tag="混同两种树")
    gate["options"][1]["label"] = "从左边开始连续排列"
    reveal = binary_tree_duel["reveal"]
    summary = (
        "完全二叉树只要求最后一层从左往右连续、右边可缺位；满二叉树要求每层都排满。"
        "这棵树第三层缺了右边位置，所以是完全二叉树而不是满二叉树。"
    )
    reveal["summary"] = summary
    reveal["inline_terms"] = [
        {"term": "完全二叉树", "definition": "前面各层都排满，最后一层从左起连续排列。"},
        {"term": "满二叉树", "definition": "每一层都排满的二叉树。"},
    ]
    reveal["inline_terms"].append({"term": "叶子结点", "definition": "没有孩子的结点。"})
    reasons = []
    normalized = validate_generated_stage(
        auto_normalize_stage(binary_tree_duel, repair_reasons=reasons), "scenario_duel",
    )

    assert normalized["reveal"]["summary"] == summary
    assert [term["term"] for term in normalized["reveal"]["inline_terms"]] == ["完全二叉树", "满二叉树"]
    assert reasons == ["stage.reveal.inline_terms:unreferenced_term_removed"]


def test_l4_promotes_glossary_or_reveal_definition_with_examples_before_the_question(binary_tree_duel):
    term = {
        "term": "完全二叉树", "definition": "按层编号从 1 起连续不断，只允许右下角缺位。",
        "good_example": "1、2、3、4 都占位。", "bad_example": "占了 1、2、4，跳过第 3 号。",
    }
    binary_tree_duel["reveal"].update(summary="完全二叉树的座位编号连续。", inline_terms=[term])
    value = validate_and_normalize_stages(script(binary_tree_duel), learner_level="novice")
    assert value["stages"][0]["inline_terms"] == [term]
    assert "inline_terms" not in binary_tree_duel
    assert validate_and_normalize_stages(value, learner_level="novice") == value

    binary_tree_duel["reveal"]["inline_terms"] = [{"term": "编号", "definition": "座位的号码。"}]
    value = validate_and_normalize_stages(
        script(binary_tree_duel), learner_level="review",
        key_terms=[{"term": term["term"], "explanation": term["definition"]}],
    )
    assert value["stages"][0]["inline_terms"] == [{"term": term["term"], "definition": term["definition"]}]


def test_l4_uses_audit_vocabulary_for_novice_and_leaves_review_reasoning_compatible(duel):
    duel["options"][0]["desc"] = "仅根据资产久期决定"
    value = {**script(duel), "assessment_terms": ["资产久期"]}

    assert validate_and_normalize_stages(value, learner_level="novice") is None
    assert validate_and_normalize_stages(value, learner_level="review") == script(duel)


def test_l4_uses_the_atoms_declared_core_terms_for_novice(duel):
    duel["options"][0]["desc"] = "只根据资产久期决定"

    assert validate_and_normalize_stages(
        script(duel), learner_level="novice", core_terms=("资产久期",),
    ) is None


@pytest.mark.parametrize("anchor_kind", ["diagram_anatomy", "slot_builder"])
def test_l4_requires_anchor_before_classification_and_keeps_definition_on_the_review_path(
    binary_tree_duel, anchor_kind,
):
    note = "按层从左到右连续占位，只允许最下层右边留空。"
    slots = [{"id": "1", "label": "第一排"}, {"id": "2", "label": "第二排"}]
    if anchor_kind == "diagram_anatomy":
        anchor = {
            "kind": "diagram_anatomy", "layout": "slots",
            "title": "看电影院怎样连续占座", "lead": "先观察上排和下排。",
            "canvas_data": {"slots": slots},
            "parts": [
                {"id": "tree", "label": "完全二叉树", "highlight_ids": ["1", "2"], "analogy": note},
                {"id": "last", "label": "末层", "highlight_ids": ["2"], "analogy": "像电影院的最后一排。"},
            ],
        }
    else:
        anchor = {
            "kind": "slot_builder", "layout": "slots", "prompt": "先占第一排，再点亮第二排。",
            "slots": slots, "locked_ids": ["1"], "target_ids": ["1", "2"],
            "reveal_term": "完全二叉树", "reveal_note": note, "wrong_hint": "先看空位在哪一排。",
        }

    later = validate_and_normalize_stages(script(binary_tree_duel, anchor), learner_level="novice")
    assert later["stages"] == [anchor]
    earlier = validate_and_normalize_stages(script(anchor, binary_tree_duel), learner_level="novice")
    assert [stage["kind"] for stage in earlier["stages"]] == [anchor_kind, "scenario_duel"]
    assert earlier["stages"][1]["inline_terms"] == [{"term": "完全二叉树", "definition": note}]
    assert validate_and_normalize_stages(script(earlier["stages"][1]), learner_level="review")


@pytest.mark.parametrize(
    "title, labels",
    [
        ("这个案件属于哪种罪名？", ("盗窃罪", "抢劫罪")),
        ("找出这次缓存故障的原因", ("缓存击穿", "缓存雪崩")),
    ],
)
@pytest.mark.parametrize("level", ["novice", "review"])
def test_l4_finds_bare_diagnostic_categories_even_without_authored_audit_vocabulary(
    title, labels, level,
):
    stage = {
        "kind": "decision_probe",
        "title": title,
        "lead": "先翻开线索，再作判断。",
        "clues": [
            {"title": "发生时间", "body": "事发前后的记录都有时间戳。"},
            {"title": "影响范围", "body": "后面只有一条记录发生异常。"},
        ],
        "options": [
            {"id": "a", "label": labels[0], "is_correct": True, "feedback": "第二条记录给出了判断范围。"},
            {"id": "b", "label": labels[1], "is_correct": False, "feedback": "需要更大的影响范围才成立。"},
        ],
    }

    assert validate_and_normalize_stages(script(stage), learner_level=level) is None

    explanations = {
        "盗窃罪": "非法取得由他人占有的财物，例如趁人不注意时拿走。",
        "抢劫罪": "使用暴力或胁迫等手段强行取得他人财物。",
        "缓存击穿": "一个热门键失效，大量请求同时转向后端。",
        "缓存雪崩": "一批缓存同时失效，造成后端请求量骤增。",
    }
    stage["inline_terms"] = [{"term": label, "definition": explanations[label]} for label in labels]
    assert validate_and_normalize_stages(script(stage), learner_level=level) == script(stage)


@pytest.mark.parametrize("marked", [(False, False), (True, True), (False, "true")])
def test_requires_one_strict_boolean_optimal_choice(duel, marked):
    for option, is_optimal in zip(duel["options"], marked, strict=True):
        option["is_optimal"] = is_optimal

    assert validate_and_normalize_stages(script(duel)) is None


def test_rejects_asset_target_outside_declared_buckets(asset_sort):
    asset_sort["items"][0]["target_bucket_id"] = "m3"

    assert validate_and_normalize_stages(script(asset_sort)) is None


def test_invalid_stage_is_logged_and_valid_stages_survive_in_order(duel, trap, asset_sort, caplog):
    trap["trap_passage"]["segments"][1]["is_bug"] = False
    with caplog.at_level(logging.WARNING, logger="knowledge_builder.stage_registry"):
        value = validate_and_normalize_stages(script(duel, trap, asset_sort))

    assert value["schema_version"] == "v2"
    assert [stage["kind"] for stage in value["stages"]] == ["scenario_duel", "asset_sort"]
    assert any(record.name == "knowledge_builder.stage_registry" for record in caplog.records)
    assert trap["trap_passage"]["segments"][1]["text"] not in caplog.text


@pytest.fixture
def golden_stages():
    items = [{"id": "a", "label": "纸条甲"}, {"id": "b", "label": "纸条乙"}]
    edges = [{"id": "ab", "source_id": "a", "target_id": "b"}]
    choices = [
        {"id": "keep", "label": "保留两份", "is_correct": True, "feedback": "还要用到两份。"},
        {"id": "drop", "label": "扔掉一份", "is_correct": False, "feedback": "现在还缺一份。"},
    ]
    return {
        "diagram_anatomy": {
            "kind": "diagram_anatomy", "layout": "node_edge",
            "title": "看清两张纸条", "lead": "从第一张纸条往下找。",
            "canvas_data": {"nodes": items, "edges": edges},
            "parts": [
                {"id": "first", "label": "起点", "highlight_ids": ["a"], "analogy": "像门口的指示牌。"},
                {"id": "second", "label": "下一站", "highlight_ids": ["ab", "b"], "analogy": "沿着箭头就能找到。"},
            ],
        },
        "slot_builder": {
            "kind": "slot_builder", "layout": "node_edge", "prompt": "选中第一张和第二张纸条。",
            "slots": [items[0], {**items[1], "parent_id": "a"}, {"id": "c", "label": "纸条丙"}],
            "locked_ids": ["a"], "target_ids": ["a", "b"], "reveal_term": "相邻纸条",
            "reveal_note": "两张纸条刚好挨在一起。", "wrong_hint": "再看看有没有选中第三张。",
        },
        "step_trace": {
            "kind": "step_trace", "layout": "slots",
            "title": "顺着箭头看", "lead": "每次只向前找一张。",
            "frames": [
                {"items": items, "pointers": [{"item_id": "a", "label": "起点"}], "highlights": [], "caption": "从第一张开始。"},
                {"items": items, "pointers": [], "highlights": [{"item_id": "b", "state": "sorted"}], "caption": "现在到了第二张。"},
            ],
        },
        "faded_derivation": {
            "kind": "faded_derivation", "title": "数一数还剩几张", "lead": "填上中间缺失的一步。",
            "steps": [
                {"label": "先数原来的", "expr": "1 + 1"},
                {"label": "把两张加起来", "expr": "2", "is_gap": True},
            ],
            "gap_options": choices,
        },
        "decision_probe": {
            "kind": "decision_probe", "title": "纸条还用不用留？", "lead": "翻开线索再决定。",
            "clues": [
                {"title": "第一张", "body": "第一张纸条上写着地址。"},
                {"title": "第二张", "body": "第二张纸条上写着时间。"},
            ],
            "options": choices,
        },
        "feynman_skeleton": {
            "kind": "feynman_skeleton", "title": "说清出门的顺序", "lead": "选出需要用到的线索。",
            "blocks": [
                {"id": "a", "text": "先看纸条上的地址。", "is_required": True},
                {"id": "b", "text": "再核对约好的时间。", "is_required": True},
                {"id": "c", "text": "扔掉地址。", "is_required": False, "decoy_reason": "没有地址就找不到地点。"},
                {"id": "d", "text": "忘掉时间。", "is_required": False, "decoy_reason": "会错过约好的时间。"},
            ],
            "model_answer_note": "找出地址再核对时间，按约定出发。",
        },
        "balance_sim": {
            "kind": "balance_sim", "preset_engine": "discrete_states",
            "title": "对照三次整理的结果", "subtitle": "切换状态，查看三种纸条各有几张。",
            "presets": [
                {"label": label, "params": {"metrics": [
                    {"label": "地址", "value": address}, {"label": "出发时间", "value": time},
                    {"label": "联系方式", "value": contact},
                ]}, "feedback": detail}
                for label, address, time, contact, detail in [
                    ("起始", 1, 0, 0, "先放进地址。"),
                    ("补上时间", 1, 1, 0, "第二张写着时间。"),
                    ("补上联系方式", 1, 1, 1, "第三张写着联系方式。"),
                ]
            ],
        },
    }


@pytest.mark.parametrize("kind", [
    "diagram_anatomy", "slot_builder", "step_trace", "faded_derivation",
    "decision_probe", "feynman_skeleton", "balance_sim",
])
def test_golden_stages_normalize_and_round_trip(golden_stages, kind):
    raw = script(golden_stages[kind])
    value = validate_and_normalize_stages(raw)

    assert value == raw
    assert validate_and_normalize_stages(value) == value


def test_anatomy_accepts_slots_with_matching_references(golden_stages):
    anatomy = golden_stages["diagram_anatomy"]
    anatomy["layout"] = "slots"
    anatomy["canvas_data"] = {"slots": anatomy["canvas_data"]["nodes"]}
    anatomy["parts"][1]["highlight_ids"] = ["b"]

    assert validate_and_normalize_stages(script(anatomy)) == script(anatomy)


def test_slot_builder_accepts_a_distinct_warmup_and_initial_occupancy(golden_stages):
    builder = golden_stages["slot_builder"]
    builder["warmup"] = {
        "prompt": "先选中全部三张纸条。", "target_ids": ["a", "b", "c"],
        "reveal_term": "排满一行", "reveal_note": "三个位置都被填满。",
    }
    builder["initial_ids"] = ["b"]

    assert validate_and_normalize_stages(script(builder)) == script(builder)

    builder["warmup"]["target_ids"] = ["b", "c"]
    assert validate_and_normalize_stages(script(builder)) is None


def test_step_trace_accepts_node_edge_frames(golden_stages):
    trace = golden_stages["step_trace"]
    trace["layout"] = "node_edge"
    trace["frames"][1]["edges"] = golden_stages["diagram_anatomy"]["canvas_data"]["edges"]

    assert validate_and_normalize_stages(script(trace)) == script(trace)


def test_inline_term_preserves_examples_in_pre_answer_and_reveal_cards(duel):
    term = {
        "term": "法定比价", "definition": "法律规定的金银兑换比例。",
        "good_example": "法规规定一金可兑十五银。", "bad_example": "市场卖家自行报价一金兑十六银。",
    }
    duel["inline_terms"] = [term]
    duel["reveal"]["inline_terms"] = [term]

    assert validate_and_normalize_stages(script(duel)) == script(duel)


@pytest.mark.parametrize(("kind", "path", "invalid_value", "error"), [
    ("diagram_anatomy", ("layout",), "slots", "invalid_canvas_layout"),
    ("diagram_anatomy", ("canvas_data", "edges", 0, "含义"), "下一站", "extra_forbidden"),
    ("diagram_anatomy", ("parts", 0, "highlight_ids"), ["missing"], "invalid_highlight_id"),
    ("diagram_anatomy", ("canvas_data", "edges", 0, "target_id"), "missing", "invalid_edge_endpoint"),
    ("slot_builder", ("locked_ids",), ["c"], "invalid_slot_target"),
    ("slot_builder", ("slots", 0, "parent_id"), "b", "invalid_slot_parent"),
    ("slot_builder", ("target_ids",), ["a", "missing"], "invalid_slot_target"),
    ("slot_builder", ("initial_ids",), ["missing"], "invalid_initial_slot"),
    ("step_trace", ("frames",), [], "too_short"),
    ("step_trace", ("frames", 0, "pointers", 0, "item_id"), "missing", "invalid_pointer_id"),
    ("step_trace", ("frames", 1, "highlights", 0, "state"), "wrong", "literal_error"),
    ("faded_derivation", ("steps", 1, "is_gap"), False, "wrong_gap_count"),
    ("faded_derivation", ("steps", 0, "is_gap"), True, "wrong_gap_count"),
    ("faded_derivation", ("gap_options", 0, "is_correct"), False, "wrong_correct_count"),
    ("decision_probe", ("clues",), [], "too_short"),
    ("decision_probe", ("options", 1, "is_correct"), True, "wrong_correct_count"),
    ("feynman_skeleton", ("blocks",), [], "too_short"),
    ("feynman_skeleton", ("blocks", 0, "is_required"), False, "invalid_skeleton_mix"),
    ("balance_sim", ("presets",), [], "too_short"),
    ("balance_sim", ("presets", 0, "params", "metrics"), [], "too_short"),
    ("balance_sim", ("presets", 0, "params", "metrics", 0, "value"), float("inf"), "finite_number"),
    ("balance_sim", ("presets", 1, "params", "metrics", 0, "label"), "邮编", "different_metric_labels"),
])
def test_golden_validation_quarantines_invalid_stage(golden_stages, kind, path, invalid_value, error, caplog):
    stage = golden_stages[kind]
    field = stage
    for key in path[:-1]:
        field = field[key]
    field[path[-1]] = invalid_value

    assert validate_and_normalize_stages(script(stage)) is None
    assert f"reason={error}" in caplog.text


def test_feynman_requires_at_least_one_decoy(golden_stages):
    skeleton = golden_stages["feynman_skeleton"]
    for block in skeleton["blocks"]:
        block["is_required"] = True

    assert validate_and_normalize_stages(script(skeleton)) is None


def test_generated_skeleton_keeps_required_blocks_within_signal_limit(golden_stages):
    stage = golden_stages["feynman_skeleton"]
    stage["blocks"].extend(
        {"id": f"extra_{index}", "text": f"准备第 {index + 1} 件物品。", "is_required": True}
        for index in range(7)
    )

    reasons = []
    normalized = validate_generated_stage(auto_normalize_stage(stage), stage["kind"], repair_reasons=reasons)

    assert normalized["blocks"] == stage["blocks"][:-1]
    assert reasons == ["stage.blocks:required_items_truncated"]


@pytest.mark.parametrize("kind", [*STAGE_POOL_A, *STAGE_POOL_B])
@pytest.mark.parametrize("index", [0, 1])
def test_micro_lesson_schema_only_advertises_the_planned_primitive(kind, index):
    from ai_engine.tool_run import compile_provider_tool_schema, provider_tool_schema_can_close
    from jsonschema import Draft202012Validator
    from knowledge_builder.schemas import schema_for

    schema = schema_for("atom_micro_lesson", {"stage_index": index, "stage_kind": kind})
    assert set(schema["required"]) == ({"stage", "hook_summary", "pitfalls"} if index == 0 else {"stage"})
    assert schema["properties"]["stage"]["properties"]["kind"]["enum"] == [kind]
    Draft202012Validator.check_schema(schema)
    assert provider_tool_schema_can_close(schema)
    serialized = json.dumps(compile_provider_tool_schema(schema, strict=True))
    for absent in (
        "anyOf", "maxLength", "maxItems", "custom_sandbox", "comparison_table", "scenario_decision",
        "quick_check", "visuals", "narration_script",
    ):
        assert json.dumps(absent) not in serialized


@pytest.mark.parametrize(("tier", "learner_level", "style", "rich_atom", "pools"), [
    ("L1", "novice", "balanced", False, "A"),
    ("L1", "novice", "exam", False, "AB"),
    ("L1", "review", "visual", True, "B"),
    ("L2", "novice", "balanced", False, "AB"),
    ("L2", "review", "balanced", False, "B"),
    ("L2", "review", "visual", True, "AB"),
    ("L3", "novice", "balanced", False, "AB"),
    ("L3", "novice", "balanced", True, "AAB"),
    ("L3", "review", "balanced", False, "B"),
    ("L3", "review", "balanced", True, "AB"),
])
def test_elastic_stage_plan_by_difficulty_and_learner_level(tier, learner_level, style, rich_atom, pools):
    from knowledge_builder.public_asset_service import compute_atom_difficulty

    goal_type, cognitive_level = {
        "L1": ("概念辨析", "理解"),
        "L2": ("操作方法", "应用"),
        "L3": ("实操计算", "应用") if rich_atom else ("", "创造"),
    }[tier]
    build = SimpleNamespace(archetype="formula_derivation_chain" if rich_atom else "auto")
    atom = SimpleNamespace(
        name="货币乘数", goal_statement="解释准备金率为何会改变货币乘数",
        goal_type=goal_type, cognitive_level=cognitive_level, granularity_minutes=4, key_elements=[],
        common_misconceptions=[],
    )
    assert compute_atom_difficulty(atom)[0] == tier

    plan = plan_atom_stages(build, atom, learner_level, style)

    assert len(plan) == len(pools)
    assert plan == plan_atom_stages(build, atom, learner_level, style)
    assert len({item.kind for item in plan}) == len(plan)
    assert all(atom.name in item.goal for item in plan)
    for item, pool in zip(plan, pools):
        assert item.kind in (STAGE_POOL_A if pool == "A" else STAGE_POOL_B)
    if tier == "L3":
        assert plan[-1].kind == "spot_the_trap"


def test_408_taskflow_routes_novice_from_trace_to_transfer():
    build = SimpleNamespace(archetype="taskflow_diagnostic_tree")
    atom = SimpleNamespace(
        name="快速排序", goal_type="操作方法", goal_statement="用双指针算法演示一轮划分的步骤",
        key_elements=["指针状态", "数组结构"],
    )

    assert [item.kind for item in plan_atom_stages(build, atom, "novice", "exam")] == ["step_trace", "scenario_duel"]


def test_preview_stages_match_reference_and_pass_all_validation():
    from knowledge_builder.preview_431_stages import PREVIEW_431_STAGES

    assert set(PREVIEW_431_STAGES) == {"B001b", "B001c"}
    expected_kinds = {
        "B001b": ["scenario_duel", "balance_sim", "spot_the_trap"],
        "B001c": ["asset_sort"],
    }
    for code, raw_script in PREVIEW_431_STAGES.items():
        value = validate_and_normalize_stages(raw_script)
        assert value["schema_version"] == "v2"
        assert [stage["kind"] for stage in value["stages"]] == expected_kinds[code]

    duel_stage, sim, trap_stage = PREVIEW_431_STAGES["B001b"]["stages"]
    assert len(duel_stage["reveal"]["compare_rows"]) == 3
    assert "银币" in next(option["title"] for option in duel_stage["options"] if option["is_optimal"])
    assert sim["preset_engine"] == "gresham_ratio"
    assert [preset["params"]["official_ratio"] for preset in sim["presets"]] == [15, 15, 15]
    assert [preset["params"]["market_ratio"] for preset in sim["presets"]] == [15, 16, 14]
    assert sim["presets"][sim["initial_preset"]]["params"]["market_ratio"] == 16
    assert "美元" in next(option["label"] for option in trap_stage["transfer_check"]["options"] if option["is_correct"])
    bug, = [segment for segment in trap_stage["trap_passage"]["segments"] if segment["is_bug"]]
    assert "成色" in bug["text"]
    assert "高估" in bug["fix_note"]

    sort_stage, = PREVIEW_431_STAGES["B001c"]["stages"]
    bucket_titles = {bucket["id"]: bucket["title"] for bucket in sort_stage["buckets"]}
    expected = {"流通中的现金": "M0", "企业活期存款": "M1", "居民定期存款": "M2"}
    for item in sort_stage["items"]:
        label, = [label for label in expected if label in item["label"]]
        assert bucket_titles[item["target_bucket_id"]].startswith(expected[label])
    assert len(sort_stage["items"]) == len(sort_stage["buckets"]) == 3


@pytest.mark.django_db
def test_cached_script_quarantines_leaked_stage_without_moving_later_signal_indices(
    auth_client, user, binary_tree_duel, trap,
):
    from ai_assistant.models import ConversationProject
    from knowledge_builder.models import (
        AtomMicroLesson, BlockStep, BlockStepAtom, KnowledgeTreeBuild, LearningBlock, TreeAtomPoint, TreeModule,
    )
    from knowledge_builder.stage_signals import LESSON_EVENT

    project = ConversationProject.objects.create(user=user, name="缓存剧本")
    build = KnowledgeTreeBuild.objects.create(
        subject=project.name, status=KnowledgeTreeBuild.Status.COMPLETED, project=project, created_by=user,
    )
    module = TreeModule.objects.create(build=build, code="M1", title="旧版微课", depth=1)
    atom = TreeAtomPoint.objects.create(build=build, module=module, code="A1", name="旧版知识点", granularity_minutes=3)
    block = LearningBlock.objects.create(build=build, code="B01", short_title=atom.name)
    step = BlockStep.objects.create(block=block, step_index=1, step_title=atom.name)
    BlockStepAtom.objects.create(step=step, atom=atom, membership_type="core")
    original = {**script(binary_tree_duel, trap), 'protocol_version': CURRENT_STAGE_PROTOCOL}
    lesson = AtomMicroLesson.objects.create(build=build, atom=atom, version=5, stage_script=original)

    path = f"/api/knowledge-builder/{build.pk}/atoms/{atom.pk}/micro-lesson/"
    response = auth_client.get(path)
    assert response.status_code == 200, response.data
    assert response.data["version"] == 5
    assert response.data["stages"] == [{"kind": "custom_sandbox"}, trap]
    assert "完全二叉树" not in response.content.decode()

    signal = {
        "project_id": project.pk, "block_id": block.pk, "lesson_version": 5,
        "action": "complete", "choices": {"transfer_option_id": "usd", "trap_segment_id": "purity"},
    }
    assert auth_client.post(path + "stage-signal/", {**signal, "stage_index": 0}, format="json").status_code == 400
    recorded = auth_client.post(path + "stage-signal/", {**signal, "stage_index": 1}, format="json")
    assert recorded.status_code == 200, recorded.data
    assert set(project.learning_events.get(kind=LESSON_EVENT).content["stages"]) == {"1"}
    lesson.refresh_from_db()
    assert lesson.stage_script == original


@pytest.mark.django_db
def test_preview_seed_is_repeatable_and_micro_lesson_api_uses_the_cached_script(
    auth_client, user, settings, monkeypatch,
):
    from io import StringIO

    from django.core.management import call_command

    from ai_assistant.models import ConversationProject
    from knowledge_builder.models import AtomMicroLesson, BlockStepAtom, KnowledgeTreeBuild
    from knowledge_builder.preview_431_stages import PREVIEW_431_STAGES, PREVIEW_PROJECT

    settings.ROOT_URLCONF = "knowledge_builder.urls"

    def unexpected_model_call(*args, **kwargs):
        pytest.fail("The preview seed and cached micro-lessons must not call a model.")

    monkeypatch.setattr("ai_engine.config.model_provider_configured", lambda *args, **kwargs: True)
    monkeypatch.setattr("knowledge_builder.prompts.ask", unexpected_model_call)

    def seed():
        call_command("seed_431_stage_preview", "--owner", user.get_username(), stdout=StringIO())

    seed()
    project = ConversationProject.objects.get(user=user, name=PREVIEW_PROJECT)
    build = KnowledgeTreeBuild.objects.get(project=project, status=KnowledgeTreeBuild.Status.COMPLETED)
    assert set(build.blocks.values_list("code", flat=True)) == {"B001a", "B001b", "B001c", "B002", "B003"}

    seed()
    assert ConversationProject.objects.get(user=user, name=PREVIEW_PROJECT).pk == project.pk
    assert KnowledgeTreeBuild.objects.get(project=project, status=KnowledgeTreeBuild.Status.COMPLETED).pk == build.pk

    for code, raw_script in PREVIEW_431_STAGES.items():
        atom_id = BlockStepAtom.objects.get(step__block__build=build, step__block__code=code, membership_type="core").atom_id
        lesson = AtomMicroLesson.objects.get(build=build, atom_id=atom_id)
        assert lesson.version == 1
        assert lesson.stage_script == {
            **validate_and_normalize_stages(raw_script), 'protocol_version': CURRENT_STAGE_PROTOCOL,
        }
        path = f"/{build.pk}/atoms/{atom_id}/micro-lesson/"
        response = auth_client.get(path, {'style': 'intuition'})
        assert response.status_code == 200, response.data
        assert response.data["exists"] is True
        assert response.data["schema_version"] == "v2"
        assert response.data["stages"] == lesson.stage_script["stages"]
