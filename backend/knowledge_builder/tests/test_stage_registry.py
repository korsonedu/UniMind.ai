"""Contract tests for stage script validation and local stage isolation."""

import json
import logging

import pytest

from knowledge_builder.stage_registry import validate_and_normalize_stages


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
    duel["prompt"] = "官价一金兑十五银，市价一金兑十六银。买东西时先花哪种？" * 2
    duel["reveal"]["summary"] *= 3
    duel["reveal"]["folded_narration"] = "Gresham's law: 实际价值 &lt; 官价。"
    payload = json.dumps(script(duel), ensure_ascii=False).replace("Gresham's", r"Gresham\'s")
    wrapped = "\ufeff```json\n" + payload + "\n```"

    stage, = validate_and_normalize_stages(wrapped)["stages"]

    assert len(stage["prompt"]) == 45
    assert len(stage["reveal"]["summary"]) == 60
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
        assert lesson.stage_script == validate_and_normalize_stages(raw_script)
        path = f"/{build.pk}/atoms/{atom_id}/micro-lesson/"
        response = auth_client.get(path)
        assert response.status_code == 200, response.data
        assert response.data["exists"] is True
        assert response.data["schema_version"] == "v2"
        assert response.data["stages"] == lesson.stage_script["stages"]
